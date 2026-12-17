# 面向 Agent 的使用指南

> 读者：用 `datainfra` 搭建数据平台的 AI Agent。人类向的说明见根目录 `README.md`。
> 版本：0.9.x｜最后核对：2026-12-17
>
> 读法：§1 是全量 API 面（照抄即可，不要凭记忆猜签名）；§2 是决策表；§3 是可运行骨架；
> §4 是会被踩的坑（先看这节，能省掉一半调试）；§5–§6 是建平台与领域建议。

## 0. 它是什么，不是什么

**是**：一条管道。把「第三方数据」变成「带 schema 与出处的 `RecordBatch`」——重试、限流、鉴权、
翻页、解码、校验、出处记录都在管道里，写一次管到所有源。

**不是**：分析框架、调度器、存储引擎、建模工具。库里没有 cron、没有表、没有特征工程。
它的输出是一个不可变的行集，剩下的由你接（pandas / SQLite / DuckDB / Parquet）。

**判断标准**：如果你在写 `requests.get` + 手工 `while` 翻页 + 自己数重试次数，说明你在重造它；
如果你在它里面加「计算 RSI」「拼接连续合约」，说明你在滥用它。

## 1. API 面（全量）

### 1.1 四个入口（`Source`）

```python
Source.fetch(dataset, /, **params) -> RecordBatch              # 全量物化，一页不留
Source.stream(dataset, /, **params) -> Iterator[RecordBatch]   # 逐页产出，大区间用它
Source.write(dataset, rows, /, *, idempotency_key=None, **params) -> WriteReceipt
Source.catalog() -> Catalog        # .names() / .get(name) -> DatasetSpec
```

`params` 必须与 `DatasetSpec.params` 里声明的一一对应：未声明的键 → `ParamError`；
类型不符 → `ParamError`（`date` / `datetime` 参数请传真正的对象，不要传字符串）。

### 1.2 声明类型

```python
DatasetSpec(name, kind, output, params=(), description="", locator="", write=None)
ParamSpec(name, type, required=False, description="")
Field(name, type, nullable=True)
WriteSpec(mode, max_batch_rows=500, key_fields=(), method="POST", description="")
```

| 枚举 | 取值 | 用途 |
|---|---|---|
| `FieldType` | `string` `integer` `float` `boolean` `datetime` `date` `json` | 列类型声明；`CsvReader` 按此做类型转换，其余解码器保留载荷原生类型，内核校验列签名一致性 |
| `Kind` | `snapshot` 当前值无时间轴 · `series` 实体+时间 · `table` 业务键 · `document` 追加文档 · `point_series` 位置+时间 | 决定默认分页/去重/增量语义 |
| `WriteMode` | `append` `upsert` `replace` `insert_only` | 传输不支持的模式会报 `CapabilityError` / `SpecError`；`replace` 不允许多批拆分 |

`locator` 是「在哪」：HTTP 路径模板（`/repos/{owner}/{repo}/issues`）、文件名、表名。
模板里的 `{name}` 会被同名**参数**填掉，剩下的参数走查询串 / 列过滤。

### 1.3 结果对象

```python
RecordBatch(schema, rows, provenance, cursor)
  .row_count  .is_empty
  .to_records() -> list[dict]        # 零依赖
  .to_dataframe() -> pandas.DataFrame  # 需要 extras[pandas]
  .to_json(indent=None) -> str       # 一个数组
  .to_jsonl() -> str                 # 一行一个对象

Record.values            # tuple，按 schema 顺序
Record.as_dict(schema)   # 需要传 schema

Provenance: source, dataset, requested_at, duration_ms, physical_requests,
            retries, rate_limit_wait_ms, retry_owner, cache_hit, params
  .as_dict()

WriteReceipt: dataset, mode, batches, rows_written, provenance, payload
```

`provenance` 不是装饰：`physical_requests` 是真实发出的请求数（含重试），`params` 是本次查询
用的参数快照。**存进你的库**——数据出问题时，这是唯一能证明「这行从哪来、什么时候取的」的东西。

### 1.4 现成源

| 类 | 签名要点 | 覆盖场景 |
|---|---|---|
| `RestJsonSource` | `base_url`, `*, timeout, headers, datasets, records_path="$", field_map=None, transport, policies, max_steps=100, paging=None, missing_nullable_as_none=False` | JSON over HTTP；`records_path` 与 `field_map` 均支持点路径，`paging` 支持 `OffsetPaging` / `TokenPaging` 声明式翻页 |
| `CsvFileSource` | `root`, `*, datasets, policies, transport` | 本地 CSV，读 + 追加（`WriteSpec(APPEND)`） |
| `SqliteSource` | `connection`（自己开的 `sqlite3.Connection`）, `*, page_size=500, policies` | Chinook 样本源（`chinook.tracks`，仅 `append`/`insert_only`）；自定义表请写 `Source` 子类 + `SqlTransport` |
| `RssSource` | `feed_url`, `*, item_tag="item", timeout, field_map, dataset_name="news.items", ...` | RSS / Atom |

### 1.5 策略

```python
Policies(retry=RetryPolicy(max_attempts=3, backoff=Backoff()), rate_limit=TokenBucket(rate, burst), auth=...)
```

| 鉴权方案 | 构造（须包一层 `AuthManager` 再传给 `Policies(auth=...)`） |
|---|---|
| API Key | `AuthManager(ApiKey(Secret("k"), header="X-API-Key"))` 或 `AuthManager(ApiKey(secret, query_param="api_key"))` |
| Bearer | `AuthManager(Bearer(Secret("token")))` |
| Basic | `AuthManager(Basic("user", Secret("pw")))` |
| OAuth2 | `oauth2_manager(OAuth2ClientCredentials(token_url, client_id, Secret("secret"), scope))` |
| HMAC | `HmacSignature(Secret("s"), key_id="kid")`（传给 `HttpTransport(signer=...)`，不走 `Policies.auth`） |

凭据从哪来：`resolve_credential(source="eia", name="api_key")`，查找顺序是显式值 → 环境变量
`DATAINFRA_EIA_API_KEY`（命名规则见 `policy.env_variable`）。**永远不要把凭据写进代码或声明**。

### 1.6 错误：类型即处置方式

| 错误 | 含义 | 你该做什么 |
|---|---|---|
| `SpecError` | 声明/接线写错了（程序错误） | 改代码，不要 `except` 掉 |
| `ParamError` | 参数未声明或类型不符 | 改调用方 |
| `DatasetNotFoundError` | 数据集名不存在 | 先 `catalog()` |
| `MissingCredentialError` | 凭据缺失 | 配环境变量 |
| `AuthError` | 401/403 | 换凭据；不要重试 |
| `RateLimitError` | 429（带 `Retry-After`） | 退避；`TokenBucket` 应提前挡住 |
| `TransportError` | 网络/5xx | 可重试，策略已处理 |
| `DecodeError` | 响应解不开（非 JSON、DOCTYPE、编码错） | 看 `records_path` 与真实响应 |
| `SchemaMismatchError` | 列与声明不符 | 供应商改了结构，改声明 |
| `PageLimitError` | 超过 `max_steps` | 收窄查询或调大 `max_steps` |
| `CapabilityError` | 传输不支持该写模式 | 换源/换模式 |
| `PartialWriteError` | 写了一半失败 | 用 `idempotency_key` 重放 |
| `ExportError` | 转换失败（缺 pandas / 不可序列化） | 装 extras 或换 `to_records()` |

## 2. 决策表：接一个新数据源

| 情况 | 做法 | 新增代码 |
|---|---|---|
| JSON + 标准分页（Link / 单页） | 写 `DatasetSpec`，直接用 `RestJsonSource` | 0 行 |
| 字段名是 `t`/`c` 或嵌套在对象里（如 `homeTeam.id`） | `field_map={"ts": "t", "home_id": "homeTeam.id"}`（可空字段可能缺键时加 `missing_nullable_as_none=True`） | 0 行 |
| 行藏在 `{"data": {"items": []}}` | `records_path="$.data.items"` | 0 行 |
| **offset / skip 分页** | 传 `paging=OffsetPaging(offset_param="offset", limit_param="length", page_size=500, records_path="$.response.data")`（§3.3） | 0 行 |
| 下一页 token 在**响应正文**里 | 传 `paging=TokenPaging(token_param="cursor", token_path="$.next_cursor")`（§3.4） | 0 行 |
| **GraphQL POST API**（含时间窗 × 窗内游标二维分页） | 用 `GraphqlTransport(inner, queries=..., variables_builder=..., cursor_extractor=...)` 包装 `HttpTransport`/`HttpxTransport`（§3.5） | ~25 行 |
| **需要连接池 / Cookie 保持 / HTTP/2** | 安装 `datainfra[httpx]`，将 `HttpTransport` 换为 `HttpxTransport` | 1 行 |
| 请求要签名（HMAC） | 写 `signer` 传给 `HttpTransport(signer=...)` | ~20 行 |
| 非 HTTP（DB / 文件 / S3） | `SqliteSource`、`CsvFileSource`，或自己实现 `Transport` | 视情况 |
| 新协议（gRPC / WebSocket / SDK） | 实现 `Transport` 端口（`send` / `close` / `capabilities`） | ~60 行 |

**永远不要**把某家供应商的代码加进 `datainfra` 的 `src/`。库里的四个源是「四种接入形态的参照」，
不是「已支持的供应商」。你的供应商代码放自己项目里，目录结构见 `docs/notes/adding-a-source.md`。

## 3. 骨架（复制即用）

### 3.1 声明 + 取数（最短闭环）

```python
from datetime import date

from datainfra import DatasetSpec, Field, FieldType, Kind, ParamSpec, Schema
from datainfra.sources import RestJsonSource

SETTLEMENTS = DatasetSpec(
    name="ng.settlements",
    kind=Kind.SERIES,
    output=Schema(fields=(
        Field(name="trade_date", type=FieldType.DATE, nullable=False),
        Field(name="contract", type=FieldType.STRING, nullable=False),
        Field(name="settle", type=FieldType.FLOAT),
        Field(name="volume", type=FieldType.INTEGER),
    )),
    params=(
        ParamSpec(name="contract", type=FieldType.STRING, required=True),
        ParamSpec(name="start", type=FieldType.DATE, required=True),
    ),
    locator="/futures/{contract}/settlements",
)

source = RestJsonSource(
    "https://api.example.com/v1",
    datasets=(SETTLEMENTS,),
    records_path="$.data",
    field_map={"trade_date": "d", "settle": "s"},
)
batch = source.fetch("ng.settlements", start=date(2026, 12, 1), contract="NGZ26")
print(batch.row_count, batch.to_records()[0], batch.provenance.as_dict())
```

### 3.2 鉴权 + 限流 + 重试

```python
from datainfra import Policies, Secret
from datainfra.policy import ApiKey, AuthManager, Backoff, RetryPolicy, TokenBucket

policies = Policies(
    auth=AuthManager(ApiKey(Secret("..."), header="X-API-Key")),  # 或用 resolve_credential 从环境变量取
    rate_limit=TokenBucket(rate=5, burst=5),                      # 每秒 5 次，允许突发 5
    retry=RetryPolicy(max_attempts=4, backoff=Backoff(base=0.5, factor=2.0)),
)
source = RestJsonSource("https://api.example.com/v1", datasets=(SPEC,), policies=policies)
```

### 3.3 offset 分页（`0.8.0` 声明式，零胶水代码）

```python
from datainfra.sources import RestJsonSource
from datainfra.transport import OffsetPaging

# EIA / FRED 等 offset 分页 API：直接声明参数名、页大小与数据路径即可自动翻完所有页
source = RestJsonSource(
    "https://api.eia.gov/v2",
    datasets=(EIA_SPEC,),
    records_path="$.response.data",
    paging=OffsetPaging(
        offset_param="offset",
        limit_param="length",
        page_size=500,
        records_path="$.response.data",
    ),
)
```

时间序列更稳的做法也可以**按日期窗切片**（覆写 `plan()` 发多个 `Step(params={"start": ..., "end": ...})`），每步独立幂等。

> 未传 `paging=OffsetPaging(...)` 时，`HttpTransport` 仍拒绝裸 `Cursor(offset=...)`（防止静默重复第一页）。SQL 传输原生支持 offset 并可通过 `order_by` 固定排序。

### 3.4 正文游标分页（`0.8.0` 声明式，零胶水代码）

```python
from datainfra.sources import RestJsonSource
from datainfra.transport import TokenPaging

# Notion / Stripe / Polygon 等正文游标 API：声明令牌路径与请求参数名即可自动续页
source = RestJsonSource(
    "https://api.example.com/v1",
    datasets=(SPEC,),
    records_path="$.items",
    paging=TokenPaging(token_param="cursor", token_path="$.next_cursor"),
)
```

如需处理非 JSON 协议，仍可包一层自定义 `Transport`（完整示例见 `examples/07_vendor_source/`）。

### 3.5 GraphQL + 二维分页（时间窗 × 窗内游标，`0.9.0`）

```python
from datainfra import Cursor, Plan, Source, Step
from datainfra.reader import JsonReader
from datainfra.transport import GraphqlTransport, HttpxTransport

# HttpxTransport（需 pip install "datainfra[httpx]"）提供 Keep-Alive 连接池与 Cookie 保持；
# 若无需连接池，可直接换成零依赖的 HttpTransport
inner = HttpxTransport("https://api.example.com/graphql/base/")
transport = GraphqlTransport(
    inner,
    queries={"matchList": MATCH_LIST_GQL},
    operation_names={"matchList": "matchList"},
    variables_builder=lambda req: {
        "startDate": req.params["start_date"],
        "endDate": req.params["end_date"],
        "startIndex": req.cursor.offset if req.cursor and req.cursor.offset else 1,
        "endIndex": (req.cursor.offset if req.cursor and req.cursor.offset else 1) + 19,
    },
    cursor_extractor=lambda doc, req: ...,  # 耗尽返回 None，否则返回 Cursor(offset=next_idx)
    owns_inner=True,
)
# plan() 返回多个带 Step.params 的时间窗 + follow_cursor=True：
# 内核会先追完每个时间窗内的全部游标（全程保留该窗的 Step.params），再切到下一个时间窗
reader = JsonReader(
    records_path="$.data.matches",
    field_map={"match_id": "id", "home_id": "homeTeam.id"},
    missing_nullable_as_none=True,
)
```

### 3.6 写入（SQLite 为例）

```python
import sqlite3
from datainfra.sources import SqliteSource

connection = sqlite3.connect("market.db")
source = SqliteSource(connection)

# SqliteSource 内置 chinook.tracks（列名按声明 schema 的 snake_case 传，TableRows 会映回表列名）
# 写自定义表请继承 Source + 注入 SqlTransport + TableRows
rows = [{"track_id": 10, "name": "demo", "album_id": 1, "unit_price": 1.29}]
receipt = source.write("chinook.tracks", rows, idempotency_key="demo-batch-1")
print(receipt.rows_written, receipt.batches, receipt.mode)
```

- 重放安全的模式（`replace` / `upsert` / 带 `idempotency_key`）才会自动重试；
  `append` 重放会产生重复行，内核默认不重试；
- 多批写入时，`idempotency_key` 会自动派生为 `<key>:0`、`<key>:1`…，避免后续批次被服务端误当重放；
- `WriteMode.REPLACE` 要求单批原子替换：传入行数超过 `max_batch_rows` 会直接抛 `SpecError`（避免后批覆盖前批）；
- 写入值是**按声明列顺序**取的，多一列少一列都会被拒（`ParamError`）。

### 3.7 注册表 + CLI / MCP

```python
# my_platform/registry.py —— 唯一被 CLI 与 Agent 发现的入口
# 默认工厂名为 build_registry（如需改名，CLI 传 --factory <name>）
from datainfra.catalogs import SourceRegistry

def build_registry() -> SourceRegistry:
    return SourceRegistry().register("ng", make_ng_source).register("eia", make_eia_source)
```

```bash
datainfra --module my_platform.registry catalog
datainfra --module my_platform.registry tools                  # MCP 工具描述（JSON）
datainfra --module my_platform.registry fetch \
  --source ng --dataset ng.settlements --params '{"contract": "NGZ26"}' --format jsonl
```

`registry_tool_specs(registry)`（单源用 `tool_specs(source.catalog())`）直接产出可以被 LLM 当函数调用的描述——**这是把源接进 Agent 的最短路径**，
不要另写一套 schema。

> `0.8.0` 起：CLI `--params` 会自动经 `datainfra.export.coerce_json_params(spec, params)` 把声明为 `DATE`/`DATETIME` 的 ISO 8601 字符串解析成 `date`/`datetime`；自建 MCP 宿主也可直接复用该函数。

## 4. 陷阱（按踩坑频率排序）

| # | 现象 | 原因 | 修法 |
|---|---|---|---|
| 1 | `ParamError: unknown parameter` | 参数没写进 `DatasetSpec.params` | 声明它；不要在调用方偷偷传 |
| 2 | 解出来 0 行 | `records_path` 少了 `$` 前缀 | 点路径必须 `$.data`，`$` 表示整个文档 |
| 3 | 翻页在报错 | HTTP 传输遇到 `token`/`offset` 游标直接拒绝 | 见 §3.3 / §3.4，别指望它自己猜参数名 |
| 4 | 重跑后数据翻倍 | 用了 `append` 且没有幂等键 | 用 `upsert`/`replace`，或给 `idempotency_key` |
| 5 | `至多 max_steps` 报错 | 默认 100 页上限 | 调 `max_steps`，或收窄查询 |
| 6 | 内存炸了 | `fetch()` 全量物化 | 改用 `stream()` 增量落盘 |
| 7 | 凭据出现在日志里 | 把 key 声明成了 `ParamSpec` | 凭据走 `Policies(auth=...)`；`provenance.params` 会记录参数值 |
| 8 | `refusing to send credentials ... plain http` | 带凭据的请求走了非回环 http | 换 https（这是故意的） |
| 9 | `CapabilityError: upsert` | CSV 只有 `append`/`replace` | 换 SQLite 存，或自己按主键合并 |
| 10 | 表头错位 | 追加时用「文件非空即认为有表头」的启发式 | 别复用别人手工维护的 CSV |
| 11 | `ExportError: pandas is required` | 没装 extras | `pip install datainfra[pandas]` |
| 12 | `to_dataframe` 说没登记转换器 | 绕过了包门面（手工 load 单文件） | 用 `import datainfra...` 正常导入即可 |

补充两条不写在错误里的：

- **`fetch()` 是快照语义**：两次调用之间源变了，结果就不同。要可复现，就存下 `provenance` 与原始响应。
- **声明是接口**：给已有 `DatasetSpec.output` 加/改字段，等于对下游破坏性变更。要么加字段且给默认，
  要么新开 dataset 名。

## 5. 建平台：五层，边界不要糊

```
collect  →  store  →  normalize  →  derive  →  serve
(联网)     (落盘)     (纯函数)       (纯函数)    (给人和 Agent)
```

| 层 | 做什么 | 硬规则 |
|---|---|---|
| **collect** | 只调用 `source.fetch/stream`，把**原始行 + provenance** 写进落地表 | 不许在这里算指标；不许改值；一次调用对应一条 provenance 记录 |
| **store** | 原始表（append-only，带 `ingest_ts` 与 `provenance`）+ 规范表（按主键 upsert） | 原始层永不 UPDATE；规范层按业务键去重 |
| **normalize** | 原始行 → 规范行（改名、转类型、补维度） | 纯函数，无网络，可重放；表名与列名在这里定死 |
| **derive** | 连续合约、收益率、波动率、赛果聚合 | 只读规范层；输出带「基于哪次快照」的标记 |
| **serve** | `batch.to_dataframe()` / 查库 / 给 Agent 的 tool | 不许在这里联网 |

为什么这么分：`collect` 会变（供应商换字段、换端点），`derive` 不会。把两者混在一起，
每次供应商改动都要重算历史——而重算历史时你往往已经拿不到当初的数据了。

**存原始行的三个理由**：供应商会改历史（EIA 就修订过序列）；你的清洗逻辑会出错；
审计问「这个数哪来的」时，只有原始响应能回答。

## 6. 领域建议

### 6.1 时间序列 / 期货（Henry Hub 这类）

| 决策 | 建议 | 理由 |
|---|---|---|
| 时间戳 | 一律存 UTC，另存 `trade_date`（交易所本地日） | 结算日与 UTC 日会错位；夏令时每年咬一次 |
| 主键 | `(dataset, contract, trade_date)` 或 `(dataset, ts)` | 合约月是维度，不是字符串后缀 |
| 修订 | 用 `upsert` / `replace`，不要 `append` | 官方序列会回改历史值 |
| 连续合约 | **派生**，不要覆盖原始 | 换月规则会变；原始合约价不能丢 |
| 分页 | 优先按日期窗切片，其次 offset | 日期窗的每步幂等，重跑不错位 |
| 字段 | 区分 `settle` / `last` / `close` / `volume` / `open_interest` | 混成一个 `price` 之后再也拆不开 |
| 缺失 | 缺失就是 `None`，不要补 0 或前值 | 补值属于 derive 层，且必须留痕 |

**Henry Hub 具体路径**：现货日度基准（EIA 的 `RNGWHHD` 这类序列）与 NYMEX NG 期货结算价是两个
dataset，不要合并成一个 `price`——它们的发布时间、修订策略、交易日历都不同。EIA API v2 返回
`response.data` + `response.total`，分页用 `offset`/`length`：正是 §3.3 的场景，`records_path` 写
`$.response.data`。接之前先打一次单页请求，把真实响应存成 fixture（§7）。

### 6.2 体育赛事

| 决策 | 建议 | 理由 |
|---|---|---|
| 主键 | `(provider, event_id)` | 不同供应商的 id 会撞 |
| 比分 | `upsert`，不要 `append` | 比分是**可变事实**：live 会变，final 才是终值 |
| 拆分 | 赛程 / 结果 / 赔率 = 三个 dataset | 更新频率与可靠性完全不同；赔率还会消失 |
| 时间 | 开赛时间存 UTC + 场馆本地时区名 | 跨时区赛程最容易错在「日期」 |
| 状态 | 显式状态机（scheduled / live / final / postponed） | 用 `score is None` 推断状态必然出错 |

### 6.3 给 Agent 自己的工作纪律

1. **先 `catalog()`，再写代码**。字段名、参数名、类型都在声明里，凭记忆写出来的必然错。
2. **一次只接一个 dataset**，先让它端到端跑通，再谈抽象。三个源之后再考虑抽公共层。
3. **先离线，再联网**：录一份真实响应当 fixture，用假 transport 跑通解析与校验，
   最后才碰真 API。这样调字段映射时不会消耗配额、也不会被限流。
4. **不要用「常识」补数据**。拿不到就 `None` 或报错；模型补出来的价格和比分比缺失危险得多。
5. **验收看 provenance**：`physical_requests` 对得上页数、`retries=0` 且数据齐全，才算接对。
6. **写测试用假 transport，不要 mock 网络库**（`unittest.mock` 打 `urlopen` 会把重试与分页一起 mock 掉）。
7. **失败要响**：不要 `except Exception: pass`。库里的错误类型就是为了让你决定「重试 / 换凭据 / 改声明」。
8. **改声明前先想下游**：加列可以，改类型、改名、减少列都是破坏性变更。

## 7. 提交前的最小验证清单

```bash
pytest -q --cov                 # 覆盖率阈值 85%，低于即失败
python scripts/check_imports.py     # 依赖方向（改了这个库才需要）
python scripts/check_composition.py # 机制与见证（改了这个库才需要）
```

对**你新写的源**，至少要有：

- [ ] 假 transport 下的成功路径（离线、无网络）
- [ ] 一条畸形响应（缺字段 / 类型错）→ 确认抛 `SchemaMismatchError` 或 `DecodeError`
- [ ] 一条 401 → `AuthError`，一条 429 → `RateLimitError`
- [ ] 分页：断言 `physical_requests` 等于预期页数（这条能抓住「静默重复第一页」）
- [ ] `catalog()` 的描述与实现一致（字段数、参数名）

## 8. 相关文档

| 想知道 | 看 |
|---|---|
| 为什么这么设计（六根轴、不变量、ADR） | `docs/notes/design-v1.md`、`docs/architecture.md` |
| 新源放哪、拆几个文件 | `docs/notes/adding-a-source.md`、`examples/07_vendor_source/` |
| 安全边界与已接受的风险 | `docs/notes/security.md` |
| 已知欠账（哪些「看着缺」是故意的） | `docs/tech-debt.md` |
| 发布与回滚 | `docs/notes/release.md` |
