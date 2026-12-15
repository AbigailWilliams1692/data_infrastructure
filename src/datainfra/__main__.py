################################################################################
# @Project: datainfra
# @File Path: src/datainfra/__main__.py
# @Description: Command line entry point: list catalogs, fetch a dataset or
#               print MCP tool descriptions, for a registry supplied by the
#               caller's own module.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-16
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import argparse
import importlib
import json
import sys
from collections.abc import Sequence
from typing import Any

# Local Modules
from datainfra.catalogs.registry import SourceRegistry
from datainfra.contract.errors import DataInfraError, ParamError
from datainfra.export.frame import to_records
from datainfra.export.jsonl import to_jsonl, write_jsonl
from datainfra.export.mcp import coerce_json_params, registry_tool_specs

################################################################################
# Module Constants
################################################################################
# 默认工厂名：约定优于配置，用户模块里叫 build_registry 即可零参数接入
DEFAULT_FACTORY: str = "build_registry"

# 退出码：0 正常，2 库错误，3 装配错误（模块或工厂找不到）
EXIT_OK: int = 0
EXIT_LIBRARY_ERROR: int = 2
EXIT_WIRING_ERROR: int = 3

# 表格渲染的最大列宽，超过就截断，避免一行横穿终端
MAX_CELL_WIDTH: int = 32


################################################################################
# Module Functions
################################################################################
def main(argv: Sequence[str] | None = None) -> int:
    """
    Run one command and return its exit code.

    :param argv: Arguments to parse, ``None`` reads ``sys.argv``.
    :return: Process exit code.
    """
    # 参数解析放在 main 里，便于测试直接传 argv
    args = _parser().parse_args(argv)
    try:
        registry = _load_registry(args.module, args.factory)
    except (ImportError, AttributeError, TypeError) as error:
        print(f"error: cannot load registry: {error}", file=sys.stderr)
        return EXIT_WIRING_ERROR
    except DataInfraError as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_LIBRARY_ERROR

    try:
        if args.command == "catalog":
            return _cmd_catalog(registry, args)
        if args.command == "tools":
            return _cmd_tools(registry)
        return _cmd_fetch(registry, args)
    except DataInfraError as error:
        # 库错误已经结构化，直接打印即可，不需要堆栈
        print(f"error: {error}", file=sys.stderr)
        return EXIT_LIBRARY_ERROR


def _parser() -> argparse.ArgumentParser:
    """
    Build the argument parser.

    :return: Configured parser.
    """
    # 三个子命令覆盖「看有什么、取一次、导出成工具」
    parser = argparse.ArgumentParser(
        prog="datainfra", description="Inspect and query a datainfra deployment."
    )
    parser.add_argument("--module", required=True, help="module exposing a registry")
    parser.add_argument(
        "--factory", default=DEFAULT_FACTORY, help="factory name inside that module"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    catalog = subparsers.add_parser("catalog", help="list sources and datasets")
    catalog.add_argument("--source", default=None, help="only show one source")

    subparsers.add_parser("tools", help="print MCP tool descriptions as JSON")

    fetch = subparsers.add_parser("fetch", help="fetch one dataset")
    fetch.add_argument("--source", required=True)
    fetch.add_argument("--dataset", required=True)
    fetch.add_argument(
        "--params", default="{}", help="JSON object of dataset parameters"
    )
    fetch.add_argument(
        "--format", choices=("table", "jsonl"), default="table", help="output format"
    )
    fetch.add_argument("--out", default=None, help="write jsonl to this path")
    return parser


def _load_registry(module: str, factory: str) -> SourceRegistry:
    """
    Import the caller's module and call its registry factory.

    :param module: Importable module path.
    :param factory: Function name returning a registry.
    :return: Registry built by that function.
    :raises ImportError: If the module cannot be imported.
    :raises AttributeError: If the factory is missing.
    :raises TypeError: If the factory does not return a registry.
    """
    # 库不猜测部署结构：注册表由使用方的模块提供
    imported = importlib.import_module(module)
    builder = getattr(imported, factory)
    registry = builder()
    if not isinstance(registry, SourceRegistry):
        raise TypeError(f"{module}.{factory}() must return a SourceRegistry")
    return registry


def _cmd_catalog(registry: SourceRegistry, args: argparse.Namespace) -> int:
    """
    Print the catalog as JSON.

    :param registry: Registry to describe.
    :param args: Parsed arguments carrying the optional source filter.
    :return: Exit code.
    """
    # 输出就是 describe() 的结果，CLI 不做二次加工，便于管道消费
    described = registry.describe()
    if args.source is not None:
        described = [item for item in described if item["name"] == args.source]
    print(_dumps(described))
    return EXIT_OK


def _cmd_tools(registry: SourceRegistry) -> int:
    """
    Print MCP tool descriptions as JSON.

    :param registry: Registry to describe.
    :return: Exit code.
    """
    # 纯 dict 输出，无需 MCP SDK：贴进任何宿主都能用
    print(_dumps(registry_tool_specs(registry)))
    return EXIT_OK


def _cmd_fetch(registry: SourceRegistry, args: argparse.Namespace) -> int:
    """
    Fetch one dataset and print or write it.

    :param registry: Registry to resolve the source from.
    :param args: Parsed arguments carrying source, dataset and format.
    :return: Exit code.
    """
    # 参数是 JSON 对象：格式错误或非对象输入转为结构化 ParamError，避免打印堆栈
    try:
        params = json.loads(args.params)
    except json.JSONDecodeError as error:
        raise ParamError(f"--params must be valid JSON: {error.msg}") from error
    if not isinstance(params, dict):
        raise ParamError(f"--params must be a JSON object, got {type(params).__name__}")

    with registry.create(args.source) as source:
        # JSON 边界桥接：按声明将 ISO 日期/时间字符串转为 date/datetime 对象
        spec = source.catalog().get(args.dataset)
        coerced = coerce_json_params(spec, params)
        batch = source.fetch(args.dataset, **coerced)

    if args.out is not None:
        write_jsonl(batch, args.out)
        print(f"wrote {batch.row_count} rows to {args.out}")
        return EXIT_OK
    if args.format == "jsonl":
        sys.stdout.write(to_jsonl(batch))
        return EXIT_OK

    print(_table(to_records(batch), batch.schema.column_names))
    print(f"-- {batch.row_count} rows from {batch.provenance.source}")
    return EXIT_OK


def _dumps(payload: Any) -> str:
    """
    Render JSON for humans and for pipes.

    :param payload: JSON-serializable value.
    :return: Indented JSON text.
    """
    # 不转义中文：终端里看目录不该出现 \u4e2d\u6587
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _table(rows: list[dict[str, Any]], columns: Sequence[str]) -> str:
    """
    Render rows as a fixed width table.

    :param rows: Mapping rows to render.
    :param columns: Column order, taken from the schema.
    :return: Table text, header included.
    """
    # 先算每列宽度：取表头与单元格的最大值，再按上限截断
    cells = [[_cell(row.get(name)) for name in columns] for row in rows]
    widths = [
        min(MAX_CELL_WIDTH, max([len(name), *(len(row[index]) for row in cells)]))
        for index, name in enumerate(columns)
    ]

    header = "  ".join(name.ljust(widths[index]) for index, name in enumerate(columns))
    separator = "  ".join("-" * width for width in widths)
    body = [
        "  ".join(
            value[: widths[index]].ljust(widths[index])
            for index, value in enumerate(row)
        )
        for row in cells
    ]
    return "\n".join([header, separator, *body])


def _cell(value: Any) -> str:
    """
    Render one cell as text.

    :param value: Cell value.
    :return: Text, empty for ``None``.
    """
    # None 与空串在表格里都显示为空，避免出现字面上的 None
    return "" if value is None else str(value)


################################################################################
# Script Entry Point
################################################################################
if __name__ == "__main__":
    raise SystemExit(main())
