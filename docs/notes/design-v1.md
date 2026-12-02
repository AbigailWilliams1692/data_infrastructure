# datainfra v1 设计稿

> 状态：草稿｜最后核对：2026-11-30｜对应提交：未提交

**本文件是方案与计划，不是现状。** 现状（能力表、命令）见 `docs/README.md`；
已经生效的约束见 `docs/adr/`。本文件在 P0 结束后转入只读，随阶段推进把结论搬进 ADR。

## 1. 定位

一句话：**把「从任意数据源取数」抽象成一条固定管道，新增数据源只新增文件、不改内核。**

| 是 | 不是 |
| --- | --- |
| 一个 Python 库，`pip install datainfra` | 一个服务，没有 HTTP 接口 |
| 取数的**接入层**：协议、鉴权、分页、解码、重试 | 数仓或存储层，不负责落库、不建表 |
| 目录驱动：每个源自述能提供什么 | 调度器，不做 cron / DAG / 任务编排 |
| 表格式结果 + 出处元数据 | 分析框架，不做 DataFrame 运算 |

包名 `datainfra` 已定（2026-11-30），仓库名与 import 名一致。发布到 PyPI 前先用
`pip index versions datainfra` 确认名称未被占用。

## 2. 使用场景与质量目标

| 场景 | 数据形态 | 最小粒度 | 取数特征 |
| --- | --- | --- | --- |
| 个人 · 量价 | `series` | 1 分钟 | 区间回补 + 增量追加，符号多 |
| 个人 · 新闻 | `document` | 实时 | 游标增量，正文长，去重难 |
| 个人 · 天气 | `point_series` | 1 小时 | 坐标维度（v1 延后） |
| 个人 · 体育比分 | `series` + `snapshot` | 事件级 | 高频轮询、数据量小 |
| 公司 · 金融 | `table` / `series` | 1 天 | 批量、幂等、断点续跑 |

由此定义 **robust** 的四个可验收维度（不含"代码优雅"这类无法判定的词）：

| 维度 | 验收方式 |
| --- | --- |
| 确定性失败 | 每个失败阶段有独立异常类型，消息含 `source` / `dataset` / `stage`，可被程序分支处理 |
| 可观测 | 每次取数产出 `provenance`：物理请求数、耗时、重试次数、缓存命中 |
| 契约可验证 | 契约测试套件，任何源不通过即视为未完成 |
| 可演进 | 加源不改内核（第 7 节不变量 6，CI 强制） |

## 3. 分层与依赖

五层，依赖严格单向。完整理由见 ADR-0001。

```mermaid
flowchart TD
    L4["catalogs/"] --> L3["sources/"]
    L3 --> L2["transport/ · reader/ · policy/"]
    L2 --> L1["kernel/"]
    L1 --> L0["contract/"]
    EX["export/"] -.读取结果类型.-> L0
    EX -.延迟导入 pandas.-> L3
```

| 调用方 ↓ / 被调方 → | contract | kernel | transport·reader·policy | sources | catalogs | export |
| --- | --- | --- | --- | --- | --- | --- |
| `contract/` | — | ❌ | ❌ | ❌ | ❌ | ❌ |
| `kernel/` | ✅ | — | ❌ 仅协议 | ❌ | ❌ | ❌ |
| `transport/` `reader/` `policy/` | ✅ | ❌ | — | ❌ | ❌ | ❌ |
| `sources/` | ✅ | ✅ | ✅ | — | ❌ | ❌ |
| `catalogs/` | ✅ | ✅ | ✅ | ✅ | — | ❌ |
| `export/` | ✅ | ✅ | ❌ | ✅ | ❌ | — |

三条硬约束，由 `scripts/check_imports.py` 在 CI 中校验（P0 已实现，退出码 1 / 3）：

1. `contract/` 与 `kernel/` 是**纯内核**：只允许标准库，一行第三方 import 都不许有。
2. `transport/` `reader/` `policy/` 允许用驱动库，但**必须写在函数体内**（延迟导入）；
   写在模块级会让 `import datainfra` 就拉起可选依赖，extras 失去意义。
3. 依赖方向违反即失败，不允许用延迟导入绕过；`export/` 是终端出口，任何层都不得 import 它。

**端口定义在 `contract/ports.py`，实现放在 L2。** 端口属于消费者：若把它放进 `transport/`，
内核就得 import 传输层，第 3 条立刻被打破。这条在 P1 实现时才被写死，是设计稿唯一需要修正的结构点。

**并发模型**：内核同步，`stream()` 以迭代器暴露惰性结果；异步只出现在边界模块（理由见 ADR-0003）。
早停即释放——`for batch in src.stream(...): break` 不需要显式 `close()`，`finally` 会关闭传输。
高并发抓取由调用方组织线程池，库不提供调度（第 1 节非目标）。

**变化的六根轴**：一个数据源不是一件事，是六根独立轴的组合。判断代码该放哪一层之前，先问它属于哪根轴。

| 轴 | 可变性 | 归属 | 预期实现数 |
| --- | --- | --- | --- |
| 传输 | 字节怎么走：HTTP / SQL / 文件 / 进程内 SDK / 订阅 | `transport/` | 5~8 |
| 鉴权 | 身份怎么证明：Key / Bearer / OAuth2 / 签名 / mTLS | `policy/schemes/` | 6~10 |
| 分页 | 怎么拿「更多」：offset / 游标 / next_url / 时间窗 | `reader/paging.py` | 4~6 |
| 编解码 | 字节 ↔ 行：JSON / XML / CSV / 列式 / Protobuf；读用 decoder，写用 encoder | `reader/` | 6~10 |
| 语义 | 数据什么意思：五种 `kind` | `contract/` | 5 |
| 配额 | 允许多少：req/s、日配额、并发、按次计费 | `policy/engine/` | 3~5 |

**方向不是第七根轴**：写回是第二条管道，复用同一组轴（ADR-0011）。六轴描述的是「一次操作里
会变的部分」，读写各有一条管道穿过它们——写不需要新的传输、新的鉴权、新的配额，只需要一个
反向的 encoder 与一个回执信封。

轴的判据与验证方式见 ADR-0007；逐类源的折算账见 `docs/notes/source-coverage.md`。
**会话生命周期不是第七轴**：有状态资源由 transport 自管并声明 `thread_safe`，跨源共享靠注入已构造的 transport。

## 4. 目录结构（目标态，标注实现进度）

```
src/datainfra/
├── __init__.py          # 唯一公共出口，__all__ 即契约
├── py.typed
├── _version.py          # 版本单一真源
├── contract/            # L0：纯数据与端口，无 IO
│   ├── records.py       # Field / Schema / Record / DecodedPage / RecordBatch ✅
│   ├── dataset.py       # Kind / ParamSpec / DatasetSpec / SourceSpec ✅
│   ├── query.py         # Query / Cursor ✅
│   ├── provenance.py    # Provenance ✅
│   ├── ports.py         # Transport / Reader 协议 + 请求响应对象 ✅
│   └── errors.py        # 错误树（按阶段）✅
├── kernel/              # L1：调度
│   ├── source.py        # Source 门面 + _execute（不可覆写）✅
│   ├── catalog.py       # 目录解析、名称校验、候选名提示 ✅
│   ├── plan.py          # Plan / Step；follow_cursor 支持 Link 式续页 ✅（时间窗分页待 P3）
│   └── pipeline.py      # 中间件装配顺序（P3）
├── transport/           # L2：协议收发
│   ├── memory.py        # 假传输：计次、注入故障 ✅
│   ├── callable.py      # 函数即传输，调用方接入自有协议 ✅
│   ├── http.py          # 标准库 HTTP：路径模板 + Link 分页 + JSON 写 ✅
│   ├── sql.py           # DB-API + offset 分页 + 追加写 ✅
│   ├── file.py          # 本地文本文件（只读）✅
│   ├── csv.py           # CSV 文件：读原文，写追加 / 整体替换 ✅
│   └── sdk.py           # 厂商 SDK 适配：调用、长任务、错误映射 ✅
├── reader/              # L2：响应 → 记录
│   ├── records.py       # 行式映射 + 声明式 field_map ✅
│   ├── columns.py       # 列式映射 ✅
│   ├── json.py          # JSON 点路径取值 ✅
│   ├── xml.py           # RSS / Atom，去命名空间 ✅
│   ├── mapping.py       # 四种解码器共用的字段映射 ✅
│   └── csv.py           # CSV 文本 + 按类型转换 ✅
├── encoder/             # L2：记录 → 载荷，reader 的镜像
│   ├── json_rows.py     # 列键映射列表（HTTP 写）✅
│   └── table_rows.py    # 列名 + 位置化行（SQL 写）✅
│   # 分页不是 reader 的模块：offset 在 transport/sql，Link 在 transport/http，
│   # 续页由 kernel/plan 的 follow_cursor 驱动（ADR-0013）
├── policy/              # 跨切面：被装配，不被继承
│   ├── engine/          # 调度：稳定，不随源变（ADR-0008）
│   │   ├── backoff.py   # 指数 + 抖动 + 上限 ✅
│   │   ├── retry.py     # 按错误判定，服从 Retry-After ✅
│   │   ├── rate_limit.py # 令牌桶 ✅
│   │   ├── credentials.py # 显式 → 环境变量 → 结构化失败 ✅
│   │   ├── token_client.py # urllib 表单 POST，可共用限流器 ✅
│   │   └── auth.py      # 令牌缓存、提前刷新、401 单次重试、脱敏 ✅
│   └── schemes/         # 协议：随机制增长，不随源增长
│       ├── api_key.py   # 头或查询串 ✅
│       ├── bearer.py ✅
│       ├── basic.py ✅
│       ├── oauth2_client_credentials.py ✅
│       ├── oauth2_refresh_token.py   # 未实现（欠账 #23 之外，refresh_token 流）
│       ├── jwt_keypair.py            # 未实现（需非对称加密，欠账 #25）
│       └── hmac_signature.py         # 通用 HMAC 签名，经传输注入 ✅
├── sources/             # L3：具体源
│   ├── sqlite.py        # Chinook 形状 ✅
│   ├── rest_json.py     # GitHub 形状：HTTP + JSON + Link 分页 ✅
│   ├── rss.py           # BBC 形状：HTTP + XML ✅
│   └── csv_file.py      # 本地 CSV：离线可跑的最小完整源，读写双向 ✅
├── __main__.py          # CLI：catalog / tools / fetch ✅
├── catalogs/            # L4：名字 → 工厂的注册表 ✅
└── export/
    ├── frame.py         # to_records / to_frame / frames（pandas 延迟导入）✅
    ├── jsonl.py         # to_jsonl / write_jsonl ✅
    └── mcp.py           # 目录 → tool 描述（纯 dict，不依赖 MCP SDK）✅
tests/
├── contract/            # 任何源必须通过的套件
│   └── test_composition.py   # 增量拼装：每机制 ≥2 个见证组合（ADR-0007）
├── shadow/              # 影子实现：只压测接口宽度，不进 src、不可用于生产
├── unit/
└── fixtures/            # 录制的真实响应，契约测试读它，不打网络
scripts/
├── check_imports.py     # 分层与零依赖校验 + 变更形状归类（ADR-0009）
├── check_composition.py # 机制见证组合校验（ADR-0007）
└── scaffold.py          # 关系库 → DatasetSpec 生成
docs/
```

## 5. 核心概念

| 名词 | 归属层 | 一句话定义 | 谁创建 |
| --- | --- | --- | --- |
| `Kind` | contract | 数据集语义分类，决定默认分页/去重/增量（ADR-0004） | 声明时写死 |
| `Field` / `Schema` | contract | 列名、类型、可空性；`Schema` 是有序 `Field` 集合 | 声明时写死 |
| `Record` | contract | 一行数据，按 `Schema` 顺序对齐的值元组 | reader |
| `RecordBatch` | contract | 结果信封：`schema` + `rows` + `provenance` + `cursor`（ADR-0002） | kernel |
| `Provenance` | contract | 源、数据集、参数、取数时刻、耗时、物理请求数、缓存命中 | kernel |
| `ParamSpec` | contract | 参数名、类型、是否必需、默认值；可导出为 JSON Schema | 声明时写死 |
| `DatasetSpec` | contract | 一套数据的完整声明：名称、`kind`、参数、输出、分页策略 | 源作者 |
| `SourceSpec` | contract | 一个源的声明：id、传输、鉴权、限流、重试 | 源作者 |
| `Query` | contract | 校验后的类型化取数请求（不是字典） | kernel（由门面翻译） |
| `Cursor` | contract | 分页位置；`None` 表示取尽 | plan / reader |
| `Transport` | transport | 一个方法：送出协议请求，返回原始响应 | 库内置 |
| `Reader` | reader | 把某源响应翻译成 `Record` 序列（分页语义在此） | 源作者或内置 |
| `Authenticator` | policy | 提供令牌 / 签名，并处理一次 401 | 库内置或源作者 |
| `Source` | kernel | 门面：`catalog()` / `fetch()` / `stream()` / `open()` / `close()` | 源作者（子类） |
| `Catalog` | kernel | 一个源声明的 N 个 `DatasetSpec`，可枚举、可校验 | 源作者 |

**术语纪律**：`源`(Source) 指一个连接目标；`数据集`(Dataset) 指源内的一套数据；
`批次`(Batch) 指一次返回；`页`(Step/Page) 指一次物理请求。四者不可混用。

## 6. 一次取数的流程（DF-1）

以 `fetch("equity.bars.minute", symbols=[...], start=..., end=...)` 为例：

| 步骤 | 执行者 | 动作 | 可失败点 |
| --- | --- | --- | --- |
| 1 | `Source.fetch` | 字符串 → `DatasetSpec`，参数校验 → `Query` | `DatasetNotFoundError` / `ParamError` |
| 2 | `plan.py` | 按 `kind` 与 `max_span` 切成有序 `Step[]` | `SpecError` |
| 3 | `pipeline.py` | 取令牌（缓存命中则跳过） | `AuthError` |
| 4 | `pipeline.py` | 限流等待 | 超时 → `RateLimitTimeout` |
| 5 | `transport` | 发请求，带超时与重试 | `TransportError`（可重试/不可重试） |
| 6 | `reader` | 解码、按 `field_map` 映射、类型转换 | `DecodeError` |
| 7 | `kernel` | 校验 schema 全等，聚合批次，写 `provenance` | `SchemaMismatch` |

```mermaid
sequenceDiagram
    participant C as 调用方
    participant S as Source.fetch
    participant K as kernel.plan
    participant P as kernel.pipeline
    participant T as transport
    participant R as reader
    C->>S: fetch(dataset, params)
    S->>S: 解析 spec + 校验参数
    S->>K: Query → Step[]
    loop 每个 Step
        K->>P: 取令牌 → 限流 → 发送
        P->>T: send(request)
        T-->>P: raw response
        P->>R: decode(raw, spec)
        R-->>K: Record[]
    end
    K-->>C: RecordBatch(schema, rows, provenance, cursor)
```

**失败与补偿**

| 失败点 | 表现 | 已产生的副作用 | 处理 |
| --- | --- | --- | --- |
| 参数非法 | `ParamError` | 无 | 入口失败，不进管道 |
| 令牌获取失败 | `AuthError` | 无 | 不重试（凭据错误重试无意义） |
| 429 限流 | `RateLimitExceeded` | 已消耗一次额度 | 按 `Retry-After` 等待后重试，计入 `provenance.retries` |
| 网络中断 / 5xx | `TransportError(retryable=True)` | 无（无副作用请求） | 指数退避重试，上限后抛出 |
| 响应半截 | `DecodeError` | 无 | 不重试，抛原始响应片段供排查 |
| schema 不符 | `SchemaMismatch` | 无 | 整批作废，不得部分返回 |
| 中途 `break`（`stream`） | 正常结束 | 已消费的批次有效 | `finally` 释放连接，计数归零 |

## 7. 六条契约不变量

这六条由 `tests/contract/` 强制，任何源不通过即视为未完成。每条都对应前身库的一次真实失效。

| # | 不变量 | 违反后果 | v1 的失效形态 |
| --- | --- | --- | --- |
| 1 | 构造不产生 IO：`Source(...)` 不发请求、不建连接 | 单测必须打网络；import 即连库 | 三个源都在 `__init__` 里 `self.connect()` |
| 2 | `RecordBatch.schema` 必须与 `DatasetSpec.output` 全等，禁止裁剪或补空 | 下游按错类型加工，静默出错 | 靠 `isinstance(data, return_type)` 兜底 |
| 3 | 一切失败抛结构化异常，禁止返回空值冒充成功 | 失败变成空数据，污染下游 | `_make_request` 吞异常返回 `{}` |
| 4 | 分页对下游不可见；`stream` 中途停止不泄漏资源 | 下游各自算区间，边界漏数据 | 无分页概念 |
| 5 | 逻辑请求与物理请求分离：重试不改变计划步数 | 重试放大配额消耗，触发封禁 | 只在 REST 构造函数里配 retry，无计数 |
| 6 | 加源不改内核；改内核须符合三分法（机制 / 插槽 / 轴） | 每次接入都动核心，回归风险累积 | 领域包与驱动包混在同一个 `__init__` 导出 |

不变量 6 用**三分法**判定，不用二分法（二分法在第一个 `point_series` 就会失效，详见 ADR-0009）：

| 档位 | 例子 | 允许动哪 | 要 ADR |
| --- | --- | --- | --- |
| 加机制 | `reader/parquet.py`、`schemes/oauth2_refresh_token.py` | 只新增文件 + 一行注册 | 否 |
| 填插槽 | 实现 `point_series` 的默认策略、往已有钩子加一种分页 | 内核枚举 / 策略表，**≤50 行、不跨两文件、不改 `_execute` 顺序** | 否 |
| 加轴 | 订阅、写回、事务 | `fetch` 流程本身 | **是** |

内核中永远不允许出现 `if source_id == ...`。判定由 `scripts/check_imports.py` 归类 diff 执行：
档位为「轴」而 PR 未引用 ADR 编号时退出码非 0。

何时承认抽象失败、允许加轴，用**三次法则**（ADR-0010）：第一次、第二次在源内部绕过并记债，
第三次才下沉；绕过只许在源内，不许在内核。三条可观测信号（同一处内核被改三次 / `plan()` 超 150 行 /
`scheme` 开始读 response）任一出现即触发内审核并记入内核变更台账。

## 8. 公共 API 面与扩展点

公共面就是 `__all__` 列出的名字，其余一律内部。下图只给形状，不给实现。

```python
# 门面（草案，非实现）
class Source:
    def catalog(self) -> Catalog: ...
    def open(self) -> None: ...
    def close(self) -> None: ...
    def fetch(self, dataset: str, /, **params: Any) -> RecordBatch: ...
    def stream(self, dataset: str, /, **params: Any) -> Iterator[RecordBatch]: ...
```

**写一个新源要动什么**（这是本设计的验收口径）：

| 要写 | 是否必需 | 说明 |
| --- | --- | --- |
| 一个 `Source` 子类 | 是 | 通常 10 行以内：`spec` 与 `datasets` 两个类属性 |
| N 个 `DatasetSpec` | 是 | 手写 / `scaffold` 生成 / `dynamic=True` 反射 |
| 一个 `Reader` 或声明式 `field_map` | 是 | 声明式覆盖 80%，剩余用钩子 |
| 一个 `Authenticator` | 视源而定 | 内置 APIKey / Bearer / OAuth2 client_credentials 覆盖多数 |
| 覆写 `plan()` | 少数情况 | 默认实现覆盖四种分页范式 |
| **修改内核** | **禁止** | 需要改内核即说明抽象切错，须走 ADR |

## 9. 阶段计划

每个阶段结束都必须过门禁；门禁不绿不得进入下一阶段。

| 阶段 | 交付物 | 验收标准 | 门禁 |
| --- | --- | --- | --- |
| **P0** 定稿 | 本文件、ADR 全集（`docs/adr/`）、`tech-debt.md`；库型骨架（`pyproject.toml`、`py.typed`、CI、`check_imports.py`、契约测试骨架） | 空骨架六道门全绿；`check_imports.py` 能对故意反向的 import 报错。**2026-11-30 完成**：36 例通过，两道门禁均有反例测试 | `ruff format/check` · `mypy` · `check_style.py` · `pytest` · `build` + `twine check` |
| **P1** 内核 | `contract/` 全部类型、`kernel/` 门面与计划、`transport/memory.py`、一个假源 | 假源端到端跑通；契约测试 ≥20 条；**增量拼装测试通过**（每机制 ≥2 个见证组合）；不变量 1/2/3/6 有用例。**2026-12-01 完成**：97 例通过，四个见证组合实跑 | 同上 |
| **P2** 三形态 | `sources/sqlite.py`（Chinook）、`sources/rest_json.py`（GitHub API）、`sources/rss.py`（BBC）；`tests/shadow/` 影子签名器 | 三源通过同一套契约，且**压满六根轴**（见 `source-coverage.md`）；每种 `kind` 至少一个源；不变量 4/5 有用例；`plan()` 覆写相似度评审。**2026-12-02 完成**：115 例通过，10 个见证组合实跑，8 个机制全覆盖 | 同上 |
| **P2b** 写回与 SDK | `contract/` 加 `WriteSpec` / `WriteMode` / `WriteReceipt` / `Encoder`；`kernel/source.py` 加 `write()`；`transport/sdk.py`；端口改 `TransportCapabilities` | 不变量 7–9 有用例；`sdk × records` 见证组合通过；只读数据集拒绝写；`import datainfra` 不拉起任何 SDK。**2026-12-02 完成**：229 例通过，18 见证组合，13 机制全覆盖；SQL 写限定追加（欠账 #29） | 同上 |
| **P3** 策略 | `policy/` 四件套、错误分类、`provenance` 全字段 | 断网 / 429 / 超时 / 半截响应 / 令牌过期各有确定行为与用例；**重试策略必须读 `WriteMode`**（写回在 P2b，暂未接）。**2026-12-02 完成**：163 例通过，16 个见证组合，11 个机制全覆盖；`WriteMode` 联动随 P2b 补 | 同上 |
| **P4** 出口与领域 | `export/`（pandas、JSONL、MCP 描述）、`catalogs/`、CLI、文件传输（读写） | 目录导出通过 JSON Schema 校验；pandas 出口在 extras 下可用。**2026-12-02 完成**：`python -m datainfra` 三个子命令，六个示例可跑；`scaffold.py` 与领域目录推迟（欠账 #31） | 同上 + 装机冒烟 |
| **P5** 发布 | 版本策略、CHANGELOG、发布流水线 | 干净 venv 装 wheel 后能取一次真数据；`import datainfra` 不引入第三方包 | 同上 |

**P2 是唯一的返工窗口。** 三个形态（无网络的关系库、带鉴权与分页的 REST、无分页的 XML 流）差异最大，
若抽象撑不住，必须在 P2 结束前回退到 ADR-0001 的三层方案，而不是带着问题进 P3。

## 10. 已定事项

六项于 2026-11-30 确认，不再作为开放问题。

| # | 事项 | 结论 | 影响 |
| --- | --- | --- | --- |
| 1 | 包名 | `datainfra`，与仓库名一致 | 发布前查 PyPI 是否被占 |
| 2 | v1 样本源 | Chinook（SQLite）、GitHub API（OAuth2/Bearer）、BBC RSS；均无需付费凭证 | P2 靶子，见 `sample_sources/` |
| 3 | 与前身库 | 全新重写，不做兼容层；`data_retrieval` 只作参考 | 无迁移负担 |
| 4 | 发布 | PyPI；私有 index 若存在，作为额外 target 而非唯一 target | CI 用 Trusted Publishing |
| 5 | 凭据 | 构造参数优先 → 环境变量 `DATAINFRA_<SOURCE>_<KEY>` 兜底 → 都没有抛 `MissingCredential`；`Secret` 包装保证 `repr` 与日志脱敏 | 决定所有源的配置写法 |
| 6 | Python | 开发与主测 3.14；`requires-python = ">=3.12"` | 见下段 |

第 6 项有一个容易忽略的分层：**用哪个解释器开发**（3.14，你本机）与**允许用哪一档语法**（3.12）
是两件事。写成 `>=3.14` 等于把语法预算也钉死在 3.14，日后公司老环境装不上时就只能改代码，不能再改元数据。
因此取 `>=3.12`（可用 `match`、PEP 695 泛型），CI 矩阵跑 3.12 / 3.13 / 3.14。
若决定钉死 3.14，只需改 `pyproject.toml` 一行，风险已登记 `tech-debt.md` #12。

## 11. 风险与推翻条件

设计得对不对，不看它多优雅，看它在什么信号下必须被推翻。

| 风险 | 触发信号 | 应对 |
| --- | --- | --- |
| 分层过度 | P2 三类源的 `plan()` 覆写相似度 < 50%，或某源 `plan()` 超过 150 行 | 回退 ADR-0001 的三层方案，新建 ADR 取代 |
| 目录说谎 | 契约测试中 spec 与录制响应不符的用例 ≥2 个 | 收紧为「spec 必须由 fixture 生成」，禁止手写输出 schema |
| 信封过重 | 单批次 > 10 万行时内存告警 | 引入分块（`chunk_size`），属破坏性变更，走 ADR |
| 抽象漏掉真实形态 | 出现「必须改内核才能接的源」 | 停止接入，先改抽象并补 ADR；不改内核硬接 |
| 公司项目被迫兼容 | 业务方要求语义化版本冻结 | 0.x 阶段快速演进，1.0 后只加不改；冻结前完成 P5 |
| 性能不达标 | 日频批量回补超过可接受时长 | 优先加并发调度（调用方侧），而非改内核 |

## 12. 文档索引

| 文件 | 内容 |
| --- | --- |
| `docs/README.md` | 项目快照、文档索引、当前状态 |
| `docs/notes/design-v1.md` | 本文件：方案与计划 |
| `docs/notes/legacy-review.md` | 前身库评审：15 条失效与证据 |
| `docs/notes/source-coverage.md` | 约 40 个源类别折算为约 10 个机制实现的逐类账 |
| `docs/adr/0001` ~ `0006` | 分层、信封、同步内核、数据集 kind、调度归属、目录先行 |
| `docs/adr/0007` ~ `0010` | 六轴与拼装测试、policy 内外分层、内核变更三分法、抽象失败信号 |
| `docs/adr/0011` ~ `0012` | 写回作为第二条管道、第三方 SDK 接入与能力声明 |
| `docs/tech-debt.md` | 已知欠账与刻意取舍 |
| `docs/dev-log.md` | 变更记录 |
