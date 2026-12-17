# datainfra

同一个接口，接所有数据源。传输、鉴权、分页、编解码、限流、重试全部收进管道，新增数据源只新增文件。

```python
from datainfra.sources import CsvFileSource

source = CsvFileSource("examples/data")
batch = source.fetch("file.bars")  # → 带 schema 与出处的行集

frame = batch.to_dataframe()  # 需要 pandas 时再装上
rows = batch.to_records()  # 零依赖：列名 → 值的映射
text = batch.to_json()  # 或 to_jsonl()：一行一个对象
```

## 装什么

```bash
pip install datainfra               # 核心，零第三方依赖
pip install "datainfra[pandas]"     # 需要 DataFrame 时
pip install "datainfra[httpx]"      # 需要连接池 / Cookie 保持 / HTTP/2 时
```

Python 要求 `>=3.12`。

## 它解决什么

同一个逻辑请求，背后可能是不同的东西：

| 场景 | 你要写的 | 库替你做的 |
| --- | --- | --- |
| 读本地 CSV | 一份 `DatasetSpec` | 读文件、按类型转换、校验列 |
| 读 SQLite 表 | 一行 `SqliteSource(conn)` | 拼 SQL、offset 翻页、列名映射 |
| 调 REST API | 一份 `DatasetSpec` + 字段映射 | 路径模板、`Link` 翻页、状态码分类 |
| 带 OAuth2 的行情 API | 一个 `AuthManager` | 取令牌、缓存、临期刷新、401 续期一次 |
| 写回数据库 / 接口 | 一个 `WriteSpec` | 切批、编码、发送、回执、幂等判断 |
| 交给 pandas 或 Agent | 一个 `batch.to_dataframe()` / `tool_specs` | 类型转换、JSON Schema 描述 |

## 四件事是一等公民

- **目录**：`source.catalog()` 说出「我能提供什么」，机器可读，不需要翻文档。
- **信封**：所有源都返回 `RecordBatch`，下游换供应商不改代码。
- **出处**：每个批次带来源、耗时、物理请求数、重试次数、配额等待。
- **契约**：源必须通过同一套契约测试；不变量由 CI 强制，不靠自觉。

## 例子

`examples/` 里有七个可直接运行的脚本，从「读一个 CSV」到「接一家新 API」：

```bash
python examples/01_csv_quickstart.py      # 离线
python examples/02_sqlite_read_write.py   # 离线，读写往返
python examples/05_custom_source.py       # 离线，自带模拟供应商
python examples/06_catalog_and_cli.py     # 离线，目录 / MCP / CLI
```

其余两个（`03_rest_api.py`、`04_rss_feed.py`）走真实网络，失败时会打印诊断而不是堆栈。

命令行复用同一个注册表：

```bash
datainfra --module my_project.registry catalog      # 或 python -m datainfra ...
datainfra --module my_project.registry fetch \
    --source files --dataset file.bars --format jsonl
```

## 明确不做

不做服务、不做数仓、不做调度、不做推送订阅（WebSocket / Kafka）与 CDC。库只回答
「怎么取一次、怎么写一次」，其余交给调用方。

## 文档

- `docs/README.md` — 交接入口：当前状态、能力表、命令、索引
- `docs/architecture.md` — 分层边界与模块清单
- `docs/notes/design-v1.md` — 设计稿：六根轴、不变量、阶段计划
- `docs/adr/` — 十三篇决策记录，每篇含被否决方案
- `docs/tech-debt.md` — 欠账与**刻意取舍**（后者用来挡「顺手优化」）
- `docs/notes/for-agents.md` — **给 AI Agent 的用法指南**：全量签名、接源决策表、骨架、14 条陷阱、领域建议

## 开发

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev,pandas,httpx]"
python -m pytest -q
```

六道门（依赖方向、见证组合、风格、ruff、mypy、pytest）的命令见 `docs/README.md`。
