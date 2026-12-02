# ADR-0008 policy 拆为 engine 与 schemes，token 的 IO 经注入

> 状态：已采纳｜日期：2026-11-30｜决策者：项目所有者 + 架构评审｜关联：ADR-0005、ADR-0007

## 背景

使用者担心两件事，都合理：一是源类型增多后 `policy/` 会膨胀；二是要不要为 retry / rate limit /
auth 再抽一层"核心 + 适配器"。

分析后发现，这五件事的可变性根本不在同一个维度：

- **retry** 的可变性只有「哪些错误可重试」——那是 transport 的错误分类职责。策略（次数、退避曲线、预算）近乎普适。
- **rate limit** 的可变性是**算法**：req/s、日配额、并发数、按次计费（credits）。三种引擎 + 一个 `cost` 概念即可覆盖，与源数量无关。
- **auth** 是唯一真正按协议增长的：API Key、Bearer、Basic、OAuth2（两种流程）、JWT keypair、HMAC 签名、mTLS。

同时还撞上一个循环依赖：**OAuth2 取 token 要发 HTTP，发 HTTP 要靠 transport，transport 又要靠 auth 塞令牌。**

## 决策

`policy/` 内部分两层，但**不新增架构层**：

| 目录 | 内容 | 增长维度 |
| --- | --- | --- |
| `policy/engine/` | `backoff.py`、`retry.py`、`rate_limit.py`、`auth.py`：何时调用、如何缓存、如何退避、401 后单次重试 | 稳定，不随源变 |
| `policy/schemes/` | `api_key.py`、`bearer.py`、`basic.py`、`oauth2_client_credentials.py`、`oauth2_refresh_token.py`、`jwt_keypair.py`、`hmac_signature.py` | O(机制)，不随源变 |

这不是新层，而是把 ADR-0005 的同一条法则**递归用一次**：内核 : 源 = 引擎 : 方案。

三条硬约束：

1. **`scheme` 的入参必须是完整请求**，不能只有 headers。SigV4 要对方法、路径、排序后的 query、
   body 的哈希一起签名——接口一开始不够宽，接对象存储那天就得改轴。
2. **`scheme` 30–60 行、无状态、纯函数**（配置 + 请求进，请求出）。一旦某个 scheme 开始需要
   "重试"或"缓存"，说明它越界了，逻辑回 engine。
3. **token 的 IO 走注入的单方法 `TokenClient`**（`post(url, body) -> dict`，同步）：
   auth 不 import transport（避免环），也不自己用 `urllib`（否则令牌刷新会绕过限流与观测）。
   硬规矩：`TokenClient` 只许有一个方法，长出第二个就说明装配口开太大。

## 备选方案

| 方案 | 优点 | 代价 | 结论 |
| --- | --- | --- | --- |
| 源自行实现五件事（v1 形态） | 零学习成本 | 重复 N 遍；配额统计失真 | 不采纳 |
| 引入 `SessionProvider` 作为第七轴 | 跨源共享池成为一等能力 | 与 `open()/close()` 两套生命周期，`close()` 该不该关池子永远说不清 | 不采纳 |
| auth 自己用 `urllib` 发 token 请求 | 代码最短，无环 | 令牌刷新绕过限流与重试——而 token endpoint 通常**也有配额**，会出现"总请求数没超却被 ban"的难查故障 | 不采纳 |
| 把取 token 提到 pipeline，auth 只塞令牌 | 概念最纯 | OAuth2 状态机（缓存/提前刷新/401 重试）被拆到两处，最难读 | 不采纳 |
| engine / schemes 分离 + `TokenClient` 注入 | 增长维度正确；token 请求可计数、可限流、可单测 | 内核多一个注入口；接口必须一开始就宽 | 采纳 |

## 后果

- 正面：`policy/` 的增长只发生在 `schemes/`，且按"协议"而非"源"——接 20 家 SaaS 仍只有 3 个 scheme。
- 正面：token 请求与普通请求共用限流器与计数器，`provenance` 里能看清"这次取数含 1 次令牌刷新"。
- 负面：`scheme` 接口偏宽（要传整个请求），实现者必须理解 `Request` 对象，学习成本略高。
- 负面：`TokenClient` 是内核的第二个注入口（第一个是 transport），装配逻辑比"全自动 new"复杂。
- 风险：若某个 scheme 的实现超过 100 行，多半是它偷偷做了 IO 或编排，应拆分而不是放宽上限。

## 验证方式

1. 假 `TokenClient` 单测：断言 OAuth2 scheme 在缓存命中时不发请求、过期前 60 秒内触发刷新、401 后只刷新一次。
2. 计次断言：一次含令牌刷新的取数，`provenance.token_requests == 1`，且该请求经过限流器（假限流器计数）。
3. 接口宽度压测：`tests/shadow/` 下的影子签名器（不真签名）实现 `hmac_signature` 的接口形状，
   能读完整请求的 method/path/query/body。它通过即说明接口够宽。
