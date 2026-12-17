# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.9.0] - 2026-12-17

面向 GraphQL、二维切片分页与长连接采集场景的能力升级：支持静态时间窗 × 窗内游标二维分页、
标准库 `GraphqlTransport` 装饰器、嵌套 JSON 点路径 `field_map` 与可空缺键容忍，以及可选
`datainfra[httpx]` 连接池传输。

### Added

- **二维分页（静态切片 × 窗内游标）**：`Source._iter_batches()` 在 `Plan` 同时包含多个带
  `Step.params` 的静态步骤与 `follow_cursor=True` 时，逐个切片追完游标（全程保留当前切片的
  `Step.params`）再进入下一个切片，并统一受 `max_steps` 总请求上限保护。
- **`GraphqlTransport`（标准库零依赖）**：新增 `datainfra.transport.GraphqlTransport` 装饰器，
  可包装任意底层 `Transport`（`HttpTransport` / `HttpxTransport` / `MemoryTransport`），自动组装
  `{"query", "variables", "operationName"}` JSON POST 请求体，按 `locator` / `dataset` 路由查询
  模板，支持 `variables_builder` 与 `cursor_extractor` 钩子，并在 HTTP 200 响应携带非空
  `"errors"` 数组时直接抛出非可重试 `TransportError`（不再静默流向 `DecodeError`）。
- **嵌套点路径 `field_map` 与可空缺键容忍**：`reader/mapping.py`（共享于 `JsonReader` /
  `RecordsReader` / `RestJsonSource`）支持在 `field_map` 中使用点路径（如
  `{"home_id": "homeTeam.id"}`，精确平铺键名优先；中间层为 `None` 时自动解为 `None`）；新增
  显式可选参数 `missing_nullable_as_none: bool = False`（默认仍严格报错，开启后仅对
  `Field.nullable=True` 的缺键补 `None`，非空列缺键仍抛 `DecodeError`）。
- **可选 `datainfra[httpx]` extra（`HttpxTransport`）**：在 `pyproject.toml` 新增可选依赖组
  `httpx = ["httpx>=0.27"]` 与 `datainfra.transport.HttpxTransport`（函数内延迟导入，核心保持
  零第三方依赖），提供 Keep-Alive 连接池、跨页 Cookie 保持、可选 HTTP/2 与可注入外部
  `httpx.Client`；完整复用 `HttpTransport` 的路径模板、`OffsetPaging`/`TokenPaging`/`Link`
  分页、HMAC 签名、明文凭据拦截与同源/禁降级重定向边界。

### Changed

- `MemoryTransport.send()` 改为按 `bool(request.mode)` 识别写请求（不再以 `request.body is not None`
  判定），使 GraphQL 等 POST 读传输可直接使用 `MemoryTransport` 做离线测试；同时暴露只读
  `MemoryTransport.requests` 属性便于断言已发送的请求体。

## [0.8.0] - 2026-12-16

0.7.1 全量复审的第二批演进版本：HTTP 声明式 offset / token 分页、读写非空校验、SQL 多方言与
排序分页、CLI/MCP 日期边界桥接，以及策略与 SDK 适配增强。

### Added

- HTTP 声明式分页（提前关闭 `tech-debt #42` / `#38`）：新增 `OffsetPaging`（覆盖 EIA / FRED
  等 `offset` + `limit`/`length` 偏移分页）与 `TokenPaging`（覆盖 Notion / Stripe / Polygon 等
  响应正文游标分页），通过 `HttpTransport(paging=...)` 与 `RestJsonSource(paging=...)` 零胶水代码
  启用；未配置 `paging` 时保持原有 `Link` 头分页与 `SpecError` 守卫不变。
- `export.coerce_json_params(spec, raw)`：在 CLI 与 MCP 的 JSON 边界按声明解析 ISO 8601
  `DATE` / 时区感知 `DATETIME` 字符串（不放松 Python 侧 `ParamSpec.coerce()` 的严格类型语义）；
  `datainfra fetch --params` 现可直接调用含日期/时间参数的数据集。
- `SqlTransport` 新增可选 `placeholder`（支持 `"?"` 与 `"%s"`，兼容 PostgreSQL / MySQL 驱动）与
  `order_by`（过标识符白名单，确保 `LIMIT/OFFSET` 跨页顺序稳定），同时支持数据集声明的 `limit` /
  `offset` 参数。
- `OAuth2ClientCredentials` 新增 `auth_method="basic"`（RFC 6749 `client_secret_basic` HTTP Basic
  头认证）；`TokenClient.post_form` 与 `UrllibTokenClient.post_form` 支持可选 `headers` 参数。
- `SdkTransport` 透传直接返回的 `TransportResponse`（保留 `cursor`），解锁 SDK 适配器游标分页。

### Changed

- **行为收紧（非空校验）**：`Field.nullable=False` 现由读路径（`DecodedPage.__post_init__` 抛
  `DecodeError`）与写路径（`Source._records_from` 抛 `ParamError`）双侧强制执行。
- `RestJsonSource` 与 `RssSource` 缺省 `timeout` 改为读取 `SourceSpec.default_timeout`；
  `HttpTransport` 与 `UrllibTokenClient` 在构造期拒绝 `timeout <= 0`。
- `SqlTransport` 统一复用 `COLUMNAR_COLUMNS_KEY` / `COLUMNAR_ROWS_KEY`，不支持的写模式改抛
  `CapabilityError`（`SpecError` 子类，与 `CsvTransport` 一致）。
- `AuthManager` 默认时钟改为 `time.monotonic`，避免 NTP 校时回拨引起令牌误判过期或永不过期。
- `UrllibTokenClient` 在 429 时解析并携带 `Retry-After`；`OAuth2ClientCredentials` 拒绝 `bool`、
  `NaN`、`inf` 与非正数 `expires_in`。
- `HttpTransport` 在非 2xx 错误消息中附带截断后的服务端响应正文片段（最多 256 字节），大幅改善
  400/422/500 排障体验。
- `HmacSignature` 查询串规范化改用 `urlencode(sorted(parse_qsl(..., keep_blank_values=True)))`，
  消除 `%26` 与空值碰撞歧义。
- `export.frames()` 校验所有批次的 schema 签名一致（不一致抛 `ExportError`），并在全部为空批时保留
  声明列且规避 pandas 2.2+ `FutureWarning`。

## [0.7.2] - 2026-12-16

0.7.1 全量复审后的第一批修复与安全加固（详情见 `docs/notes/review-0.7.1.md`）。

### Fixed

- 多批 `WriteMode.REPLACE` 写入不再静默覆盖前批数据：`Source.write()` 在 `batches > 1`
  时于发请求前直接抛 `SpecError`，提示调大 `max_batch_rows` 以单批原子替换。
- 多批写入携带 `idempotency_key` 时按 `<key>:<index>` 为每批派生独立幂等键，避免第 2..N 批
  被服务端视为首批重放而丢弃；同时补齐 `step=index` 与 `provenance.params`。
- `Source.write()` 补齐与读路径对称的 401 单次令牌续期（续期时保留 `Idempotency-Key` 头），
  并将编码器抛出的非本库异常收敛为 `WriteError`。
- `HttpTransport` 改为先序列化载荷再调用 `signer`，修复 `HmacSignature` + `Source.write()`
  在 `RequestView.body` 上报 `TypeError` 且 `Content-Type` 缺席签名视图的问题。
- `HttpTransport` 合并查询串改为 `urlsplit`/`parse_qsl`/`urlunsplit`，修复 `next_url` 自带
  `?page=2` 又叠加 `ApiKey(query_param=...)` 时拼出双 `?` 的缺陷。
- `CsvReader` 整数解析改为直接 `int(text)`（不再静默截断 `"1.9"` 或丢失 64 位整数精度），
  补齐 0 行表头校验、多余列拒绝、时区校验与 `FieldType.JSON` 解析。
- `CsvTransport` 补齐 `FieldType.JSON`（`dict`/`list`）标准 JSON 渲染、`_replace` 失败时清理
  `.tmp` 文件，以及既有文件缺少末尾换行时追加前自动补换行。
- `XmlReader` 兼容 Atom 自闭合 `<link rel="alternate" href="..."/>`。
- `JsonReader` 在构造期严格校验 `records_path`（拒绝 `"$foo"`、`"$.a..b"` 等畸形路径，抛 `SpecError`）。
- CLI (`__main__.py`) 与 `SourceRegistry.describe()` / `registry_tool_specs()` 统一用 `with source:`
  释放源；CLI 收口无效 `--params` JSON 与工厂返回非 `SourceRegistry` 的 `TypeError`。
- 修正 `docs/notes/for-agents.md` 中 7 处与代码不符的 API 描述及骨架代码，并同步更新 `docs/` 全部文档。

### Changed

- `CsvReader` 默认仅将空串 `""` 视为 `None`；`"NA"`、`"null"`、`"none"` 等按普通文本原样保留给
  下游清洗，并新增可选 `null_tokens` 参数按需配置。
- `HttpTransport` 与 `UrllibTokenClient` 新增可选 `proxies` 参数（传 `{}` 可显式绕过系统代理）。

### Security

- `UrllibTokenClient._check_token_url` 先校验协议族仅允许 `http/https` 再判回环，阻断
  `file://localhost/...` 绕过；同时为令牌请求加入同源/禁降级重定向处理器。
- `HttpTransport._render_locator` 对路径模板参数做百分号编码，防止 `/`、`?`、`#`、`..` 注入；
  `_check_next_url` 补齐端口同源校验与 `https→http` 降级拒绝。

## [0.7.1] - 2026-12-03

一个补丁版本，只有一处行为收紧，其余是文档。

### Fixed

- `HttpTransport` 静默忽略 `Cursor(offset=...)`：offset 分页的 API（EIA、FRED 这类）会因此
  反复请求第一页，而调用方只看到「数据重复」，`max_steps` 报错时还会误判成「查询太大」。
  现在与 `token` 游标一致直接报 `SpecError`，消息给出两条可行路径：每页一个
  `Step(params={"offset": ...})`，或包一层传输翻译。
  **这是行为收紧**：以前静默给出重复数据，现在会失败。
- 发布预检改为从 wheel 的 `METADATA` 读发行名再查 PyPI，并把名字打进日志：publisher 挂在
  `data-infrastructure` 而发行包叫 `datainfra` 的那类失败，现在一眼可判。

### Added

- `docs/notes/for-agents.md`：面向 AI Agent 的使用指南——全量 API 签名、接源决策表、
  六段可复制骨架、14 条陷阱、平台分层与领域建议（期货/体育）、提交前验证清单。
- `AGENTS.md` 增一条分岔：「用这个库搭新项目」读上表那份，本文与技能不覆盖该场景。

### Known

- offset 分页仍非一等能力（`tech-debt` #42）：接第三家时按声明式分页改造。

## [0.7.0] - 2026-12-03（首个公开版本）

### Added

- 命令行入口 `datainfra`（`[project.scripts]`）：`datainfra catalog` 与
  `python -m datainfra catalog` 等价。
- `RecordBatch.to_records()` / `to_dataframe()` / `to_json()` / `to_jsonl()`：
  转换方法长在批次上，调用方不再需要额外 `import` 一个函数。实现走契约层的
  转换器登记表（`register_exporter` / `convert_batch`），出口层在导入时登记，
  依赖方向仍是单向，pandas 仍是 extras。
- `export.to_json()`：把批次渲染成一个 JSON 数组，`indent` 可选；JSON Lines 仍由
  `to_jsonl()` 提供。
- `CsvTransport(formula_guard=True)`：把 `= + - @` 开头的**字符串**单元格加上前缀，
  防止表格软件当公式执行。默认关闭，避免改变机器往返的字节。
- `transport/csv.py`：`CsvTransport`。读路径返回原文供 `CsvReader`；写路径接受列式载荷，
  按 `append` 追加（表头只写一次）或 `replace` 原子替换（临时文件 + `os.replace`）。
- `CsvFileSource` 的 `file.bars` 声明 `WriteSpec(APPEND)`，本地 CSV 因此可读可写。
- `PageLimitError`：页数超过 `max_steps` 时抛出，取代此前含糊的 `SpecError`；
  消息指出「收窄查询或调大 max_steps」。
- `RestJsonSource.max_steps` 与 `RestJsonSource.field_map`：页数上限与供应商字段名映射
  都可以在装配时给，不必为了映射写子类。
- `GITHUB_ISSUES` 增 `per_page` 参数。
- `docs/notes/adding-a-source.md` 与 `examples/07_vendor_source/`：新源放哪、拆几个文件、
  如何离线验证的完整范例（含「正文游标」这类协议怪癖的处理方式）。
- `COLUMNAR_COLUMNS_KEY` / `COLUMNAR_ROWS_KEY` 进契约：编码器与传输共用同一对键名，
  传输层因此不需要 import 编码器。

### Changed

- 覆盖率门禁：`[tool.coverage.report] fail_under = 85`（分支覆盖），门禁命令
  `pytest -q --cov` 因覆盖率不足而失败；当前 88%。不带 `--cov` 时只跑测试。
- `pre-commit install` 已执行，提交前跑 ruff / ruff-format / `check_imports` / `check_composition` 四个钩子。
- 发布走 `.github/workflows/publish.yml`（Trusted Publishing / OIDC），标签、版本号与 CHANGELOG
  三者不一致会直接拦下；支持 TestPyPI 演练。
- PyPI 分类器从 `Pre-Alpha` 改为 `Beta`，并补上 3.12 / 3.13 / 3.14 与 Topic。
- `Provenance.retry_owner` 的口径统一为「谁负责重试」而非「谁执行了重试」：
  写路径改为采信调度层的统计，读路径语义不变。`kernel` + `retries=0` 表示「有能力但没用到」，
  `none` 表示「这个零不含信息」。
- `examples/03_rest_api.py`：令牌可从 `DATAINFRA_GITHUB_TOKEN_FILE` 指向的文件读取；
  默认仓换成翻页可观测的小仓，并捕获 `PageLimitError`。

### Fixed

- 写路径的 `retry_owner` 与读路径不一致（前者按 `retries` 反推，后者按策略存在性）。
- `RestJsonSource` 在超过 100 页时抛出语义错误的 `SpecError`，且无处可调。
- `ExportError` 未进入门面 `__all__`：公开方法会抛它，调用方却无法 `from datainfra import ExportError`。
- `HttpTransport` 静默忽略 `Cursor(token=...)`，导致翻页反复请求第一页并最终撞上
  `max_steps`；现在直接报 `SpecError`，提示包一层传输并清掉游标。
- `Secret` 的构造错误消息缺字（"must be a non-empty"）。
- `XmlReader` 拒绝声明 `DOCTYPE` 的文档：`xml.etree` 不展开外部实体，但内部实体扩展
  （billion laughs）仍成立，而 RSS / Atom 从不需要 DOCTYPE。
- `SqlTransport` 对过滤**参数名**做标识符白名单校验（此前只校验表名）：列名位置无法参数化，
  不校验等于留了第二个拼接点；同时把标识符正则的 `$` 收紧为 `\Z`，避免尾随换行通过。
- `UrllibTokenClient` 拒绝向非 https、非回环的令牌端点发请求：那一次请求交出的是长期密钥。

## [0.6.0] - 未单独发布（P4 开发里程碑）

### Added

- `export/frame.py`：`to_records` / `to_frame` / `frames`；pandas 延迟导入，缺失时抛 `ExportError`
  并指明该装哪个 extra。
- `export/jsonl.py`：`to_jsonl` / `write_jsonl`，支持追加写。
- `export/mcp.py`：`tool_spec` / `tool_specs` / `registry_tool_specs`，输出纯 dict 的 MCP 工具描述，
  含 JSON Schema 输入与 `readOnlyHint` / `destructiveHint` 标注。
- `catalogs/registry.py`：`SourceRegistry`，名字 → 工厂，提供 `describe()` 与按名取源。
- `__main__.py`：`python -m datainfra catalog|tools|fetch`，注册表从用户模块加载。
- `transport/file.py`：本地文本文件传输，路径被限制在根目录内。
- `reader/csv.py`：CSV 解码，按声明类型转换，处理 UTF-8 BOM。
- `sources/csv_file.py`：`file.bars` 数据集，离线可跑的最小完整源。
- `Step.params`：每一步可以覆盖查询参数，时间窗切分因此可以表达（ADR-0013 补记）。
- `ExportError` 与 `ErrorStage.EXPORT` 的落地。

### Changed

- `TransportRequest` 增 `method` 与 `mode`，供写路径使用；读路径不受影响。

## [0.5.0] - 未单独发布（P2b 开发里程碑）

### Added

- 写回管道：`Source.write()`，按 `WriteSpec.max_batch_rows` 切批、编码、发送、汇总回执。
- 契约：`WriteMode`（append / upsert / replace / insert_only）、`WriteSpec`、`WriteReceipt`、
  `Encoder` 端口、`CapabilityError` / `WriteError` / `PartialWriteError`。
- `encoder/`：`JsonRows`（列键映射）与 `TableRows`（列名 + 位置化行，支持字段映射）。
- `transport/sdk.py`：`SdkTransport` 与 `sdk_payload`，把厂商 SDK 的错误、长任务与载荷形状收敛在适配器里。
- `kernel` 的 `_execute` 变体 `_dispatch(allow_retry=)`：`APPEND` 写入默认不重试，给了 `idempotency_key` 才恢复。
- `TransportRequest` 增 `body`；HTTP 传输按 JSON 序列化并允许覆盖方法，SQL 传输支持追加插入并回滚失败批次。

### Changed

- `WriteReceipt.payload` 原样保留服务端回执，不做解析：HTTP 下是文本，需要调用方自己 `json.loads`。

## [0.4.0] - 未单独发布（P3 开发里程碑）

### Added

- `policy/engine`：`Backoff`（指数 + 抖动 + 上限）、`RetryPolicy`（按错误的 `retryable`
  判定、服从 `Retry-After`、记录尝试数）、`TokenBucket`（阻塞式令牌桶）、`AuthManager`
  （凭据缓存、提前刷新、401 后单次续期）、`resolve_credential`（显式 → 环境变量 → 结构化失败）、
  `UrllibTokenClient`。
- `policy/schemes`：`ApiKey`（头或查询串）、`Bearer`、`Basic`、`OAuth2ClientCredentials`、
  `HmacSignature`（对渲染后的请求签名，经传输注入）。
- `Secret`：掩码 `repr`/`str`，明文只能经 `reveal()` 取出。
- `TransportCapabilities`：`thread_safe` / `owns_retry` / `owns_timeout` 三件套，替换端口的
  `thread_safe` 单字段；`owns_retry=True` 时内核不再叠加重试。
- `Policies`：把重试、配额、凭据作为一组端口注入 `Source`。
- `RequestView`：签名方案看到的最终请求视图（方法、URL、头、body）。
- `TransportRequest.headers` 与 `extra_query`：策略层向请求注入凭据的两条通道。
- `Provenance.rate_limit_wait_ms` 与 `retry_owner`：等待时长与重试归属可观测。

### Changed

- `Transport` 端口：`thread_safe: bool` → `capabilities: TransportCapabilities`（破坏性）。
- 凭据寿命改为相对值：方案只报 `expires_in`，绝对截止时刻由 `AuthManager` 用它自己的时钟换算，
  消除「方案与引擎各有一个时钟」的隐性 bug。
- 内核 `_execute` 改为返回 `(响应, AttemptStats)`，出处由统计对象填充。

## [0.3.0] - 未单独发布（P2 开发里程碑）

### Added

- 传输：`HttpTransport`（`locator` 路径模板、Link 头分页、状态码到错误树的映射）、
  `SqlTransport`（任意 DB-API 连接、表名白名单、绑定参数过滤、offset 分页）。
- 解码：`JsonReader`（点路径下钻）、`XmlReader`（RSS / Atom，去命名空间）、
  `reader/mapping.py`（四种解码器共用的映射逻辑）。
- 样本源：`SqliteSource`（Chinook）、`RestJsonSource`（GitHub API 形状）、`RssSource`（BBC 形状）。
- `DatasetSpec.locator`：协议无关的资源定位；HTTP 读作路径模板，SQL 读作表名。
- `TransportResponse.headers`：Link 分页与限流提示需要读取响应头。
- `Plan.follow_cursor` / `Plan.max_steps`：游标驱动的动态分页（ADR-0013）。
- 影子实现 `tests/shadow/sigv4_profile.py`：验证准备请求暴露了签名所需的全部信息。

### Changed

- 解码器的 `schema` 参数改为可选：省略时使用数据集声明，使同一个源可以服务多个形状不同的数据集。
- 内核循环由「遍历静态步骤」改为「走完静态步骤后按游标续页」，静态计划行为不变。

## [0.2.0] - 未单独发布（P1 开发里程碑）

### Added

- 取数管道：`Source` 门面提供 `catalog()` / `fetch()` / `stream()` / `plan()` / `close()`；
  请求循环、游标推进与观测由内核持有，源只声明数据集与钩子。
- 契约类型：`Field`、`Schema`、`Record`、`DecodedPage`、`RecordBatch`（信封）、`Provenance`（出处）。
- 数据集声明：`Kind`（snapshot / series / table / document / point_series）、
  `ParamSpec`（类型收敛，不做隐式解析）、`DatasetSpec`（参数校验）、`SourceSpec`（源身份与超时）。
- 端口：`Transport` / `Reader` 协议，以及 `TransportRequest` / `TransportResponse`；
  端口定义在 `contract/ports.py`，因此内核不必 import 传输或解码实现。
- 内核：`Catalog`（未命中时给出候选名）、`Plan` / `Step`（步骤序号必须连续）。
- 传输：`MemoryTransport`（脚本化响应、故障注入、请求与关闭计数）、`CallableTransport`（函数即传输）。
- 解码：`RecordsReader`（行式映射）、`ColumnsReader`（列式映射），均支持列名与键名不一致。
- 测试：97 例，其中六条契约不变量全部落地，四个见证组合真实运行。

### Changed

- `pyproject.toml` 的 `per-file-ignores` 增加 `S106`：测试里的 `token` 是游标值，不是口令。

### Notes

- 仍未提供任何网络传输：HTTP / SQL / 文件传输与三个样本源在 P2。
- 尚无重试、限流与鉴权：策略在 P3；`RateLimitError` 与鉴权相关类型已在契约层预留。

## [0.1.0] - 未单独发布（P0 开发里程碑）

### Added

- 库型工程骨架：`src/` layout、`py.typed`、动态版本（单一真源 `_version.py`）、
  3.12 / 3.13 / 3.14 三版本 CI 矩阵、构建与装机冒烟。
- 契约层错误树：单一根 `DataInfraError`，按流水线阶段分类，携带
  `source` / `dataset` / `retryable` / `attempt`，并提供结构化的 `to_dict()`。
- 门禁脚本 `scripts/check_imports.py`：core 零第三方依赖、单向分层依赖、
  以及 diff 的机制 / 插槽 / 轴三档归类（ADR-0009）。
- 门禁脚本 `scripts/check_composition.py`：机制见证组合校验（ADR-0007）。
- 契约测试骨架：公共面契约与机制见证登记表。

### Changed

- `requires-python` 定为 `>=3.12` 作为语法预算；开发与主测环境使用 3.14。
