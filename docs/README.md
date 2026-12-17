# datainfra · 交接文档入口

> 状态：已上线 PyPI（0.9.0 发布就绪）｜最后核对：2026-12-17｜对应提交：v0.9.0

## 这个库是什么

把「从任意数据源取数」抽象成一条固定管道：新增数据源只新增文件，不改内核。
目标使用方是 Python 代码——个人项目（量价、新闻、天气、比分）与公司项目（金融日频）。

**它明确不是**：不是服务（没有 HTTP 接口）；不是数仓（不落库、不建表）；不是调度器；
不依赖任何第三方运行时库（驱动按 extras 引入）。

## 当前状态

**P0–P5 全部完成；`0.9.0` 落地二维分页（静态切片 × 窗内游标）、标准库 `GraphqlTransport`、嵌套点路径 `field_map` 与可空缺键容忍，以及可选 `datainfra[httpx]` 连接池传输（19 机制 28 见证，340 例通过，分支覆盖率 90.7%）；七个可运行示例在 `examples/`。**

```mermaid
flowchart LR
    P0["P0 骨架<br/>✅ 已完成"]:::done
    P1["P1 契约与内核<br/>✅ 已完成"]:::done
    P2["P2 三个样本源<br/>✅ 已完成"]:::done
    P2B["P2b 写回与 SDK<br/>✅ 已完成"]:::done
    P3["P3 策略与观测<br/>✅ 已完成"]:::done
    P4["P4 出口与领域<br/>✅ 已完成"]:::done
    P5["P5 发布 PyPI<br/>✅ 已完成"]:::done
    P0 --> P1 --> P2 --> P2B --> P3 --> P4 --> P5
    classDef done fill:#EAF3DE,stroke:#3B6D11,color:#173404
    classDef todo fill:#F1EFE8,stroke:#888780,color:#2C2C2A
```

| 能力 | 状态 | 入口 |
| --- | --- | --- |
| 取数门面：目录、单批、逐页 | ✅ 可用 | `Source.catalog` / `fetch` / `stream` |
| 结果信封与出处 | ✅ 可用 | `RecordBatch`、`Provenance` |
| 契约类型 | ✅ 可用 | `Field`、`Schema`、`Record`、`DecodedPage` |
| 数据集声明与参数校验 | ✅ 可用 | `DatasetSpec`、`ParamSpec`、`Kind`、`SourceSpec` |
| 端口（传输与解码协议） | ✅ 可用 | `Transport`、`Reader` |
| 目录解析与候选提示 | ✅ 可用 | `Catalog` |
| 执行计划 | ✅ 可用 | `Plan`、`Step` |
| 传输：内存 / 函数 | ✅ 可用 | `datainfra.transport` |
| 解码：行式 / 列式 | ✅ 可用 | `datainfra.reader` |
| 错误树（9 阶段 / 10 类） | ✅ 可用 | `datainfra.DataInfraError` |
| 零依赖与单向依赖门禁 | ✅ 可用 | `scripts/check_imports.py` |
| 机制见证组合门禁 | ✅ 可用 | `scripts/check_composition.py` |
| HTTP / HTTPX / GraphQL / SQL 传输 | ✅ 可用 | `datainfra.transport`（`HttpxTransport` 走 `datainfra[httpx]`） |
| JSON / XML / 行式 / 列式解码 | ✅ 可用 | `datainfra.reader` |
| 三个样本源（SQLite / REST / RSS） | ✅ 可用 | `datainfra.sources` |
| 文件传输（CSV / 文本） | ✅ 可用 | `datainfra.transport` |
| CSV 写回（追加 / 整体替换） | ✅ 可用 | `CsvTransport`、`file.bars` |
| 批次自带转换方法 | ✅ 可用 | `batch.to_records()` / `to_dataframe()` / `to_json()` / `to_jsonl()` |
| 写回 `write()` 与回执信封 | ✅ 可用 | `Source.write`、`WriteReceipt` |
| 第三方 SDK 适配与能力声明 | ✅ 可用 | `SdkTransport`、`TransportCapabilities` |
| 策略：重试 / 限流 / 鉴权 | ✅ 可用 | `datainfra.policy` |
| 出口：pandas / JSONL / MCP 描述 | ✅ 可用 | `datainfra.export` |
| 注册表与命令行 | ✅ 可用 | `SourceRegistry`、`python -m datainfra` |
| 可运行示例 | ✅ 七个 | `examples/` |
| PyPI 发布 | ✅ 已上线（0.9.0） | `.github/workflows/publish.yml` |

## 开发命令

虚拟环境已建在 `.venv`（Python 3.14.4），依赖已装。重建时：

```bash
"C:/Python314/python.exe" -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev,pandas,httpx]"   # 缺可选 extra 时对应测试会自动跳过
```

六道门，任何一条非 0 不得交付：

```bash
.venv/Scripts/python scripts/check_imports.py          # 零依赖 + 单向依赖 + diff 三档
.venv/Scripts/python scripts/check_composition.py       # 机制见证登记
.venv/Scripts/python .workbuddy/skills/python-dev-standard/scripts/check_style.py src tests scripts examples
.venv/Scripts/ruff format --check . && .venv/Scripts/ruff check .
.venv/Scripts/mypy
.venv/Scripts/python -m pytest -q --cov                  # 340 例；覆盖率阈值 85% 由配置提供
                                                          # 定向调试可去掉 --cov，只跑单个文件
```

CI 装什么：测试作业不写死扩展名，而是枚举 `pyproject.toml` 里除了 `dev` 之外的所有 extra
再一次性装上。**新增可选依赖只需在 `pyproject` 里声明**，CI 不用改——这既避免了「本地装了、
CI 没装」的假绿，也让 CI 与用户 `pip install datainfra[extra]` 走同一条路径。

构建与装机（库独有，装不上等于没发布）：

```bash
.venv/Scripts/python -m build
.venv/Scripts/python -m twine check dist/*
```

## 目录导航

| 路径 | 内容 |
| --- | --- |
| `src/datainfra/contract/` | L0：纯数据类型、端口与错误树，零第三方依赖 |
| `src/datainfra/kernel/` | L1：目录、计划、门面；拥有请求循环与观测 |
| `src/datainfra/transport/` | L2：传输实现（HTTP / SQL / 内存 / 函数） |
| `src/datainfra/reader/` | L2：解码实现（行式 / 列式 / JSON / XML） |
| `src/datainfra/sources/` | L3：三个样本源；写新源时照它抄 |
| `src/datainfra/policy/` | 跨切面：`engine/` 调度（稳定）· `schemes/` 协议（按机制增长） |
| `src/datainfra/encoder/` | L2：编码实现（JSON 行 / 表行）；与 reader 互为镜像 |
| `src/datainfra/export/` | 终端层：pandas、JSONL、MCP 描述 |
| `src/datainfra/catalogs/` | L4：名字 → 工厂的注册表 |
| `examples/` | 七个可运行示例，兼作使用文档 |
| `scripts/` | 门禁脚本，属正式资产，同样适用全部代码规范 |
| `tests/contract/` | 逐源契约：六条不变量 + 见证组合；`support.py` 是假源 |
| `tests/unit/` | 单测：值对象规则与内核原语 |
| `docs/notes/` | 方案与计划（非现状） |
| `docs/adr/` | 全部已生效决策，每篇含被否决方案（索引见 `architecture.md` 第 9 节） |

## 文档索引

| 文件 | 内容 | 什么时候读 |
| --- | --- | --- |
| 本文件 | 状态、能力、命令、索引 | 每次开工第一步 |
| [`architecture.md`](architecture.md) | 分层实现边界、调用结构、逐模块清单 | 决定代码放哪个模块 |
| [`notes/design-v1.md`](notes/design-v1.md) | 六根轴、六条不变量、P0–P5 计划 | 改设计之前 |
| [`notes/adding-a-source.md`](notes/adding-a-source.md) | 新源放哪、拆几个文件、如何离线验证 | 接新供应商之前 |
| [`notes/for-agents.md`](notes/for-agents.md) | 面向 Agent 的用法：全量签名、决策表、骨架、陷阱、领域建议 | 用本库搭新项目时 |
| [`notes/review-0.7.1.md`](notes/review-0.7.1.md) | 0.7.1 全量复审：18 项分级问题、决策记录与两批演进方案 | 了解 0.7.2 修复逻辑与 0.8.0 规划 |
| [`notes/review-0.7.md`](notes/review-0.7.md) | 0.7 发布前复审：已修 3 项、待决 4 项、安全复核 | 了解早期 0.7 发布决策 |
| [`notes/security.md`](notes/security.md) | 安全基线：控制清单 + 已接受风险 + 不做的事 | 改传输、鉴权、文件路径之前 |
| [`notes/release.md`](notes/release.md) | 发布流程：Trusted Publishing 配置、标签、演练、回滚 | 每次发版之前 |
| [`notes/legacy-review.md`](notes/legacy-review.md) | 前身库 15 条失效与证据 | 想「照着旧库抄一下」之前 |
| [`notes/source-coverage.md`](notes/source-coverage.md) | 约 40 个源类别折算为约 10 个机制实现 | 想新增一个源之前 |
| [`adr/`](adr/) | 0001–0013，每篇含被否决方案 | 想推翻某个选择时 |
| [`tech-debt.md`](tech-debt.md) | 42 项欠账 + 13 项刻意取舍 | 想「顺手改一下」之前 |
| [`dev-log.md`](dev-log.md) | 变更记录（六字段） | 动同一区域之前 |
| [`../CHANGELOG.md`](../CHANGELOG.md) | 面向使用者的变更 | 任何影响公共 API 的改动 |

## 最近变更

| 日期 | 变更 |
| --- | --- |
| 2026-12-17 | `0.9.0`：二维分页（`Plan` 静态切片 × `follow_cursor`）、`MemoryTransport` 按 `mode` 识别写请求、标准库 `GraphqlTransport`、`JsonReader`/`RecordsReader` 嵌套点路径 `field_map` 与 `missing_nullable_as_none`、可选 `datainfra[httpx]`（`HttpxTransport`），19 机制 28 见证，340 例（90.7%） |
| 2026-12-16 | `0.8.0`（Batch 2）：HTTP 声明式 `OffsetPaging`/`TokenPaging`（关闭 `#42/#38`）、读写 `Field.nullable=False` 强制校验、`SqlTransport` 多方言占位符与 `order_by`、`export.coerce_json_params` CLI/MCP 日期桥接、`AuthManager` 单调时钟、OAuth2 Basic、SDK 游标透传、HTTP 错误摘要、`frames()` 跨批校验，322 例（89.8%） |
| 2026-12-14 | `0.7.2`（Batch 1）：修 6 项 P0（多批 REPLACE 守卫、多批幂等键派生、HTTP 先序列化再签名、查询串合并、TokenClient 协议与重定向加固、路径编码与 `next_url` 端口/降级守卫）+ 写路径 401 续期 + CSV/XML/JSON/CLI 修复 + 17 机制 24 见证 + 文档同步，308 例（89.5%） |
| 2026-12-03 | `0.7.1`：offset 游标改为报错（此前静默重复第一页）、面向 Agent 的使用指南，282 例 |
| 2026-12-02 | 批次转换方法、`ExportError` 补进门面、CSV 公式防护、token 游标护栏，262 例 |
| 2026-12-02 | CSV 双向管道、`PageLimitError`、JSON 字段映射、供应商新源模板，251 例 |
| 2026-12-02 | P4：出口（pandas/JSONL/MCP）、注册表、CLI、文件传输、六个示例，229 例 |
| 2026-12-02 | P2b：写回管道与回执、SDK 适配、编码器层，18 见证 |
| 2026-12-02 | P3：重试 / 限流 / 凭据引擎 / 五种鉴权方案 / 401 续期，11 机制 16 见证 163 例 |
| 2026-12-02 | docs：修正 `architecture.md` 模块清单的 P2 滞后（补 5 个已实现模块、`sources/` 转 ✅） |
| 2026-12-02 | P2：HTTP/SQL 传输、JSON/XML 解码、三个样本源、10 个见证组合、115 例测试 |
| 2026-12-01 | P1：取数管道、契约类型、端口、两道传输与两种解码器、97 例测试 |
| 2026-12-01 | P0：包结构、错误树、两道门禁、36 例测试、CI 三版本矩阵 |
| 2026-11-30 | 架构评审定稿：六轴分解、拼装测试、policy 内外分层、内核变更三分法 |

## 已知限制

- **令牌请求不走传输层**：`UrllibTokenClient` 直接用 urllib，只有注入同一个限流器时才计入配额（tech-debt #24）。
- **鉴权方案还不全**：JWT（RS256）与 AWS SigV4 未实现；HMAC 是通用形态，不是某家规范（tech-debt #25）。
- **只有一种配额算法**：令牌桶覆盖 req/min 与日配额，滑动窗口、并发信号量、credits 计费未做（tech-debt #26）。
- **写回只支持部分组合**：SQL 传输只支持追加（方言化的 upsert 未做，#29）；HTTP 与内存传输支持全部四种模式。
- **没有增量水位**：`kind` 已声明，但「接着上次往后拉」的逻辑尚未实现，跨区间取数只能靠参数。
- **CSV 公式防护默认关闭**：`CsvTransport(formula_guard=True)` 才会给 `= + - @` 开头的字符串加前缀；默认不改字节，因为机器往返优先。
- **CSV 写入只有两种模式**：追加与整体替换；`upsert` / `insert_only` 在文件上没有可表达的含义，会报 `CapabilityError`。
- **声明式分页覆盖范围**：`HttpTransport` / `HttpxTransport` 支持 `Link` 头、`OffsetPaging` 与 `TokenPaging` 三种主流 HTTP 分页；GraphQL POST 翻页由 `GraphqlTransport`（`variables_builder` + `cursor_extractor`）搭配二维 `Plan` 承接。
- **纯文本传输仍只读**：`FileTransport` 不定义写入语义，写文件要么走 `CsvTransport`，要么走导出层（JSONL）。
- **Parquet / Excel 未做**：两者都需要第三方驱动，按 extras 增加（#30）。
- **回执不解析服务端响应**：`WriteReceipt.payload` 原样保留，HTTP 下是文本，需要调用方自己 `json.loads`。
- **pandas 未纳入类型检查**：`datainfra[pandas]` 装的是无 stub 版本，用 `# type: ignore[import-untyped]` 豁免。
- **相对 Link 地址不支持**：`transport/http.py` 只认绝对 URL 的 `Link` 头（tech-debt #21）。
- **覆盖率阈值 85%（分支）**：门禁命令是 `pytest -q --cov`，当前 90.7%；不带 `--cov` 时只跑测试，方便定向调试。
- **pre-commit 已安装**：四个钩子（ruff / ruff-format / 两道自制门禁），`pre-commit run --all-files` 已验证通过。
