# 0.7.1 全量复审与两批演进方案

> 状态：已完成（Batch 1 / 0.7.2 与 Batch 2 / 0.8.0 均已实施）｜最后核对：2026-12-16｜范围：`src/` 全量、`scripts/` 两道门禁、`tests/`、`examples/`、CI/发布配置、`docs/` 全部文档

本文承接 [`review-0.7.md`](review-0.7.md)，记录对已发布版本 `0.7.1` 的一次全仓代码与文档审计、已拍板的设计决策、第一批修复（`0.7.2`）的实现逻辑，以及第二批（`0.8.0`）的演进清单。

---

## 1. 复审发现汇总（18 项，按优先级）

### 1.1 P0 · 数据安全与运行崩溃（全部纳入 `0.7.2`）

| # | 位置 | 问题与根因 | `0.7.2` 修法与逻辑 |
| --- | --- | --- | --- |
| 1 | `kernel/source.py`、`transport/csv.py` | 多批 `WriteMode.REPLACE` 会对每一批重复触发 `_replace()`，后批覆盖前批，磁盘只留最后一批却回报全量 `rows_written`（静默丢数据） | `Source.write()` 在 `mode is WriteMode.REPLACE and batches > 1` 时于发请求前直接抛 `SpecError`，提示调大 `max_batch_rows` 以单批原子替换 |
| 2 | `kernel/source.py` | 多批写入对全部批次发送同一个 `Idempotency-Key`，标准幂等 API 会将第 2..N 批视为首批重放而丢弃或报 409 | 单批原样透传 `idempotency_key`；多批按确定性格式派生 `f"{idempotency_key}:{index}"`，保证单批重试同键、跨批不撞键 |
| 3 | `transport/http.py`、`policy/schemes/hmac_signature.py` | `prepare()` 在序列化前把 `list[dict]` 传给 `RequestView.body` 并调用签名器，`HmacSignature` + `Source.write()` 必抛 `TypeError`，且 `Content-Type` 未进入签名视图 | 将 `_serialize_body()` 提前到 `_finish()` 中、签名器之前执行，确保 `RequestView.body` 永远是最终线上的 `bytes \| None` 且含 `Content-Type` |
| 4 | `transport/http.py` | `_finish()` 直接 `f"{url}?{urlencode(...)}"`，当 `next_url` 已有 `?page=2` 且叠加 `ApiKey(query_param=...)` 时拼出双问号畸形 URL | 新增 `_merge_query()`，基于 `urlsplit` + `parse_qsl` + `urlunsplit` 合并查询串并去重，同时对最终完整查询串执行明文凭据检查 |
| 5 | `policy/engine/token_client.py` | `_check_token_url()` 未校验 `scheme in {"http", "https"}`，`file://localhost/...` 可借回环白名单绕过；且裸调 `urlopen()` 无同源重定向保护 | 先校验协议族仅允许 `http/https` 再判回环；引入 `_SameOriginRedirectHandler` 拦截跨主机、跨端口与 `https→http` 降级重定向，支持可选 `proxies` |
| 6 | `transport/http.py` | `_render_locator()` 未对路径占位符做 URL 编码（含 `/`、`?`、`#` 的业务值可篡改路径）；`_check_next_url()` 漏检端口与 `https→http` 降级 | 占位符值统一 `quote(str(val), safe="")`；`_check_next_url()` 复用 `_same_host()` 检查主机+端口并拦截 `https→http` 降级 |

### 1.2 P1 · 边界断层、数据精度与文档准确度

| # | 位置 | 问题与根因 | 归属批次与修法 |
| --- | --- | --- | --- |
| 7 | `kernel/source.py` | 写路径缺 401 续期、漏填 `provenance.params`、硬编码 `step=0`、编码器裸异常未收敛为 `WriteError`、docstring 漂移 | **0.7.2 已修**：抽共享 `_dispatch_with_refresh()`（续期时保留 `Idempotency-Key`）；补 `params`、`step=index` 与 `_encode()` 异常收敛 |
| 8 | `__main__.py`、`export/mcp.py`、`contract/dataset.py` | CLI `--params` 与 MCP JSON 边界只能给 ISO 字符串，而 `ParamSpec.coerce()` 仅收 `date`/`datetime` 对象，导致含日期参数的数据集从 CLI/MCP 不可调 | **0.8.0 已修**：新增 `export.coerce_json_params()` 并在 CLI 自动调用，保持 Python 侧严格语义不变 |
| 9 | `transport/sql.py` | 硬编码 `?` 占位符（不兼容 PostgreSQL/MySQL）、无 `ORDER BY` 分页、`limit`/`offset` 被静默吞掉、模式拒绝报 `SpecError` 与 CSV 不一致 | **0.8.0 已修**：增加 `placeholder`（`?`/`%s`）与 `order_by` 白名单、尊重 `limit`/`offset`，统一 `COLUMNAR_*` 与 `CapabilityError` |
| 10 | `reader/csv.py`、`transport/csv.py` | `int(float(text))` 截断 `"1.9"` 且丢 64 位精度；`"NA"`/`"null"` 在 `STRING` 列被清空；0 行 CSV 不校验表头；`JSON` 列往返失败；`_replace` 失败漏删 `.tmp`；`_append` 缺尾随换行黏行 | **0.7.2 已修**：`STRING` 列仅 `""` 视为 `None`（其余留给下游清洗，并支持可选 `null_tokens`）；整数改 `int(text)`；补 0 行表头与多余列校验、JSON 双向编解码、`.tmp` 清理与尾随换行补齐 |
| 11 | `reader/xml.py`、`reader/json.py` | `XmlReader` 不读 Atom `<link href="..."/>`；`JsonReader` 允许 `"$foo"` / `"$.a..b"` 延迟到解码才失败 | **0.7.2 已修**：`XmlReader` 无文本时回退读 `href` 属性（优先 `rel="alternate"`）；`JsonReader` 构造期严格校验 `records_path` 抛 `SpecError` |
| 12 | `transport/http.py`、测试套件 | 本机配置 `HTTP_PROXY` 时 4 个回环 HTTP 用例失败；`test_transports.py`/`test_csv_write.py` 漏关 5 个 SQLite 连接报 `ResourceWarning` | **0.7.2 已修**：`HttpTransport` 增加 `proxies` 参数，回环测试显式传 `proxies={}`；全部 SQLite 测试连接改用 `contextlib.closing` |
| 13 | `docs/notes/for-agents.md` | 7 处与 0.7.1 代码不符（含 4 段照抄必崩的骨架代码：`WriteSpec(method="")`、缺 `contract` 参数、`Policies(auth=ApiKey(...))`、`SqliteSource` 写不存在的表、`def build()`、`tool_specs(registry)`） | **0.7.2 已修**：逐条核对 0.7.2 代码全部修正 |

### 1.3 P2 · 契约兑现度、策略增强与工程卫生

| # | 位置 | 问题与根因 | 归属批次 |
| --- | --- | --- | --- |
| 14 | `contract/records.py`、`contract/dataset.py` | `Field.nullable=False` 从未在读写侧强制校验；`SourceSpec.default_timeout` 从未被读取 | **0.8.0 已修**（读写双侧非空校验 + 缺省超时接线） |
| 15 | `__main__.py`、`catalogs/registry.py`、`export/mcp.py` | CLI 未捕获 `TypeError`/`JSONDecodeError`，且 CLI / `describe()` / `registry_tool_specs()` 未关闭临时构造的 `Source` | **0.7.2 已修**：统一 `with source:` 释放，补齐 CLI 错误收口 |
| 16 | `policy/`、`transport/sdk.py`、`transport/http.py`、`export/frame.py` | `AuthManager` 用墙钟 `time.time`；OAuth2 缺 `client_secret_basic`；`UrllibTokenClient` 429 漏 `Retry-After`；`SdkTransport` 无法透传游标；HTTP 非 2xx 丢失响应摘要；HMAC 查询串未重编码；`frames()` 未校验跨批 schema 一致 | **0.8.0 已修** |
| 17 | `tests/contract/`、`scripts/`、`examples/` | 死代码 `tests/contract/fakes.py`；`mechanisms.json` 漏登 `transport:file` 与 `transport:sdk`；`check_imports.py` 残留未使用常量 `EXECUTE_MARKER`；`acme/transport.py` 未透传内层 `capabilities` | **0.7.2 已修**：删 `fakes.py`、机制升至 17 项 / 24 见证、清理死常量、透传 `capabilities` |
| 18 | `docs/` | `dev-log.md` 0.7.0 条目重复；`README.md` P5 仍标未实现且示例数矛盾；`architecture.md` 模块/导出数滞后；`tech-debt.md` `#9`/`#28` 已完成未关闭、`#7`/`#11` 引用不存在路径 | **0.7.2 已修**：全部与代码现状对齐 |

---

## 2. 已确认的架构与行为决策（2026-12-14）

1. **两批推进（方案 A）**：`0.7.2` 聚焦零破坏性缺陷修复、安全加固、测试与文档纠偏；`0.8.0` 承载边界新能力与行为收紧。
2. **多批 `REPLACE` 拒绝策略**：传入行数超过 `max_batch_rows` 时，在 `Source.write()` 发请求前抛 `SpecError` 阻止静默覆盖；要整表原子替换须提高 `max_batch_rows`。
3. **CSV 空值边界**：默认仅空串 `""` 视为 `None`；`"NA"`、`"null"`、`"none"` 等按普通文本原样保留，交由下游数据清洗模块按业务口径处置；需要额外空值词时通过 `CsvReader(null_tokens=...)` 显式开启。
4. **`Field.nullable=False` 强制校验**：确认在 `0.8.0` 读写两条路径同步启用非空校验（读侧抛 `DecodeError`，写侧抛 `ParamError`）。
5. **`tech-debt #42 / #38`（HTTP 声明式 offset / token 分页）**：已拍板并入 `0.8.0` 落地为 `OffsetPaging` / `TokenPaging`（位于 `transport/http.py`，零侵入内核与契约层）。
