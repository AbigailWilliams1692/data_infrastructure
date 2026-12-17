# 架构

> 状态：已上线 PyPI（0.9.0 发布就绪）｜最后核对：2026-12-17｜对应提交：v0.9.0

## 1. 上下文

这个库的调用方是**其他 Python 代码**，不是终端用户。所以没有请求生命周期、没有接口契约，
架构要回答的是两个问题：**代码该放哪一层**，以及**加一个新源要动哪里**。

完整方案见 `docs/notes/design-v1.md`；本文件只记录**当前真实存在的东西**。两者冲突时以代码为准。

## 2. 分层与实现边界

五层单向依赖（ADR-0001）。实心为已实现，虚线为规划中：

```mermaid
flowchart TD
    CAT["catalogs/<br/>registry"]:::done
    SRC["sources/<br/>sqlite · rest_json · rss · csv_file"]:::done
    TR["transport/<br/>memory · callable · http · httpx · graphql · sql · file · csv · sdk"]:::done
    RD["reader/<br/>records · columns · json · xml · csv"]:::done
    EN["encoder/<br/>json_rows · table_rows"]:::done
    POL["policy/<br/>engine · schemes"]:::done
    KE["kernel/<br/>catalog · plan · source"]:::done
    CO["contract/<br/>8 个模块"]:::done
    EX["export/<br/>pandas · jsonl · mcp"]:::done
    CAT --> SRC
    SRC --> TR
    SRC --> RD
    SRC --> EN
    SRC --> POL
    SRC --> KE
    TR --> CO
    RD --> CO
    EN --> CO
    POL --> CO
    KE --> CO
    EX --> KE
    classDef done fill:#EAF3DE,stroke:#3B6D11,color:#173404
    classDef todo fill:#F1EFE8,stroke:#888780,color:#2C2C2A
```

关键边界：**端口定义在 `contract/ports.py`，实现在 `transport/` 与 `reader/`**。
如果端口放在 L2，内核就得 import 传输层，依赖矩阵立刻被打破。端口属于消费者，这一条是
P0 设计里唯一在实现时被修正的地方（见 `dev-log.md` 2026-12-01 P1 条）。

## 3. 一次取数的调用结构

```mermaid
sequenceDiagram
    participant U as 调用方
    participant S as kernel.Source
    participant C as kernel.Catalog
    participant T as transport.HttpTransport
    participant R as reader.JsonReader
    U->>S: fetch("equity.bars", symbol="AAA")
    S->>C: get("equity.bars")
    C-->>S: DatasetSpec
    S->>S: validate_params → Query
    S->>S: plan(query, spec)
    loop 每个 Step
        S->>T: send(TransportRequest)
        T-->>S: TransportResponse
        S->>R: decode(response, spec)
        R-->>S: DecodedPage
        S->>S: 比对 schema 签名
    end
    S-->>U: RecordBatch（rows 合并 + provenance 聚合）
```

`stream()` 走同一条循环，只是逐页产出；`fetch()` 复用 `stream()` 再合并，两条路径因此永远同构。

写路径与读路径同构，只是编码替代了解码、回执替代了批次：`write()` 校验行 → 按 `max_batch_rows`
切批（`REPLACE` 禁止拆成多批，避免后批静默覆盖前批）→ 编码（异常收敛为 `WriteError`）→ 同样的四层嵌套
（含 401 单次续期并保留 `Idempotency-Key`，多批按 `<key>:<index>` 派生幂等键）→ 汇总回执。非幂等模式
（`APPEND`）在这里少走一层：不进入重试层，除非调用方给了幂等键。

每一步里的 `S->>T: send` 其实是四层嵌套：**凭据 → 重试 → 配额 → 传输**。凭据在组装请求时取
（引擎内缓存，命中时不发令牌请求）；每次尝试前过一遍令牌桶；失败按错误的 `retryable` 决定是否
重放；`AuthError` 单独处理——续期一次后重放一次，不再进入重试层，避免把 401 放大成 N 次请求。
传输若声明 `owns_retry=True`，内核一层都不加，只在 `provenance.retry_owner` 里如实标注归属。

## 4. 模块清单

| 模块 | 路径 | 职责 | 对外可见 | 状态 |
| --- | --- | --- | --- | --- |
| 公共出口 | `src/datainfra/__init__.py` | `__all__` 47 项即契约 | 是 | ✅ |
| 版本 | `src/datainfra/_version.py` | 版本单一真源 | 仅 `__version__` | ✅ |
| 错误树 | `contract/errors.py` | `ErrorStage` 九阶段 + 十类异常 | 是 | ✅ |
| 结果类型 | `contract/records.py` | `Field` / `Schema` / `Record` / `DecodedPage` / `RecordBatch` | 是 | ✅ |
| 声明类型 | `contract/dataset.py` | `Kind` / `ParamSpec` / `DatasetSpec` / `SourceSpec` | 是 | ✅ |
| 查询与游标 | `contract/query.py` | `Query` / `Cursor`（恰好一个位置） | 是 | ✅ |
| 出处 | `contract/provenance.py` | 取数时刻、耗时、物理请求数 | 是 | ✅ |
| 端口 | `contract/ports.py` | `Transport` / `Reader` 协议与请求响应对象 | 是 | ✅ |
| 目录 | `kernel/catalog.py` | 名称解析、候选提示 | 是 | ✅ |
| 计划 | `kernel/plan.py` | `Plan` / `Step`，序号必须连续 | 是 | ✅ |
| 门面 | `kernel/source.py` | 请求循环、schema 强制、`provenance` | 是 | ✅ |
| 传输 | `transport/memory.py` | 脚本化响应、故障注入、请求与关闭计数 | 内部 | ✅ |
| 传输 | `transport/callable.py` | 函数即传输，供调用方接入自有协议 | 内部 | ✅ |
| 传输 | `transport/http.py` | `locator` 路径模板、Link/`OffsetPaging`/`TokenPaging` 分页、状态码+响应摘要 → 错误树 | 内部（分页类在子包） | ✅ |
| 传输 | `transport/httpx.py` | 可选 `datainfra[httpx]` 连接池与 Cookie 保持，函数内延迟导入，与 `HttpTransport` 安全边界对齐 | 是（子包） | ✅ |
| 传输 | `transport/graphql.py` | GraphQL POST 装饰器：query/variables 组装、HTTP 200 `errors` 拦截、正文游标提取 | 是（子包） | ✅ |
| 传输 | `transport/sql.py` | 任意 DB-API 连接、`?`/`%s` 占位符、`order_by` 白名单、offset 分页 | 内部 | ✅ |
| 解码 | `reader/records.py` | 行式映射 → 记录（支持嵌套点路径 `field_map` 与可空缺键容忍） | 内部 | ✅ |
| 解码 | `reader/columns.py` | 列式映射 → 记录 | 内部 | ✅ |
| 解码 | `reader/json.py` | 点路径下钻、嵌套 `field_map` 与可空缺键容忍 | 内部 | ✅ |
| 解码 | `reader/xml.py` | RSS / Atom，去命名空间 | 内部 | ✅ |
| 解码 | `reader/mapping.py` | 四种解码器共用的字段映射 | 内部 | ✅ |
| 解码 | `reader/csv.py` | CSV 文本，按声明类型转换（含 BOM 处理） | 内部 | ✅ |
| 传输 | `transport/file.py` | 本地文本文件，只读，路径钉死在根目录内 | 内部 | ✅ |
| 传输 | `transport/csv.py` | CSV 文件：读原文，写按模式追加或整体替换 | 内部 | ✅ |
| 传输 | `transport/sdk.py` | 厂商 SDK 适配：调用、长任务等待、错误映射 | 内部 | ✅ |
| 编码 | `encoder/json_rows.py` | 记录 → 列键映射列表（HTTP 写） | 内部 | ✅ |
| 编码 | `encoder/table_rows.py` | 记录 → 列名 + 位置化行（SQL 写） | 内部 | ✅ |
| 具体源 | `sources/sqlite.py` | Chinook 形状，`SqlTransport` + 行式解码 | 是（子包） | ✅ |
| 具体源 | `sources/rest_json.py` | GitHub 形状，HTTP + JSON，Link 分页 | 是（子包） | ✅ |
| 具体源 | `sources/rss.py` | BBC 形状，HTTP + XML，单请求 | 是（子包） | ✅ |
| 具体源 | `sources/csv_file.py` | 本地 CSV，读与追加都是同一传输 | 是（子包） | ✅ |
| 退避 | `policy/engine/backoff.py` | 指数退避 + 抖动 + 上限 | 是（子包） | ✅ |
| 重试 | `policy/engine/retry.py` | 可重试判定、服从 `Retry-After`、计数 | 是（子包） | ✅ |
| 配额 | `policy/engine/rate_limit.py` | 令牌桶，阻塞而非拒绝 | 是（子包） | ✅ |
| 凭据解析 | `policy/engine/credentials.py` | 显式 → 环境变量 → 结构化失败 | 是（子包） | ✅ |
| 凭据引擎 | `policy/engine/auth.py` | 缓存、提前刷新、401 单次续期 | 是（子包） | ✅ |
| 令牌客户端 | `policy/engine/token_client.py` | urllib 表单 POST，可共用限流器 | 是（子包） | ✅ |
| 鉴权方案 | `policy/schemes/*.py` | API key / Bearer / Basic / OAuth2 / HMAC | 是（子包） | ✅ |
| 出口 | `export/frame.py` | 记录列表与 DataFrame（pandas 延迟导入） | 是（子包） | ✅ |
| 出口 | `export/jsonl.py` | JSON Lines 渲染与落盘 | 是（子包） | ✅ |
| 出口 | `export/mcp.py` | 目录 → MCP 工具描述（纯 dict）与 `coerce_json_params` 日期边界桥接 | 是（子包） | ✅ |
| 注册表 | `catalogs/registry.py` | 名字 → 工厂；目录与 MCP 描述的起点 | 是（子包） | ✅ |
| 命令行 | `__main__.py` | `catalog` / `tools` / `fetch` 三个子命令 | 是 | ✅ |

传输、解码器、编码器与具体源没有进 `__all__`：它们通过 `datainfra.transport`、`datainfra.reader`、
`datainfra.encoder`、`datainfra.sources` 引入，是"写源时才需要"的东西，不占用顶层契约。
P4 结束时顶层导出 47 项：P2 加了三个源与五份实现、P3 加了七个策略模块、P4 加了写回七件套
（`WriteMode`、`WriteSpec`、`WriteReceipt`、`Encoder`、`CapabilityError`、`WriteError`、`PartialWriteError`），
其余能力都留在子包里——这是 ADR-0006「目录是一等产物、字符串只活在门面」的直接结果。

## 5. 依赖方向

| 调用方 ↓ / 被调方 → | contract | kernel | transport·reader·encoder·policy | sources | catalogs | export |
| --- | --- | --- | --- | --- | --- | --- |
| `contract/` | — | ❌ | ❌ | ❌ | ❌ | ❌ |
| `kernel/` | ✅ | — | ❌ | ❌ | ❌ | ❌ |
| `transport/` `reader/` `encoder/` `policy/` | ✅ | ❌ | — | ❌ | ❌ | ❌ |
| `sources/` | ✅ | ✅ | ✅ | — | ❌ | ❌ |
| `catalogs/` | ✅ | ✅ | ✅ | ✅ | — | ❌ |
| `export/` | ✅ | ✅ | ❌ | ✅ | ✅ | — |

这张表不是文档，是**可执行的**：`scripts/check_imports.py` 逐文件解析 AST 比对，违反即退出码 1。
第三方依赖政策分两档：`contract/` 与 `kernel/` 只允许标准库；`transport/` `reader/` `policy/`
允许驱动库但必须函数内延迟导入。

## 6. 关键设计决策

| 决策 | 理由 | 代价 | 依据 |
| --- | --- | --- | --- |
| 五层单向依赖，`core` 零第三方 | 装本库不改变下游依赖树 | 单源场景要多写声明层 | ADR-0001 |
| 统一 `RecordBatch` 信封 | 换源不改下游 | 行式结构对超大结果集不友好 | ADR-0002 |
| 同步内核，异步只在边界 | 一套语义，测试最简单 | 高并发需调用方开线程池 | ADR-0003 |
| 五种 `kind` 决定默认策略 | 新闻与量价的翻页语义本就不同 | 分错 kind 会静默漏数据 | ADR-0004 |
| 内核持有执行权 | 限流、重试、观测有唯一承保人 | 源作者必须读懂钩子契约 | ADR-0005 |
| 目录是一等产物 | MCP 导出退化为遍历 | 目录可能与实现不符，靠契约测试兜 | ADR-0006 |
| 六轴正交 + 增量拼装 | 用机制计数代替源枚举来证明充分性 | 禁止一切跨轴捷径 | ADR-0007 |
| `policy` 分 engine / schemes | 增长按协议而非按源 | 多一个注入口 | ADR-0008 |
| 内核改动三分法 | 规则可机械执行 | 插槽档可能被当后门 | ADR-0009 |
| 三次法则判定抽象失败 | 同时治提前抽象与永不抽象 | 需台账纪律 | ADR-0010 |
| 端口定义在 `contract/` | 内核不能 import L2，否则矩阵失效 | `contract/` 里出现协议代码 | ADR-0001 |
| 游标驱动动态计划 | Link 分页的下一页地址只出现在上一页响应里 | 计划不再是纯静态列表 | ADR-0013 |
| 转换方法走登记表，不反向依赖出口 | `RecordBatch.to_dataframe()` 是 ergonomics，pandas 仍是 extras；契约只留槽位，出口层导入时登记，依赖方向因此仍是单向 | 多一层间接；查找失败要到调用时才报 | ADR-0001 |

## 7. 稳定性边界

| 属于公共契约 | 属于实现细节 |
| --- | --- |
| `__all__` 列出的 47 个名字 | 任何以 `_` 开头的成员 |
| 错误类型、继承关系与 `stage` 取值 | 异常消息的具体措辞 |
| `to_dict()` 与 `as_dict()` 的键集合 | 键的插入顺序 |
| `Source` 的五个方法签名 | `_execute` / `_iter_batches` 的实现 |
| `requires-python = ">=3.12"` | 具体在哪个小版本上开发 |

## 8. 非目标

- 不做调度与编排（cron / DAG），库只回答「怎么取一次 / 怎么写一次」。
- 不做存储与落库，取数层与数仓层分离。
- 不做推送类源（Webhook / MQTT / Kafka 订阅）、CDC、浏览器渲染（ADR-0007）。
- 不提供并发调度；线程池归调用方。
- **不做跨批事务，也不做双向同步**：写回是第二条管道，只保证「每一批的结果可被回执说清」，
  不保证「全部成功或全部失败」（ADR-0011、tech-debt #18）。

## 9. ADR 索引

| 编号 | 标题 | 状态 |
| --- | --- | --- |
| [0001](adr/0001-layered-kernel-and-plugins.md) | 分层内核与插件式传输 | 已采纳 |
| [0002](adr/0002-record-batch-envelope.md) | 唯一结果信封 `RecordBatch` | 已采纳 |
| [0003](adr/0003-sync-kernel-async-bridge.md) | 同步迭代器内核 | 已采纳 |
| [0004](adr/0004-dataset-kinds.md) | 数据集按 kind 分类 | 已采纳 |
| [0005](adr/0005-kernel-owns-execution.md) | 内核持有执行权 | 已采纳 |
| [0006](adr/0006-catalog-first.md) | 目录是一等产物 | 已采纳 |
| [0007](adr/0007-variability-axes-and-composition-tests.md) | 六轴正交与拼装测试 | 已采纳 |
| [0008](adr/0008-policy-engine-and-schemes.md) | policy 分 engine 与 schemes | 已采纳 |
| [0009](adr/0009-kernel-change-classification.md) | 内核变更三分法 | 已采纳 |
| [0010](adr/0010-abstraction-failure-signals.md) | 抽象失败信号 | 已采纳 |
| [0011](adr/0011-write-as-second-pipeline.md) | 写回作为第二条管道 | 已采纳 |
| [0012](adr/0012-sdk-transport-and-capabilities.md) | 第三方 SDK 接入与能力声明 | 已采纳 |
| [0013](adr/0013-cursor-driven-plan.md) | 游标驱动的动态计划 | 已采纳 |
