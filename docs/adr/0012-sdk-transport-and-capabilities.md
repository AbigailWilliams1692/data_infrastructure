# ADR-0012 第三方 SDK 接入与传输能力声明

> 状态：已采纳｜日期：2026-12-02｜决策者：项目所有者 + 架构评审｜关联：ADR-0001、ADR-0005、ADR-0011

## 背景

公司内部常把 HTTP 细节封进自研 SDK：鉴权、重试、长时任务（LRO）轮询可能已经做了，但往往不完整。
这类 SDK 不能当成普通传输来用，因为它与内核**责任重叠**：

- SDK 自带重试时，内核再重试就是嵌套退避，而且 `provenance.retries` 永远为 0 却在偷偷重试。
- SDK 管超时时，我们的 30 秒预算对 LRO 是假的：一个五分钟的任务会被上层误判为卡死。
- SDK 返回生成器而不是单次响应时，`send(request) -> response` 这个形状装不下。

问题的本质不是「能不能接」，而是**能力必须显式声明，不能让内核猜**。

## 决策

### 1. 传输能力三件套

端口上的单一 `thread_safe` 扩为一个声明对象：

| 声明 | 含义 | 内核行为 |
| --- | --- | --- |
| `thread_safe` | 实例能否并发共用 | 否则每线程一个实例 |
| `owns_retry` | 重试由传输负责 | 内核跳过重试策略，不重复退避 |
| `owns_timeout` | 超时由传输负责 | 内核不再施加自己的超时，只记录总耗时 |

`owns_retry=True` 时，`provenance.physical_requests` 退化为**逻辑调用数的下界**，
并新增 `retry_owner` 字段标注归属。数字不精确就必须标注不精确，否则观测就是自欺。

### 2. `SdkTransport`：一个机制，不是一层

新增 `transport/sdk.py`，做三件只有适配器能做的事：

1. **错误映射**：SDK 异常 → 我们的错误树（`AuthError` / `TransportError` / `RateLimitError`）。
   映射表是这个文件里最有价值的部分，因为它把 SDK 的方言收敛成统一语义。
2. **LRO 阻塞轮询**：同步内核的红利——`wait()` 阻塞即可，对内核来说只是一次慢请求，
   不需要新状态机，也不需要改 `plan`。必须声明 `owns_timeout=True`。
3. **迭代器缓存**：SDK 返回生成器时，适配器在内部缓存一页并把位置编进 `Cursor`。
   硬约束：`thread_safe=False`，且一个实例同时只能有一个打开的迭代器。

**库不 import 任何 SDK**：`SdkTransport` 由调用方用已构造的 client 实例化。
这也意味着没有对应 extras——依赖不在我们这边。

### 3. 分类：什么进 SDK 适配器，什么不进

| SDK 形状 | 接法 | 代价 |
| --- | --- | --- |
| 请求/响应（dict 进 dict 出） | `SdkTransport` 直接映射，或 `CallableTransport` 五面包住 | 几乎没有 |
| 返回生成器 | `SdkTransport` 内部缓存一页 | 非线程安全，单迭代器 |
| 返回 LRO 句柄 | `SdkTransport` 阻塞至完成 | 超时归 SDK，我方预算失效 |
| 自带重试 | 声明 `owns_retry=True` | 重试次数不可见，只能记下界 |

## 备选方案

| 方案 | 优点 | 代价 | 结论 |
| --- | --- | --- | --- |
| 只靠 `CallableTransport`，不做专用适配器 | 零新增代码 | LRO 与重试归属靠口头约定，数字会说谎 | 不采纳 |
| 让 SDK 在 reader 层接入，绕过 transport | 写法最短 | 重试、配额、观测全部丢失，等于绕开内核 | 不采纳 |
| 内核探测 SDK 能力（试错） | 无需声明 | 探测不可靠，且失败时已产生副作用 | 不采纳 |
| 能力声明 + `SdkTransport` | 责任边界明确，数字可解释 | 端口形状变更；约 120 行适配器 + 一个见证组合 | 采纳 |

## 后果

- 正面：公司 SDK 接入变成「写一个适配器 + 填三行声明」，上层永远只看见 `RecordBatch`。
- 正面：把 SDK 的怪癖收敛在一处，将来换成裸 HTTP 时，上层代码零改动。
- 负面：端口从 `thread_safe: bool` 变成 `capabilities: TransportCapabilities`，
  是 P1 已发布形状的破坏性变更（0.x 阶段允许，需同步 `MemoryTransport` 与 `CallableTransport`）。
- 负面：`owns_retry=True` 时观测精度永久下降，这是接 SDK 的固有代价，无法通过更聪明的代码弥补。
- 风险：若某 SDK 既不暴露错误类型也不暴露重试行为，适配器只能全盘保守（`owns_retry=True` +
  不自动重试），接入价值会显著低于改写裸 HTTP。这类情况应记录在 `tech-debt.md` 而不是硬接。

## 验证方式

1. 见证组合：`transport/sdk` × `reader/records` 进 `mechanisms.json`，凑满两个见证的组合义务（ADR-0007）。
2. 假 SDK 三组单测：`owns_retry=True` 时内核不重试；`owns_timeout=True` 时不施加自身超时；
   迭代器模式下两个并发调用必须显式报错而不是串号。
3. 装机检查：`import datainfra` 不得拉起任何 SDK（`sys.modules` 断言，沿用 ADR-0001 的门禁方式）。
