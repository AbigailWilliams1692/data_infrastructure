# 示例

七个可直接运行的脚本，从「读一个 CSV」到「把一家新供应商接进自己的项目」。
全部以 `python examples/xx.py` 运行；只有 03 与 04 需要网络。

先装好开发环境：

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev,pandas]"
```

| 文件 | 需要网络 | 教什么 |
| --- | --- | --- |
| `01_csv_quickstart.py` | 否 | 最小完整流程：目录 → 取数 → DataFrame → 写回同一份 CSV |
| `02_sqlite_read_write.py` | 否 | 写回与回执；只读数据集如何被拒绝 |
| `03_rest_api.py` | 是 | 真实 REST：Bearer 鉴权、重试、限流、分页 |
| `04_rss_feed.py` | 是 | 换协议不换接口：XML 与 JSON 的返回形状一致 |
| `05_custom_source.py` | 否（自带本地服务） | 接入新供应商的三步；日期区间如何拆成多次请求 |
| `06_catalog_and_cli.py` | 否（列目录不需网络） | 注册表、MCP 工具描述、命令行复用 |
| `07_vendor_source/` | 否（录好的响应） | 新供应商放哪、拆几个文件：声明 + 传输 + 装配 |

## 心智模型

一次取数只有四个概念：

```python
source = CsvFileSource("examples/data")  # 源：传输 + 解码器 + 声明
source.catalog()  # 目录：你能给我什么
batch = source.fetch("file.bars")  # 取数：带 schema 与出处的批次
frame = to_frame(batch)  # 出口：转成分析用的表
```

- **源**（`Source`）把「从哪拿」和「怎么解」接起来。构造它**不做任何 IO**。
- **目录**（`catalog()`）是机器可读的声明：数据集名、参数、输出列、是否可写。
- **批次**（`RecordBatch`）是唯一的返回形状，无论背后是 CSV、SQL 还是 REST。
- **出处**（`provenance`）记录来源、耗时、物理请求数、重试次数、配额等待。

## 加一个新源要写什么

结论先说：**放进你自己的项目，不进 `datainfra` 仓库**。库里的四个源是「四种接入形态的参照」，
不是「已支持的供应商」。判定标准与目录结构见 [`docs/notes/adding-a-source.md`](../docs/notes/adding-a-source.md)，
可运行的最小包见 [`07_vendor_source/`](07_vendor_source)。

如果是特殊协议（分页、多端点、非通用格式），照 `05_custom_source.py` 抄，三步：

1. **声明**：`DatasetSpec(name=..., output=Schema(...), params=(...), locator=...)`。
2. **解码**：复用 `JsonReader` / `XmlReader` / `CsvReader` / `RecordsReader`，只补字段映射；
   形状特殊就写一个 40 行的解码器。
3. **计划**：一次请求取完就不用写；要分页或切时间窗就覆写 `plan()`，每步用
   `Step(params={...})` 带自己的参数。

传输、鉴权、重试、限流、观测全部复用，不需要改 `src/datainfra/` 里的任何一行。

## 装上策略只需要一个对象

```python
from datainfra import Policies
from datainfra.policy import AuthManager, Bearer, RetryPolicy, TokenBucket

policies = Policies(
    auth=AuthManager(Bearer(Secret(token))),  # 凭据：缓存与刷新都在引擎里
    retry=RetryPolicy(max_attempts=3),  # 重试：读错误的 retryable 决定
    rate_limit=TokenBucket.per_minute(30),  # 配额：阻塞而不是拒绝
)
source = RestJsonSource(datasets=(MY_DATASET,), policies=policies)
```

`03_rest_api.py` 就是这段代码的可运行版本。

## 命令行

注册表放进任意可导入的模块并暴露 `build_registry()`，然后：

```bash
python -m datainfra --module my_project.registry catalog
python -m datainfra --module my_project.registry tools
python -m datainfra --module my_project.registry fetch \
    --source vendorx --dataset vendorx.bars.daily \
    --params '{"symbol": "AAPL", "start": "2026-12-01"}' --format jsonl
```

`tools` 的输出是 MCP 工具描述，纯 JSON，不含任何 SDK 依赖。
