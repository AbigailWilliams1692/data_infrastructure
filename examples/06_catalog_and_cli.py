################################################################################
# @Project: datainfra
# @File Path: examples/06_catalog_and_cli.py
# @Description: Registry, catalog and MCP tool descriptions: what a deployment
#               looks like when more than one source is involved, and how the
#               command line reuses the same registry.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

"""把多个源登记起来：目录、MCP 描述与命令行。

运行：python examples/06_catalog_and_cli.py

它演示：
1. `SourceRegistry` 只登记「怎么造」，凭据与连接留在调用方手里；
2. 列目录不需要网络——构造源本身不做 IO，这是库的第一条不变量；
3. `tool_specs()` 产出的是纯 dict，MCP 宿主可以直接吃；
4. 同一个注册表可以被命令行复用，脚本与 CLI 不会漂移。
"""

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import json
from pathlib import Path

# Local Modules
from datainfra.catalogs import SourceRegistry
from datainfra.export import registry_tool_specs
from datainfra.sources import CsvFileSource, RssSource

################################################################################
# Module Constants
################################################################################
DATA_DIR = Path(__file__).with_name("data")

# 真实的公开 feed，仅用于展示「目录里同时有文件源与网络源」
FEED_URL = "https://feeds.bbci.co.uk/news/rss.xml"


################################################################################
# Module Functions
################################################################################
def build_registry() -> SourceRegistry:
    """
    构造一个包含两个源的注册表。

    :return: 已登记的注册表。
    """
    # 工厂而非实例：谁持有凭据与连接，谁负责构造
    return (
        SourceRegistry()
        .register("files", lambda: CsvFileSource(DATA_DIR))
        .register("news", lambda: RssSource(FEED_URL))
    )


def main() -> None:
    """
    打印目录、一个 MCP 工具描述，以及等价的命令行。
    """
    registry = build_registry()

    # 列出所有登记名：CLI 的 --source 就用这些名字
    print("registered:", registry.names())

    # 描述目录：这一步不发起任何网络请求
    print("\n== catalog ==")
    print(json.dumps(registry.describe(), ensure_ascii=False, indent=2))

    # MCP 工具描述：name / description / inputSchema / annotations
    print("\n== one MCP tool ==")
    print(json.dumps(registry_tool_specs(registry)[0], ensure_ascii=False, indent=2))

    # 真正取数时才需要源在线
    batch = registry.create("files").fetch("file.bars")
    print(f"\nfiles 源取到 {batch.row_count} 行")

    # 命令行复用同一个注册表：把 build_registry 放进任何可导入的模块即可
    print("\n== 等价命令行 ==")
    print("  python -m datainfra --module examples.06_catalog_and_cli catalog")
    print("  python -m datainfra --module examples.06_catalog_and_cli tools")
    print(
        "  python -m datainfra --module examples.06_catalog_and_cli "
        "fetch --source files --dataset file.bars --format jsonl"
    )


if __name__ == "__main__":
    main()
