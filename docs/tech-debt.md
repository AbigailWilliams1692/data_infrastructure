# 技术欠账

> 状态：生效｜最后核对：2026-12-14｜对应提交：工作区未提交

**登记原则**：不为了显得干净而隐藏取舍。每条写清「现在的行为 → 会怎么坏 → 什么触发修」。
已解决的删掉，不改成「已完成」。刻意为之的取舍另列在文末，不算欠账。

## 1. 开着的账

| # | 位置 | 现状与风险 | 触发条件 | 修法 |
| --- | --- | --- | --- | --- |
| 1 | `contract/dataset.py`（`dynamic=True`） | 运行时反射的数据集无法校验输出 schema，契约测试降级为「列存在」；schema 漂移不会报错，下游按旧列名取值会拿到空 | 关系库宽表自动化接入后出现第一次列改名 | 为 `dynamic` 数据集保存 schema 快照（首次成功取数时落盘），后续 diff 不一致时告警 |
| 2 | `contract/records.py` | `RecordBatch` 为行式，单批次 > 10 万行时内存占用显著；无分块迭代 | 出现一次性回补多年分钟线的场景 | 增加 `chunk_size` 与分块迭代，属破坏性变更，须新建 ADR |
| 3 | `contract/dataset.py` | `kind="point_series"`（天气：坐标 + 时间）已在枚举中定义但未实现策略 | 接入第一个天气源 | 复用 `series` 的时间窗切分，增加坐标维度作为去重键的一部分 |
| 4 | `kernel/source.py` | 无多源回退（主源失败自动切备源）。当前下游需自己 try/except 两家 | 同一数据集有两家供应商且要求可用性 | 新增 `CompositeSource` 包装器，按声明的优先级尝试；须保证 `provenance` 记录实际命中源 |
| 5 | `transport/` | 无推送式传输（WebSocket / SSE 订阅）。分钟级轮询可用，秒级 tick 不可用 | 出现真·实时需求 | 单列 `transport/stream.py` + 背压与重连策略，独立 ADR；不得塞进现有轮询管道 |
| 6 | `sources/` | 无 CDC / binlog 增量，只有水位与全量两种 | 数据库源要求毫秒级增量同步 | 交给专门组件（Debezium 等），本库只消费其结果，不自己做 CDC |
| 7 | 关系库脚手架（规划中，未建文件，见 #31） | 计划只覆盖 PostgreSQL / SQLite 的 `information_schema` 反射，Snowflake 未验证 | 公司项目接 Snowflake | 补方言映射；Snowflake 的 `TIMESTAMP_TZ` 与 `NUMBER` 需映射到本库类型 |
| 8 | `contract/dataset.py` | `table` 类数据集的「部分过滤」语义未定义（`WHERE` 是参数还是自由 SQL） | 第一个需要按业务列过滤的表接入时 | 二选一：受控的 `filters` 参数（可导出 schema），或 `sql.query` 逃生口。**不得两者都开**，否则契约含糊 |
| 10 | `export/frame.py` | 未做性能基准；`to_pandas` 的构造开销未量化；MCP 边界桥（线程池）未实现 | 单次导出 > 100 万行，或接入 MCP server | 加 `pytest-benchmark` 基线后再决定是否走 `pyarrow` 中转 |
| 11 | `kernel/source.py` | 中间件顺序在代码里固定（auth → rate_limit → retry → timeout），第三方不可插 | 出现「需要在限流之前做请求改写」的源 | 开放有序中间件注册，但必须固定观测字段的采集点，否则 `provenance` 不可比 |
| 12 | `pyproject.toml` | `requires-python = ">=3.12"`，开发与主测在 3.14。若下游环境低于 3.12 无法安装 | 公司环境确认最低版本时 | 降级不只是改元数据：已用上的新语法要重写，须走 ADR |
| 13 | `policy/engine/rate_limit.py` | 限流只在**进程内**生效。多进程或多容器共用同一 API key 时，各进程各自计算配额，实际会超发 | 同一 key 被两个以上进程使用 | 引入共享配额后端（Redis），把限流器做成可注入实现；属注入口扩展，不改轴 |
| 14 | `tests/shadow/` | 影子签名器只验证 `schemes` 接口宽度，不做真实签名，**不可用于生产** | 真正接入 SigV4 类源（对象存储） | 用真实实现替换，影子实现保留为接口回归用例 |
| 15 | `scripts/check_imports.py` | 从静态 import 检查升级为变更形状检查（新增文件数 / 内核行数 / 是否碰 `_execute`），本身约 +60 行且需自测 | 第一次因脚本误判阻塞合并 | 拆成两段：import 方向检查与 diff 归类，各自独立测试、独立退出码 |
| ~~16~~ | `pyproject.toml` | ~~覆盖率阈值缺失~~ **已关闭**：`[tool.coverage.report] fail_under = 85`，分支覆盖率随 `pytest` 一起跑 | — | — |
| ~~17~~ | `.pre-commit-config.yaml` | ~~钩子未安装~~ **已关闭**：`pre-commit install` 已执行，`run --all-files` 四个钩子全部通过 | — | — |
| 18 | `kernel/source.py::write`（P2b） | 不做跨批事务：SQL 单批内可用事务，REST 写入按请求各自生效，部分失败只能靠回执交代 | 使用者要求「要么全成要么全不成」 | 引入 `transactional` 能力声明，由传输实现两阶段提交；跨服务原子性仍不做 |
| 19 | `transport/sdk.py`（P2b） | 迭代器式 SDK 一个实例只能持有一个打开中的迭代器，且非线程安全 | 需要并发消费同一 SDK 实例 | 每线程一个适配器实例，或改要求 SDK 提供显式分页接口 |
| 20 | `contract/ports.py::TransportCapabilities`（P2b） | `owns_retry=True` 时 `physical_requests` 只是下界，SDK 内部重试次数不可见 | 需要精确的配额核算 | 要求 SDK 暴露调用计数回调；否则接受下界并在 `provenance` 里标注 |
| 21 | `transport/http.py::_next_cursor` | 只接受绝对 URL 的 Link 头；相对地址（`</page2>`）会以 `unknown url type` 失败 | 遇到只给相对链接的 API | 以当前请求 URL 为基准 `urljoin`；需要内核把当前 URL 传回传输 |
| 22 | `transport/sql.py::_IDENTIFIER_PATTERN` | 表名白名单只接受 `表` 或 `schema.表`，带引号或大小写敏感标识符无法表达 | 接入需要引号保留大小写的库（如 PostgreSQL） | 增加按方言的标识符转义，而不是放宽正则 |
| 23 | `policy/engine/auth.py` | 401 只续期一次；服务端持续拒绝新令牌时立即抛出，不做二次退避 | 出现「令牌端点抖动导致整批失败」的报告 | 把续期失败按阶段分类：令牌不可得（真错误）与令牌端点暂时不可用（可退避），后者交给重试层 |
| 24 | `policy/engine/token_client.py` | 令牌请求不走传输层，只有显式注入同一个 `TokenBucket` 时才计入配额；也没有重试 | 公司网络下令牌端点偶发超时 | 让 `UrllibTokenClient` 接受 `RetryStrategy`，或提供基于 `Transport` 的实现 |
| 25 | `policy/schemes/` | 未实现 `jwt_keypair`（RS256 需非对称加密，标准库没有）与 AWS SigV4；`HmacSignature` 是通用形态，不是某家规范 | 接入要求 JWT 断言或 S3 的源 | JWT 走 extras（`cryptography`）；SigV4 单独成文件，用 `RequestView` 的完整视图实现 |
| 26 | `policy/engine/rate_limit.py` | 只有令牌桶；滑动窗口、并发信号量、按次计费（credits）均未实现 | 遇到按「每月 credits」或「最大并发 N」计费的供应商 | 各自新增实现，接口仍是 `acquire() -> float`，内核不需要改 |
| 27 | `kernel/source.py::_send` | 非本库异常一律收敛成可重试的 `TransportError`；自定义传输里的逻辑 bug 会被重试三次 | 第一次因传输实现 bug 导致重复请求 | 让传输显式声明错误分类；在此之前宁可多试也不要吞掉瞬时网络错误 |
| 29 | `transport/sql.py` | 写入只支持 `append` / `insert_only`；`upsert` 与 `replace` 需要方言化的 `ON CONFLICT`，本传输直接拒绝；另硬编码 `?` 占位符且缺 `ORDER BY` | 需要按主键更新已有行，或接入 PostgreSQL/MySQL（计划 `0.8.0` 先补方言占位符与 `order_by`） | 按方言新增传输（`sqlite` / `postgres`）处理 upsert；通用传输提供可配置 `placeholder`/`order_by` |
| 30 | `transport/csv.py` | 写入只有 `append` / `replace`；`upsert` / `insert_only` 在文件上没有语义，直接拒绝。Parquet / Excel 未做 | 需要按主键更新已有行，或要写 Excel | 方言化写入器（按格式新增传输）；Excel / Parquet 走 extras |
| 31 | `catalogs/` 领域目录与反射脚手架 | 关系库反射生成声明、按领域聚合（forex / news）都未做；`catalogs/` 目前只有注册表 | 公司库表数量超过十几张，手写声明开始重复 | 反射 `information_schema` 生成 `datasets.py`，人工过一遍提交 |
| 33 | `kernel/source.py::_records_from` | 写入前只校验列名与宽度，不校验值类型与 `Field.nullable=False`；`FLOAT` 列塞字符串要到驱动才报错 | `0.8.0`（非空校验已拍板；值类型校验按需补齐） | 读/写侧启用 `Field.nullable=False` 校验；值类型复用 `ParamSpec.coerce` 规则 |
| 34 | `__main__.py` | `--params` 只收 JSON 字符串，不支持 stdin；没有 `write` 子命令 | 需要从 shell 灌数据 | 增加 `--params-file -` 与 `write` 子命令，复用同一注册表 |
| 35 | `transport/csv.py` | 并发写不安全：`capabilities.thread_safe=False`，多线程或多进程同时追加没有锁，表头判断也可能撞车 | 两个任务同时往同一个落地文件写 | 提供「先写临时文件再合并」的批量入口，或让调用方按文件分片 |
| 36 | `transport/csv.py` | 追加时用「文件非空即认为已有表头」的启发式；若已有文件的列顺序与声明不同，会写出错位的表 | 复用别人手工维护的 CSV | 写前读一次表头做比对，不一致时报错而不是追加 |
| 37 | `__main__.py` | `max_steps`、`field_map` 这类源级配置无法从命令行覆盖 | 需要临时放宽页数上限 | 增加 `--option key=value`，按源工厂的签名注入 |
| 38 | `contract/query.py`、`server` 侧 | `Cursor.token` 没有内置传输消费：正文游标必须由调用方包一层传输翻译成查询参数。`HttpTransport` 现在直接拒绝，避免静默重复第一页 | 接入第 2 家「正文游标」供应商 | 让数据集声明游标参数名，由 `HttpTransport` 自己映射；届时 token 成为一等能力 |
| 39 | `contract/records.py` | 转换器登记表是全局可变状态：后登记的会覆盖先登记的，没有卸载与命名冲突检测 | 两个库都想登记 `dataframe` | 登记时检测重复并报错，或改成 (name, source) 二元键 |
| 40 | `kernel/source.py` | 783 行、22 个方法，同时承载读调度、写管道与观测聚合。风险不在行数而在改动半径：`_execute` 禁止覆写，写路径只能与读路径共用私有状态 | 下一次写路径变更（如 `#29` upsert 方言化），或再加第三条管道（同步 / CDC） | 抽 `kernel/write.py::WritePipeline`，`Source.write` 退化为 5 行委托；代价是跨文件传 6 个私有依赖，收益不足前不拆 |
| 41 | `sources/*.py` | 四个源的构造器各自重复装配规则（`owns_transport` / `policies` / `encoder` 组合，10–16 行），「谁拥有传输」没有单点表达 | 写第五个源时仍要抄一遍，或装配规则变复杂 | 加 `kernel/assembly.py::assemble()` 或 `Wiring` dataclass；按 ADR-0010，第五个源出现时再判断差异是否真的可抽象 |
| 42 | `transport/http.py` | 只消费 `next_url` 一种游标；`token` 与 `offset` 直接报错，须由调用方包传输或拆成静态步。offset 分页是金融数据 API 的主流（EIA、FRED），目前每个源都要自己写 `plan()` | 接第 3 家 offset 分页的供应商 | 让 `DatasetSpec` 声明 `paging={"offset_param": "offset", "size_param": "length"}`，`HttpTransport` 按声明消费 `Cursor.offset`；届时 offset 成为一等能力 |
| 43 | `__main__.py`、`export/mcp.py` | CLI `--params` 与 MCP JSON 边界只能给 ISO 字符串，而 `ParamSpec.coerce()` 拒绝字符串传入 `DATE`/`DATETIME`，含日期参数的数据集目前无法从 CLI/MCP 直接调用 | `0.8.0` 落地 | 在 JSON 边界提供显式 ISO 8601 反序列化桥接函数，保持 Python 侧 `ParamSpec.coerce` 严格语义不变 |
| 44 | `policy/`、`transport/sdk.py`、`transport/http.py` | `AuthManager` 用墙钟 `time.time`（易受 NTP 回拨影响）；OAuth2 缺 `client_secret_basic`；`SdkTransport` 无法透传 `TransportResponse.cursor`；HTTP 非 2xx 丢失服务端错误正文摘要 | `0.8.0` 落地 | 统一改用单调时钟、补 Basic 认证与 `Retry-After`、允许 SDK 透传响应对象、附带截断错误正文 |

## 2. 不属于欠账的取舍

以下看起来像问题，实为刻意设计。改动前先读对应 ADR。

| 取舍 | 理由 | 依据 |
| --- | --- | --- |
| `core` 不依赖 `requests` / `httpx` | 库的默认依赖应尽量为空；HTTP 客户端自己基于标准库实现，换来零依赖 | ADR-0001 |
| 不依赖 pydantic | 参数校验只有十来条规则，手写足够；pydantic 会把校验语义与版本包袱带给下游 | ADR-0001 |
| 不做 async 内核 | v1 的双继承树已被证伪；异步只在边界出现 | ADR-0003 |
| 不返回 DataFrame | 把 pandas 拉进 `core` 会污染所有非分析场景 | ADR-0002 |
| 不做调度 / 编排 | 那是调用方的职责，库只回答「怎么取一次」 | `design-v1.md` 第 1 节 |
| 不做存储 / 落库 | 取数层与数仓层分离，混在一起会让两边都不可测 | `design-v1.md` 第 1 节 |
| 强类型不做成继承点 | 每个数据集一个类会线性放大代码，正是前身库难以为继的原因 | ADR-0002 |
| 内置策略可组合，第三方中间件 v1 不开放 | 中间件顺序一旦成为每个源的隐式约定，观测字段就不再可比 | ADR-0005 |
| `point_series` 先定义不实现 | 枚举一次列全是为了避免后续新增 `kind` 成为破坏性变更 | ADR-0004 |
| 不把会话生命周期做成第七轴 | 有状态资源由 transport 自管 + 可注入即可覆盖，新增 Provider 会与 `open()/close()` 形成两套真相 | ADR-0007 |
| 不做推送 / CDC / 浏览器渲染 | 三者的轴同时退化（接收、位点、DOM），装不进拉取语义；硬做会污染全部六轴 | ADR-0007、`design-v1.md` 第 1 节 |
| 纯文本传输只读，写语义归格式传输 | 「一段文本」没有列、没有表头、没有模式，因此 `FileTransport` 只读；CSV 有这些，所以写能力长在 `CsvTransport` 上。放进通用文件写入器会让格式决策散落到调用方 | ADR-0011、`design-v1.md` 第 1 节 |
| 不做凭据轮换与多密钥池 | 轮换是运维策略而非取数策略；库只保证「同一时刻一个有效凭据」，多密钥由调用方在 `AuthManager` 外调度 | ADR-0008 |
