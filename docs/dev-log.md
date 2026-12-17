# 开发记录

> 状态：生效｜最后核对：2026-12-17｜对应提交：v0.9.0

> 一条记录 = 一次合并的变更。倒序排列，最新在最上。六项必填：变更、为什么、影响面、验证、文档、遗留。

## 2026-12-17 · release: 0.9.0（二维分页、GraphQL 装饰器、嵌套映射与可选 httpx extra）

- **变更**：
  - `kernel/source.py`：`Source._iter_batches()` 支持多静态切片 `Plan` 与 `follow_cursor=True` 组合——每个静态切片追完自身游标（全程保留当前切片的 `Step.params`）后再切入下一静态切片，总请求数统一受 `max_steps` 保护（变动在 `slot` 阈值内）。
  - `transport/memory.py`：改为按 `bool(request.mode)` 识别写请求，允许 GraphQL 等带 POST 载荷的读传输直接离线测试，并新增只读 `MemoryTransport.requests` 属性。
  - `transport/graphql.py`：新增标准库零依赖的 `GraphqlTransport` 装饰器，按 `locator`/`dataset` 路由查询模板，组装 `{"query", "variables", "operationName"}`，支持 `variables_builder` 与 `cursor_extractor`，并在 HTTP 200 响应含非空 `"errors"` 数组时抛非可重试 `TransportError`。
  - `reader/mapping.py`、`reader/json.py`、`reader/records.py`、`sources/rest_json.py`：`field_map` 支持嵌套点路径（精确平铺键名优先、中间 `None` 解为 `None`、非映射中间节点报 `DecodeError`），新增可选参数 `missing_nullable_as_none: bool = False`。
  - `transport/httpx.py` & `pyproject.toml`：新增可选 `datainfra[httpx]` extra（`httpx>=0.27`）与 `HttpxTransport`（函数内延迟导入，满足核心零第三方依赖），提供连接池、跨页 Cookie 保持、可选 HTTP/2 与外部 `httpx.Client` 注入，完整复用 `HttpTransport` 的准备、分页、签名与同源/禁降级安全边界。
  - 见证与测试：`mechanisms.json` 与 `tests/contract/support.py` 新增 `transport:graphql` 与 `transport:httpx` 及其 4 个见证（19 机制 28 见证）；新增 `tests/unit/test_v090_features.py` 覆盖二维分页、GraphQL、嵌套映射与 httpx 全部边界。
- **为什么**：在承接 Henry Hub 天然气期货投研平台与 HKJC 赛马/足彩平台迁移前的架构评估中，确认这两类真实数据源需要「时间窗 × 窗内游标二维分页」「GraphQL POST 协议与 HTTP 200 错误拦截」「嵌套对象抽取与可选字段容忍」以及「高频/长连接与 Cookie 保持」。一次补齐四项通用机制，避免下游平台自写样板绕开管道。
- **影响面**：全部为向后兼容增量能力；核心运行时依赖 `dependencies = []` 保持为空，`httpx` 仅在显式安装 `datainfra[httpx]` 且首次调用 `HttpxTransport.send()` 时延迟导入。
- **验证**：六道门全绿——`check_imports` 62 模块 0 违规（`change tier: slot`）；`check_composition` 19 机制 28 见证 0 违规；`check_style` 0 ERROR / 0 WARN；`ruff format --check` & `ruff check` 全过；`mypy --strict` 75 文件 0 错；`pytest -q --cov` **340 passed / 90.69%**；`python -m build` + `twine check` + wheel `py.typed` 检查通过。
- **文档**：更新 `CHANGELOG.md`（`0.9.0`）、`README.md`、`docs/README.md`、`docs/architecture.md`、`docs/tech-debt.md`、`docs/notes/for-agents.md`、`docs/notes/security.md` 与本文件。
- **遗留**：`SqlTransport` 方言化 `upsert`（`#29`）、Parquet/Excel extras（`#30`）、写路径单元格值类型校验（`#33`）继续按需排期。

## 2026-12-16 · release: 0.8.0（复审第二批 + HTTP 声明式分页）

- **变更**：
  - `transport/http.py` & `sources/rest_json.py`：新增 `OffsetPaging` / `TokenPaging` 声明式 HTTP 分页（关闭 `tech-debt #42/#38`），非 2xx 错误消息附带截断响应正文（最多 256B），构造期校验 `timeout > 0`；`RestJsonSource` / `RssSource` 缺省超时改为读取 `SourceSpec.default_timeout`。
  - `contract/records.py` & `kernel/source.py`：在 `DecodedPage.__post_init__` 与 `Source._records_from` 双侧强制执行 `Field.nullable=False`（读抛 `DecodeError`，写抛 `ParamError`）。
  - `export/mcp.py` & `__main__.py`：新增 `coerce_json_params()` 桥接 JSON 边界的 ISO `DATE` / 时区感知 `DATETIME` 字符串，CLI `fetch --params` 现可直接调用含日期参数的数据集。
  - `transport/sql.py`：支持 `placeholder`（`"?"`/`"%s"`）与 `order_by` 白名单、尊重 `limit`/`offset` 参数，统一使用 `COLUMNAR_*` 常量并在不支持写模式时抛 `CapabilityError`。
  - `policy/`、`transport/sdk.py`、`export/frame.py`：`AuthManager` 默认时钟改为 `time.monotonic`；`OAuth2ClientCredentials` 增 `auth_method="basic"` 并拒绝无效 `expires_in`；`UrllibTokenClient` 支持 `headers`、429 解析 `Retry-After`、校验 `timeout > 0`；`HmacSignature` 查询串改用 `urlencode` 规范化；`SdkTransport` 透传 `TransportResponse` 游标；`export.frames()` 校验跨批 schema 一致并规避空表拼接告警。
- **为什么**：收官 0.7.1 全量复审第二批演进清单，并提前关闭影响日常接源效率最高的 `#42/#38`（绝大多数金融/体育/SaaS REST API 采用 offset 或正文 token 分页，现可零胶水代码纯声明接入）。
- **影响面**：唯一的行为收紧是 `Field.nullable=False` 正式生效（此前声明不校验）；其余均为向后兼容的新增可选参数、新函数或故障诊断增强。所有声明式分页放在 `transport/http.py`（L2），零侵入内核与契约。
- **验证**：六道门全绿——`check_imports` 60 模块 0 违规；`check_composition` 17 机制 24 见证 0 违规；`check_style` 0 ERROR / 0 WARN；`ruff format --check` & `ruff check` 全过；`mypy --strict` 73 文件 0 错；`pytest -q --cov` **322 passed / 89.76%**；`python -m build` + `twine check` 通过。
- **文档**：更新 `CHANGELOG.md`（`0.8.0`）、`docs/README.md`、`docs/architecture.md`、`docs/tech-debt.md`（关闭 `#38/#42/#43/#44`）、`docs/notes/review-0.7.1.md`、`docs/notes/for-agents.md` 与本文件。
- **遗留**：`SqlTransport` 方言化 `upsert`（`#29`）、Parquet/Excel 驱动 extras（`#30`）、写路径单元格值类型校验（`#33`）按需在后续次版本推进。

## 2026-12-14 · fix(0.7.2): 0.7.1 全量复审第一批（P0/P1 加固、测试隔离与文档纠偏）

- **变更**：
  - `kernel/source.py`：拒绝多批 `WriteMode.REPLACE`（抛 `SpecError` 防静默覆盖）；多批写入按 `<key>:<index>` 派生 `Idempotency-Key`；抽 `_dispatch_with_refresh()` 让写路径同样支持 401 单次续期并保留 `Idempotency-Key`；写路径补齐 `provenance.params`、`step=index` 与 `_encode()` 异常收敛为 `WriteError`。
  - `transport/http.py`：将 `_serialize_body()` 提前到签名之前，修通 `HmacSignature` + `Source.write()`；新增 `_merge_query()` 消除 `next_url` + 查询串凭据的双 `?`；`_render_locator()` 对路径参数做百分号编码；`_check_next_url()` 补端口与 `https→http` 降级校验；新增可选 `proxies` 参数。
  - `policy/engine/token_client.py`：先校验协议仅允许 `http/https`（堵住 `file://localhost` 绕过），并加 `_SameOriginRedirectHandler` 与可选 `proxies`。
  - `reader/csv.py` & `transport/csv.py`：仅空串 `""` 视为 `None`（`"NA"`/`"null"` 原样留给下游清洗，并支持可选 `null_tokens`）；整数改 `int(text)` 保 64 位精度且拒小数；补 0 行表头与多余列校验、JSON 双向往返、`_replace` 失败清理 `.tmp`、`_append` 缺尾随换行补齐。
  - `reader/xml.py` & `reader/json.py`：`XmlReader` 兼容 Atom `<link href="..."/>`；`JsonReader` 在构造期严格校验 `records_path` 抛 `SpecError`。
  - `__main__.py`、`catalogs/registry.py`、`export/mcp.py`：统一 `with source:` 释放资源，CLI 收口 `TypeError` / `JSONDecodeError` / 非对象 `--params`。
  - 工程卫生：删死代码 `tests/contract/fakes.py`；`mechanisms.json` 补登 `transport:file` 与 `transport:sdk`（17 机制 24 见证）；清 `scripts/check_imports.py` 死常量 `EXECUTE_MARKER`；修 `examples/07_vendor_source/acme/transport.py` 透传 `capabilities`；全部回环 HTTP 测试传 `proxies={}` 并关闭所有 SQLite 测试连接。
- **为什么**：0.7.1 全仓体检暴露出 6 项 P0（数据静默覆盖、多批幂等键冲突、HMAC 写路径必崩、双问号 URL、令牌端点协议绕过、路径参数未编码）、若干 P1 精度/边界缺陷，以及 `for-agents.md` 中 7 处会导致 Agent 照抄报错的漂移。按两批方案（Batch 1 = `0.7.2` 修复，Batch 2 = `0.8.0` 升级）先行落地全部无破坏性修复。
- **影响面**：两处行为收紧均属安全/防损护栏——多批 `REPLACE` 现直接报 `SpecError`（此前静默丢数据）；`CsvReader` 对 `STRING` 列不再默认把 `"NA"`/`"null"` 转为 `None`（仅 `""` 为 `None`）。其余全为向后兼容修复与可选参数增强。
- **验证**：六道门全绿——`check_imports` 60 模块 0 违规；`check_composition` 17 机制 24 见证 0 违规；`check_style` 0 ERROR / 0 WARN；`ruff format --check` & `ruff check` 全过；`mypy --strict` 73 文件 0 错；`pytest -q --cov` **308 passed / 89.47%**（在开启 `HTTP_PROXY` 环境下零失败、SQLite `ResourceWarning` 归零）。
- **文档**：归档 `docs/notes/review-0.7.1.md`；修正 `docs/notes/for-agents.md` 7 处错误；同步更新 `docs/README.md`、`docs/architecture.md`、`docs/tech-debt.md`、`docs/notes/security.md`、`CHANGELOG.md`（`0.7.2 - 未发布`）与本文件（并删去重复的 `0.7.0` 条目）。
- **遗留**：Batch 2（`0.8.0`）待实施项已记入 `docs/notes/review-0.7.1.md` 与 `docs/tech-debt.md`（CLI/MCP ISO 日期桥接、`SqlTransport` 多方言占位符与 `ORDER BY`、`Field.nullable=False` 读写强制校验、策略与 SDK 细节增强；`#42/#38` 声明式 HTTP 分页待确认）。

## 2026-12-03 · release: 0.7.1

- **结果**：`datainfra 0.7.1` 上线（wheel 139,395 B / sdist 104,805 B，15:58 UTC）。`Publish`
  三个作业一次通过（`attempt=1`）——这是首次无需重跑，因为 publisher 已在 0.7.0 时建好，
  本次标签与版本、CHANGELOG 三处一致，guard 直接放行。
- **为什么发 patch 而不是攒到 0.8**：`HttpTransport` 对 `Cursor(offset=...)` 从「静默忽略」
  改为「报错」是行为收紧。静默给出重复数据比失败更糟，所以这类改动应当尽快到达用户，
  而不是跟着下一次功能一起发。版本语义上它不新增能力，属 patch。
- **隔离验证**（临时 venv，装完即删）：`pip install datainfra`（不带版本号）解析到 0.7.1；
  `pandas` 未加载；`Cursor(offset=100)` 被 `SpecError` 拒绝——证明发出去的就是修好的那版，
  而不是只在源码树里正确。
- **踩到的坑**：首次 `pip install` 拿到的是 0.7.0。原因不是上传失败（文件 15:58 已在），
  而是 PyPI 的简单索引有缓存 TTL，`latest` 指针滞后几分钟。**验证发布时若装到旧版本，
  先按版本 URL 查（`/pypi/<name>/<version>/json`）确认文件是否已在，再怀疑上传**。
- **文档**：`CHANGELOG` 的「未发布」小节落成 `0.7.1`（含 Known：offset 仍非一等能力 #42）；
  `docs/README` 最近变更加一行。
- **遗留**：#42 未解，接第三家 offset 分页供应商时改为声明式分页。

## 2026-12-03 · docs: 面向 Agent 的使用指南 + offset 游标守卫

- **变更**：新增 `docs/notes/for-agents.md`（全量签名、决策表、六段骨架、14 条陷阱、五层平台
  架构、期货/体育领域建议、验证清单）；`AGENTS.md` 增一条分岔指向它（不改其「只做路由」的章程）；
  根 `README.md` 与 `docs/README.md` 索引补行；`HttpTransport` 增 `Cursor(offset=...)` 守卫
  （此前静默忽略，导致反复取第一页）+ 1 例测试；`tech-debt` 增 #42（offset 尚未成为一等能力）。
- **为什么**：下一个项目（体育赛事 + 能源期货）主要由 Agent 实现，而 Agent 最容易犯的错是
  「凭记忆猜签名」和「用常识补数据」。指南把签名、枚举、错误处置写成表，并在 §6 明确禁止补值。
  写指南前先把 offset 分页跑通（3 页 × 2 行 → 3 次请求、`physical_requests=3`），否则那一节
  就是在教人踩坑——跑通的过程暴露出 HTTP 传输对 offset 的静默忽略。
- **影响面**：`HttpTransport` 对 offset 游标从「忽略」变「拒绝」，属行为收紧（与 token 一致）；
  例如接 EIA 这类 offset 分页 API 必须写 `plan()` 或包传输。文档从 2 份入口变 3 份
  （AGENTS 路由 / for-agents 用法 / docs 交接）。
- **验证**：`pytest -q --cov` 282 passed / 88.9%；`check_imports` 60 模块 0 违规；
  `check_composition` 15 机制 20 见证 0 违规；ruff / mypy strict 全过；offset 配方本地实跑通过。
- **遗留**：offset 仍非一等能力（#42）；指南里的 EIA 端点细节需在接入时按当时文档核对。

## 2026-12-03 · release: 0.7.0 已上线 PyPI

- **结果**：`datainfra 0.7.0` 在 PyPI 上生效（wheel 139 KB / sdist 105 KB，15:31 上传），
  `Publish` 工作流的 guard / build / publish 三个作业全绿。首发被拒的根因是 publisher 挂在
  `data-infrastructure`（仓库名）下而发行包叫 `datainfra`，改配 pending publisher 后重跑成功。
- **隔离安装验证**（临时 venv，验完即删，不触碰开发环境）：wheel 与 sdist 两条路径都 exit 0；
  `pip list` 只有 `datainfra`（零运行时依赖）；`import datainfra` 后 pandas 不在 `sys.modules`；
  `datainfra --help` 正常；`py.typed` 随包；用装好的包读一份 CSV 得 2 行且 `to_json` /
  `to_jsonl` 可用。
- **来源证明**：PyPI integrity API 返回 attestation bundle，publisher 记录为
  `GitHub AbigailWilliams1692/data_infrastructure publish.yml`——「这个文件由哪次工作流产出」
  可被第三方验证。
- **影响**：0.7.0 在 PyPI 上不可覆盖，任何改动都必须发新版本；发布不需要人工点网页，
  推 `v*` 标签即触发。
- **遗留**：`data-infrastructure` 空项目仍挂在账户下；重跑历史运行时用的是标签处的 workflow，
  因此「回显上传名」的预检从 0.8.0 起才生效。

## 2026-12-03 · fix(release): 首发失败的真因是项目名不一致，预检改为回显上传名

- **变更**：`publish.yml` 的预检从「硬编码查 `datainfra`」改为**从构建产物读 `[project].name`**
  再查，并把这一名字打进日志；`docs/notes/release.md` §1 增「两个独立陷阱」表
  （没配 pending publisher / 配了但名字不一致），字段表注明项目名要取 `pyproject` 而非仓库名。
- **为什么**：0.7.0 的失败被我在上一轮误判为「没配 pending publisher」。实际配置是有的，
  但 publisher 挂在 `data-infrastructure`（仓库名）名下，而发行包叫 `datainfra`——OIDC 令牌
  被限定在 publisher 所属项目，上传自然被拒。两个陷阱的报错长得很像，只有把「我们要传的名字」
  写进日志才能一眼区分。
- **影响面**：预检仍是非阻断（查不到项目只 warning）；新增一次读 wheel 元数据的开销（毫秒级）；
  改名发布时预检自动跟随，不用再改 YAML。
- **验证**：用本机 `dist/datainfra-0.7.0-py3-none-any.whl` 实跑该步骤，输出
  `uploading distribution: 'datainfra'` 与对应的 404 提示；两个工作流 YAML 解析通过。
- **文档**：`docs/notes/release.md` §1。
- **遗留**：`data-infrastructure` 这个空项目仍挂在账户下，是否删除由仓库所有者决定。

## 2026-12-03 · chore(release): 首次发布卡在 pending publisher，补预检与文档

- **变更**：`publish.yml` 的 PyPI 作业加一步非阻断预检——项目在 PyPI 上返回 404 时，往日志里
  打一条人话（该去 `pypi.org/manage/account/publishing/` 配 pending publisher）；
  `docs/notes/release.md` 区分「pending publisher（首发）」与「trusted publisher（已存在项目）」，
  并补「标签已推但发布失败」的恢复步骤（重跑失败作业，不重打标签）。
- **为什么**：0.7.0 打标签后 guard 与 build 都成功，上传那一步失败，而日志里只有一段难读的
  OIDC 错误。根因是包名尚未被占用时**没有项目设置页**可配 trusted publisher——必须先建
  pending publisher。这类"第一次才遇到"的坑，只有写进文档 + 让日志自己说话，才不会在 0.8.0 重演。
- **影响面**：预检只读一个公开 URL，不阻断发布（失败也继续）；重跑失败作业用的仍是标签处的
  workflow 文件，因此本次预检对 0.7.0 那次重跑不可见，只对后续标签生效。
- **验证**：两个工作流 YAML 解析通过；`git ls-remote --tags` 确认 `v0.7.0` 在位；
  PyPI 与 TestPyPI 均返回 404，确认未发生任何上传，版本号未被占用。
- **文档**：`docs/notes/release.md` §1 与新增 §4.5。
- **遗留**：PyPI 侧的 pending publisher 只能由仓库所有者配置，无法通过代码完成。

## 2026-12-03 · chore(ci): 升级 Node 24 action、拉取 submodule、CI 依赖改为枚举 extras

- **变更**：`ci.yaml` / `publish.yml` 的 action 升到 Node 24 版本（checkout v6、setup-python v6、
  upload-artifact v7、download-artifact v8）；质量作业 checkout 加 `submodules: recursive`，
  Gate 1 从「找不到就跳过」改为硬失败，并把 `examples` 纳入检查范围；安装步骤改为读取
  `pyproject.toml` 枚举所有 extra；新增 `.github/dependabot.yml`（actions + pip，按周、分组）。
- **为什么**：CI 通过但带两类告警。① Node 20 运行时已弃用，所有 action 被强制到 Node 24，
  版本不升就一直在日志里刷噪声，且未来会真断。② `check_style.py` 住在 submodule 里，
  checkout 没拉子模块 → 门禁**静默跳过**，等于六道门只跑了五道，而结果看起来是绿的。
  静默降级比失败更危险，所以顺手把它改成硬失败。
- **影响面**：CI 每次多 clone 一个公开子模块（几秒）；PR 若写坏风格会立刻红；新增 extra 不再需要
  改 CI；dependabot 每周提 PR（合并后才知道 action 大版本是否有破坏性变更）。
- **验证**：两个工作流 YAML 解析通过；extras 枚举脚本本地跑出 `dev,pandas`；
  八项门禁全绿（281 passed / 88.93%）。
- **文档**：`docs/README.md` 说明 CI 装什么、check_style 覆盖 examples。
- **遗留**：action 仍用大版本标签而非 SHA 锁定；供应链加固见 `docs/notes/security.md` §4。

## 2026-12-03 · fix: CI 缺 pandas 依赖，测试改为缺 extras 时跳过

- **变更**：`.github/workflows/ci.yaml` 的测试作业改为 `pip install -e ".[dev,pandas]"`；
  `test_export.py`（3 例）、`test_file_pipeline.py`（2 例）、`test_batch_methods.py`（1 例）
  在开头 `pytest.importorskip("pandas")`；`tests/contract/support.py` 持有并显式关闭
  sqlite 连接与临时目录，消掉 8 条 `ResourceWarning`。
- **为什么**：首次流水线红在 6 个用例，全部 `ExportError: pandas is required`。
  根因是 CI 只装 `.[dev]`，而我在本地调试时手动 `pip install pandas`——**本地环境里
  有一个仓库从未声明的依赖，于是本地永远绿、CI 永远红**。这类"我这里能跑"靠读代码
  是发现不了的，只能靠把依赖写进配置。
- **影响面**：CI 测试作业多装一个 extra（约 12MB）；只装 `.[dev]` 的开发者会看到
  6 skipped 而不是 6 failed；`docs/README.md` 的开发命令与 README / examples 对齐为
  `.[dev,pandas]`（此前三处不一致，正是这次事故的温床）。
- **验证**：用干净 venv 只装 `pytest pytest-cov`（无 pandas）复现 CI：275 passed / 6 skipped；
  装 `.[dev,pandas]` 后 281 passed / 88.93%；`pytest -W error::ResourceWarning` 零告警；
  八项门禁全绿。
- **文档**：`docs/README.md` 安装命令与注释；本条记录。CI 日志留在 `docs/cicd/`（已进 .gitignore）。
- **遗留**：三方依赖的供应链仍未锁定（无哈希、无 SBOM），见 `docs/notes/security.md` §4。

## 2026-12-02 · chore: 覆盖率门禁、pre-commit 与复审结论文档化

- **变更**：`pyproject.toml` 增 `[tool.coverage.run]`（分支覆盖）与 `[tool.coverage.report]`
  （`fail_under = 85`），`pytest` 的 `addopts` 默认带 `--cov`（后续改为显式 `--cov`：
  定向跑单个测试文件不该因全局覆盖率失败）；新增
  `tests/unit/test_http_guards.py`（14 例）；执行 `pre-commit install` 并跑通全部钩子；
  新增 `docs/notes/security.md`（安全基线 + 4 条已接受风险），`review-0.7.md` 的 §3 收薄为指针；
  `tech-debt.md` 关闭 #16 / #17，新增 #40（`kernel/source.py` 拆分）、#41（源装配重复）；测试 262 → 276。
- **为什么**：发布前把两道「靠自觉」的门变成「靠配置」的门。核对安全护栏时发现 `http.py`
  覆盖率只有 66%——护栏写了但没有任何测试，等于没接线；补测后升到 84%，控制与断言从此绑定。
- **影响面**：`pytest` 单跑一次的时间从 6s 涨到 11s（覆盖率插桩）；覆盖率低于 85% 的提交会被拦；
  pre-commit 钩子改变本地提交流程（首次会下载 ruff 钩子环境）。
- **验证**：`check_imports` 60 模块 0 违规 ｜ `check_composition` 15 机制 20 见证 0 违规 ｜
  `check_style` 0/0 ｜ ruff 通过 ｜ mypy strict 73 文件 ｜ `pytest -q` 276 passed / 87.98% ｜
  阈值下降时退出码 1（实测 `--cov-fail-under=95`）｜ `pre-commit run --all-files` 四钩子全过 ｜
  `build` + `twine check` 通过。
- **文档**：`docs/README.md` 已知限制里的两条失效说明换成事实；`docs/notes/security.md` 新建；
  `review-0.7.md` 待决项加台账编号、收尾表改为已完成；`CHANGELOG` 0.7.0 增补。
- **遗留**：CI 多版本矩阵要等下次 push 才真正跑；危险调用扫描仍靠 grep（未进 CI）。

## 2026-12-02 · feat: 批次转换方法、门面补漏与发布前复审

- **变更**：`RecordBatch` 增 `to_records` / `to_dataframe` / `to_json` / `to_jsonl`，
  实现走 `contract/records.py` 的转换器登记表（`register_exporter`、`convert_batch`），
  由 `export/__init__.py` 在导入时登记、由包门面导入出口层完成接线；新增
  `export.to_json`；`ExportError` 补进 `contract` 与顶层 `__all__`（46 → 47）；
  `CsvTransport` 增 `formula_guard`（默认关）；`HttpTransport` 遇到 token 游标直接拒绝；
  `Secret` 错误消息补字；四个示例改用批次方法；测试 258 → 262。
- **为什么**：三件事。① 用户明确要求少一次 import；但契约不能反向依赖 pandas 一侧，
  所以用登记表把「槽位」与「实现」分开，保持单向依赖。② 发布前复审发现 `ExportError`
  根本不在门面里——公开方法抛一个拿不到的类型。③ `Cursor.token` 声明了第三种游标，
  却没有任何内置传输消费它，静默忽略会让翻页重复取第一页。
- **影响面**：`import datainfra` 现在会导入 `datainfra.export`（仍不导入 pandas，已验证）；
  `contract.__all__` 增 `register_exporter`；`CsvTransport` 构造器增关键字参数（向后兼容）；
  `HttpTransport` 对 token 游标从「忽略」变为「拒绝」，属于行为收紧。
- **验证**：`check_imports` 60 模块 0 违规 ｜ `check_composition` 15 机制 20 见证 0 违规 ｜
  `check_style` 0/0 ｜ ruff 通过 ｜ mypy strict 73 文件 ｜ `pytest -q` 262 passed ｜
  `build` + `twine check` 通过 ｜ 七个示例全部实跑。
- **文档**：`architecture.md` 导出数与决策表（登记表这一条）；`README.md` 与 `docs/README.md`
  用法、已知限制、最近变更；`tech-debt.md` 增至 39 项（token 游标、登记表覆盖）；
  `CHANGELOG` 0.7.0 增补。
- **遗留**：`Cursor.token` 仍无内置消费者（#38）；登记表是全局可变状态（#39）；
  `kernel/source.py` 783 行承载读、写、调度三条路径，拆分方案见复审结论。

## 2026-12-02 · feat: CSV 双向管道、PageLimitError 与新源模板

- **变更**：新增 `transport/csv.py`（`CsvTransport`：读原文，写 `append` / `replace`，
  表头只写一次，替换走临时文件 + `os.replace`）；`CsvFileSource` 的 `file.bars` 声明
  `WriteSpec(APPEND)` 并接入 `TableRows`；新增 `PageLimitError(SpecError)` 取代内核里
  含糊的 `SpecError`；`RestJsonSource` 增 `max_steps` 与 `field_map`；`GITHUB_ISSUES`
  增 `per_page`；列式载荷键名移入契约；新增 `docs/notes/adding-a-source.md` 与
  `examples/07_vendor_source/`（三个文件的供应商包 + 离线 run.py）；测试 229 → 251，
  机制 13 → 15，见证 18 → 20；版本 0.6.0 → 0.7.0。
- **为什么**：三个来自使用现场的问题。① CSV 能读不能写，落地文件只能绕开内核走导出层，
  于是限流、重试、出处全部丢失；② 真实 API 一次取数超过 100 页时，报的是「spec 有错」，
  既误导又无处可调；③ 「新源该放库里还是项目里」没有成文答案，容易把供应商约定塞进库。
- **影响面**：`CsvFileSource` 由只读变可写（目录里 `writable` 从 false 变 true，CLI 测试同步改）；
  `TableRows` 的键名常量从 `encoder` 移到 `contract`（值不变，位置变）；`Provenance.retry_owner`
  口径统一后，写路径的取值可能与旧版本不同（`none` 表示没有重试层，而非「零重试」）。
- **验证**：`check_imports` 60 模块 0 违规 ｜ `check_composition` 15 机制 20 见证 0 违规 ｜
  `check_style` 0/0 ｜ ruff 通过 ｜ mypy strict 73 文件 ｜ `pytest -q` 251 passed ｜
  `build` + `twine check` 通过 ｜ 七个示例全部实跑（03 用真实 PAT 取到 259 行 / 3 次请求）。
- **文档**：`architecture.md` 模块清单（`transport/csv.py`、`sources/csv_file.py`）与导出数 46；
  `README.md` 能力表、已知限制、最近变更；`design-v1.md` 第 4 节目录树；`tech-debt.md` 增至
  37 项（新增并发写、表头启发式、CLI 无法覆盖源级配置）并改写「纯文本传输只读」这条取舍；
  `CHANGELOG` 0.7.0；新增 `docs/notes/adding-a-source.md`。
- **遗留**：CSV 写入不支持 `upsert`（#30）；并发追加无锁（#35）；表头用「文件非空」启发式（#36）；
  `max_steps` 无法从 CLI 覆盖（#37）；正文游标必须靠传输包装，尚未成为一等能力。

## 2026-12-02 · feat(P4): 出口、注册表、命令行与文件传输

- **变更**：新增 `export/frame.py`（`to_records`/`to_frame`/`frames`，pandas 延迟导入）、
  `export/jsonl.py`、`export/mcp.py`（纯 dict 的 MCP 工具描述）、`catalogs/registry.py`
  （`SourceRegistry`）、`__main__.py`（`catalog`/`tools`/`fetch`）、`transport/file.py`、
  `reader/csv.py`（按声明类型转换、处理 BOM）、`sources/csv_file.py`；`Step` 增 `params`
  使时间窗切分可表达；`examples/` 六个可跑示例；测试 191 → 229，`pandas` 进 extras；
  版本 0.5.0 → 0.6.0。
- **为什么**：P2b 之后库「能读能写」，但拿到的仍是 `RecordBatch`，落不到分析和工具链里；
  目录也只能靠代码遍历。P4 补的正是这两件：把结果送出库，把能力暴露给外部。
- **影响面**：`Step` 增字段（向后兼容）；新增 `encoder/` 与 `export/` 两层进入依赖矩阵；
  `check_imports` 的 `ALLOWED_TARGETS` 相应调整；`pyproject` 增 `pandas` extra，
  并把 `examples/` 纳入 ruff 与 mypy。
- **验证**：`check_imports` 59 模块 0 违规 ｜ `check_composition` 13 机制 18 见证 0 违规 ｜
  `check_style` 0/0 ｜ ruff 通过 ｜ mypy strict 67 文件 ｜ `pytest -q` 229 passed ｜
  `build` 成功 ｜ `twine check` PASSED ｜ wheel 装机后 `import datainfra.export` 成功（0.6.0）｜
  六个示例中四个离线可跑并实跑通过，两个需网络的已用真实数据验证。
- **文档**：`architecture.md` 分层图与模块清单；`README.md` 能力表与阶段图；
  `design-v1.md` 第 4/9 节；`tech-debt.md` 增至 34 项 + 13 项取舍；`CHANGELOG` 0.6.0；
  `ADR-0013` 补记 `Step.params`。
- **遗留**：SQL 只支持追加写（#29）；Parquet/Excel 未做（#30）；`scaffold.py` 与领域目录推迟（#31）；
  写值类型未校验（#33）；CLI 无 `write` 子命令（#34）。

## 2026-12-02 · feat(P2b): 写回管道、SDK 适配与编码器

- **变更**：新增 `contract/write.py`（`WriteMode` / `WriteSpec` / `WriteReceipt`）与
  `Encoder` 端口；`DatasetSpec` 增 `write`；错误树增 `WRITE` 阶段与 `CapabilityError` /
  `WriteError` / `PartialWriteError`；`Source.write()` 按批切分、编码、发送并汇总回执；
  `encoder/` 两个实现；`transport/sdk.py`；`HttpTransport` 支持 JSON 体与方法覆盖；
  `SqlTransport` 支持追加插入并在失败时回滚；`MemoryTransport` 记录写入；
  测试 163 → 191，见证 16 → 18，机制 11 → 13；版本 0.4.0 → 0.5.0。
- **为什么**：库只能读，本地库与公司数仓的写入都得绕开内核，写路径一旦绕开就没有限流、
  重试与观测；ADR-0011 已定形状，到这一步才真正落地。
- **影响面**：`TransportRequest` 增 `body` / `method` / `mode`（端口变宽，读路径不受影响）；
  `WriteReceipt.payload` 为 `Any`（原样保留服务端回执）；新增 `encoder` 层进入依赖矩阵。
- **验证**：同 P4 那一条（两阶段合并交付，最终 229 例全绿）。
- **文档**：`ADR-0011` 补记「传输端增宽」这一偏离；`design-v1.md` 第 9 节；`CHANGELOG` 0.5.0。
- **遗留**：SQL upsert / replace 未做（#29）；写值类型未校验（#33）。

## 2026-12-02 · feat(P3): 重试、限流、凭据与令牌刷新

- **变更**：新增 `policy/engine/`（`backoff` / `retry` / `rate_limit` / `credentials` / `auth` /
  `token_client`）与 `policy/schemes/`（`base` / `api_key` / `bearer` / `basic` /
  `oauth2_client_credentials` / `hmac_signature`）；契约新增 `Secret`、`TransportCapabilities`、
  `AttemptStats`、`RequestView`、`Policies` 与三个策略协议；`TransportRequest` 增 `headers` 与
  `extra_query`；`Provenance` 增 `rate_limit_wait_ms` 与 `retry_owner`；内核装配
  auth → retry → quota → send 并对 401 续期一次；四个传输改能力声明；三个源透传 `policies`；
  测试 115 → 163 例，见证 10 → 16，机制 8 → 11；版本 0.3.0 → 0.4.0。
- **为什么**：P2 结束时库里没有任何重试——一次 429 就让整批取数失败，OAuth 也只能由调用方手工换
  令牌。这不影响「能不能接一个源」，但决定「敢不敢拿它跑每天的作业」。
- **影响面**：**破坏性**——`Transport.thread_safe` 换成 `TransportCapabilities`（ADR-0012 的落地），
  自建传输必须实现 `capabilities`；`_execute` 返回值改为 `(响应, AttemptStats)`（属内部方法）；
  顶层导出 33 → 38。策略按 ADR-0008 分 engine（稳定）与 schemes（增长），新增一种鉴权只加一个文件。
- **验证**：`check_imports` 44 模块 0 违规 ｜ `check_composition` 11 机制 16 见证 0 违规 ｜
  `check_style` 0/0 ｜ ruff 通过 ｜ mypy strict 46 文件 ｜ `pytest -q` 163 passed ｜
  `build` 成功 ｜ `twine check` PASSED ｜ wheel 装机后 `import datainfra.policy` 成功（0.4.0）。
- **文档**：`architecture.md` 模块清单补 7 项并转 ✅；`README.md` 能力表与阶段图；`design-v1.md`
  第 9 节 P3 完成；`tech-debt.md` 增至 28 项 + 12 项取舍；`CHANGELOG.md` 新增 0.4.0。
- **遗留**：JWT 与 SigV4 未实现（欠账 #25）；令牌请求不走传输层（#24）；只有令牌桶一种配额算法
  （#26）；重试与 `WriteMode` 的联动要等 P2b（#28）。

## 2026-12-02 · docs: 修正 architecture 模块清单的 P2 滞后状态

- **变更**：`architecture.md` 第 4 节模块清单从 17 行补到 22 行——`transport/http` `transport/sql`
  `reader/json` `reader/xml` `reader/mapping` 五个已实现的模块此前缺失，`sources/` 仍标「⛔ P2」；
  第 2 节分层图的传输与解码节点补齐四个实现名；第 3 节时序图改用 `HttpTransport` + `JsonReader`；
  第 6 节补 ADR-0013 一行；表下注释补「三个源不进 `__all__`，顶层仍 33 项」。
- **为什么**：P2 的代码提交更新了分层图与能力表，但漏了逐模块清单。清单是「要改哪里」的索引，
  一张说 `sources/` 未实现的表会让人误以为要自己写源。
- **影响面**：纯文档。不改代码、不改契约、不影响任何门禁。
- **验证**：`grep "⛔ P2"` 全库无残留；`hasattr(datainfra, "SqliteSource")` 为 False、
  `from datainfra.sources import ...` 成功、`len(datainfra.__all__) == 33`——表格里的三处陈述与代码一致。
- **文档**：仅本文件与被修的 `architecture.md`。
- **遗留**：`policy/` `export/` `catalogs/` 仍为规划态，P3 / P4 落地时同样要补进这张表。

## 2026-12-02 · feat(P2): HTTP/SQL 传输、JSON/XML 解码、三个样本源

- **变更**：新增 `transport/http.py`（路径模板 + Link 分页 + 状态码映射）、`transport/sql.py`
  （DB-API + 表名白名单 + offset 分页）、`reader/json.py`（点路径下钻）、`reader/xml.py`（RSS/Atom，
  去命名空间）、`reader/mapping.py`（共用映射）；`sources/{sqlite,rest_json,rss}.py`；
  `tests/shadow/sigv4_profile.py` 影子签名器；契约测试增至 115 例、见证组合 10 个；版本 0.2.0 → 0.3.0。
- **为什么**：P1 只有假传输，抽象从未被真实形态压过。P2 用本地库、带分页的 REST、单请求 XML 三种形态
  依次验证：传输可换、解码可换、分页可换，而内核一行不改。
- **影响面**：`DatasetSpec` 增 `locator`（协议无关的资源定位）；`TransportResponse` 增 `headers`
  （Link 分页与限流提示要用）；`Plan` 增 `follow_cursor` / `max_steps`；传输端口 `thread_safe` 语义不变。
  公共导出仍 33 项——新增能力都在子包里，顶层契约没有膨胀。
- **验证**：`check_imports` 28 模块 0 违规 ｜ `check_composition` 8 机制 10 见证 0 违规 ｜
  `check_style` 0/0 ｜ ruff 通过 ｜ mypy strict 30 文件 ｜ `pytest -q` 115 passed ｜
  `build` 成功 ｜ `twine check` PASSED ｜ wheel 装机后 `import datainfra.sources` 成功（0.3.0）。
- **文档**：新增 ADR-0013（游标驱动的动态计划）；`architecture.md` 分层图与模块清单；
  `docs/README.md` 能力表与阶段图；`design-v1.md` 第 9 节 P2 完成；`tech-debt.md` 增至 22 项。
- **遗留**：文件传输、`catalogs/`、`export/` 仍在 P4；相对 Link 地址未解析；SQL 表名白名单不支持带引号
  的标识符；`kind` 的 snapshot / point_series 仍无真实源。

## 2026-12-02 · docs(架构): 写回作为第二条管道、SDK 能力声明

- **变更**：新增 ADR-0011（写回）、ADR-0012（SDK 与传输能力声明）；ADR-0009 三档补为四档
  （新增「加管道」）；`design-v1.md` 第 3 节把「解码」改为「编解码」并声明方向不是第七根轴、
  第 9 节插入 P2b 阶段、P3 增加「重试必须读 `WriteMode`」；`tech-debt.md` 增至 20 项；
  `architecture.md` 非目标补「不做跨批事务与双向同步」；`docs/README.md` 阶段图与能力表同步。
- **为什么**：使用者指出库名既已从 `data_retrieval` 改为 `datainfra`，只读就浪费了一半场景；
  同时公司自研 SDK 已含 retry / LRO，若当作普通传输会与内核责任重叠，导致双重退避与观测失真。
  两条决策都必须先定形状，否则 P3 的重试策略会按「只有读」的假设写死。
- **影响面**：确定写回的公共面（`write` / `WriteReceipt` / `WriteMode` / `WriteSpec` / `Encoder`、
  三条错误类型）与传输端口形状变更（`thread_safe` → `TransportCapabilities` 三件套）。
  新增三条契约不变量（7 只读源拒绝写、8 失败必带回执、9 非幂等模式禁止自动重试）。
  本次不含任何代码变更。
- **验证**：文档自检——ADR 均含被否决方案与负面后果、单节 ≤60 行、无占位式描述；
  与既有 ADR 的交叉引用逐条核对（0009↔0011、0011↔0012、0007↔0012）。未跑代码门禁（无代码变更）。
- **文档**：本批文件自身即交付物；`docs/README.md` 与 `architecture.md` 索引同步。
- **遗留**：写回与 SDK 适配的实现属 P2b，尚未开工；跨批事务、迭代器式 SDK 的并发限制、
  `owns_retry` 下的计数下界均已登记 tech-debt #18~#20。

## 2026-12-01 · feat(P1): 取数管道与六条不变量落地

- **变更**：新增 `contract/` 五个模块（`records` / `dataset` / `query` / `provenance` / `ports`）、
  `kernel/` 三个（`catalog` / `plan` / `source`）、`transport/` 两个（`memory` / `callable`）、
  `reader/` 两个（`records` / `columns`）；`__all__` 增至 33 项；版本 0.1.0 → 0.2.0；
  测试 36 → 97 例（契约 30、单测 67）。
- **为什么**：P0 只有骨架与错误树，"取数"这件事无法被验证。P1 的目标不是能连网，而是让
  六条不变量从文档变成可执行断言——之后再接任何源，违约会被测试直接拦下。
- **影响面**：确定公共 API 形状（`Source` 五个方法 + 15 个契约类型）；端口落位 `contract/ports.py`；
  内核持有循环与观测，源只声明数据集与可选 `plan()`；`sources/` 与 `catalogs/` 仍为空。
- **验证**：`check_imports` 19 模块 0 违规 ｜ `check_composition` 4 机制 4 见证 0 违规 ｜
  `check_style` ERROR 0 WARN 0 ｜ `ruff format --check` 与 `ruff check` 通过 ｜
  `mypy` strict 21 文件无问题 ｜ `pytest -q` 97 passed ｜ `build` 成功 ｜ `twine check` PASSED ｜
  从 wheel 安装后 `import datainfra` 成功（0.2.0，33 项导出）。
- **文档**：重写 `docs/architecture.md`（分层实现边界 + 请求时序两张图、15 个模块清单）；
  `docs/README.md`（能力表、P2 下一步）；`design-v1.md` 第 3/4/9 节（端口落位、目录进度、P1 完成）；
  `tests/contract/README.md`（不变量的用例映射）；`CHANGELOG.md` 拆出 0.1.0 / 0.2.0 两节。
- **遗留**：无网络传输（P2）、无重试与鉴权（P3）、无增量水位（P2）、
  不变量 5 的「重试不改变计划步数」要等策略层；`sources/` 与 `catalogs/` 为空，真实源在 P2。

## 2026-12-01 · feat(P0): 工程骨架、错误树与两道自制门禁

- **变更**：建 `.venv`（Python 3.14.4）；新增 `pyproject.toml`（src layout、动态版本、
  `requires-python >=3.12`）、`src/datainfra/{__init__,_version,py.typed}`、
  `src/datainfra/contract/errors.py`（10 类异常 + 9 个阶段 + `to_dict()`）、
  `scripts/check_imports.py`、`scripts/check_composition.py`、`tests/`（36 例）、
  CI 三版本矩阵、pre-commit、CHANGELOG。
- **为什么**：P0 的目标不是"能取数"，而是让后续所有代码有地方放、且放错了会被拦。
  错误树先行是因为它是其余各层的公共依赖；两道门禁先行是因为纪律写在文档里必然失效。
- **影响面**：确定全部后续代码的形状——core 零第三方、单向依赖、机制必须登记见证组合、
  内核改动按 50 行/1 文件/`_execute` 三档判定。公共面 12 个名字（11 个错误类型 + 版本）。
- **验证**：`check_imports` 0 violations / `check_composition` 0 / `ruff format --check` 通过 /
  `ruff check` 通过 / `mypy` strict 无问题（6 个文件）/ `pytest -q` 36 passed /
  `check_style.py src tests scripts` ERROR 0 ・WARN 0 / `build` + `twine check` PASSED /
  wheel 含 `datainfra/py.typed`，从 wheel 安装后 `import datainfra` 成功。
- **文档**：新增 `docs/architecture.md`（含两张 Mermaid 结构图）；更新 `docs/README.md`
  （能力表、六道门命令、阶段进度图）、`design-v1.md` 第 3/4/9 节、`tech-debt.md` #16~#17、`CHANGELOG.md`。
- **遗留**：`point_series`、多源回退、跨进程配额仍在 tech-debt；`pre-commit` hooks 未安装；
  覆盖率未设阈值；六条不变量的逐源用例等 P1 的 `Source` 落地。

## 2026-11-30 · docs(架构评审): 六轴分解、policy 分层、内核变更三分法

- **变更**：新增 ADR-0007~0010 与 `notes/source-coverage.md`；改写 `design-v1.md` 第 3（六根轴）、
  4（`policy/engine` + `policy/schemes`）、7（不变量 6 改三分法）、9（P1 加拼装测试、P2 换样本源）、
  10（开放问题全部关闭）；`tech-debt.md` 增至 15 条。
- **为什么**：使用者提出「如何保证抽象对未知源也成立」「policy 会不会随源膨胀」。原设计缺一条可判定的
  充分性判据，不变量 6 的二分法在第一个 `point_series` 就会失效；auth 取 token 存在 transport 循环依赖。
  五项决策经逐条追问后确认，均记录被否决方案。
- **影响面**：约束所有未来实现的形状——六轴正交、禁止跨轴捷径、`scheme` 入参含完整请求、
  token IO 经单方法 `TokenClient` 注入、内核改动按机制/插槽/轴三档判定（插槽限 50 行、不跨两文件）。
  不涉及代码与依赖。
- **验证**：文档自检（元信息块、Mermaid 节点名与包名一致、ADR 均含被否决方案与负面后果、无占位式描述）；
  `source-coverage.md` 的逐类账与 ADR-0007 的数字对齐（约 10 个机制实现）。未跑代码门禁（无代码）。
- **文档**：`docs/README.md` 索引同步；本轮全部新文件。
- **遗留**：`requires-python` 取 `>=3.12` 而主测 3.14，若钉死 3.14 需改一行元数据（tech-debt #12）；
  跨进程配额、影子实现不可用于生产、`check_imports.py` 自身复杂度，均已登记 tech-debt #13~#15。

## 2026-11-30 · docs: v1 设计与六篇 ADR 定稿（无代码）

- **变更**：新建 `docs/` 体系——`notes/design-v1.md`（分层、管道、六条不变量、P0–P5 计划、开放问题）、
  `notes/legacy-review.md`（前身库 15 条失效证据）、`adr/0001`~`0006`、`tech-debt.md`（11 项）、
  本文件。未创建任何 `.py` 文件，未创建 `src/`。
- **为什么**：前身库 `data_retrieval` 的失效集中在「按名词切抽象」而非「按职责分层」，
  开工前必须先把分层、信封、调度归属、目录地位四项定死，否则 P1 会把同样的结构再犯一次。
  六项决策各有被否决的方案，用户已逐项确认。
- **影响面**：不涉及代码与依赖。约束未来全部 `.py`：`core` 零第三方依赖、字符串只在门面、
  `Source._execute` 不可覆写、新增源不改内核。
- **验证**：文档按 `04-documentation.md` 自检——每份有元信息块、图表用 Mermaid 且节点名与包名一致、
  全文无占位式描述、单节 ≤60 行、ADR 均有被否决方案与负面后果。未跑代码门禁（无代码）。
- **文档**：本批文件自身即交付物；`docs/README.md` 为索引入口。
- **遗留**：开放问题 6 项待用户确认（包名、v1 源清单、与前身库关系、发布去向、凭据注入、Python 下限），
  均有默认值，未确认不阻塞 P0；`point_series` 与多源回退登记为欠账 #3 / #4。
  **同日已全部关闭，见上一条记录。**
