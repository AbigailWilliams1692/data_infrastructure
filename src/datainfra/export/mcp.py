################################################################################
# @Project: datainfra
# @File Path: src/datainfra/export/mcp.py
# @Description: Turn a catalog into MCP tool descriptions: plain dictionaries,
#               so this module never depends on any MCP SDK.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-16
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Final

# Local Modules
from datainfra.contract.dataset import DatasetSpec, ParamSpec
from datainfra.contract.errors import ParamError
from datainfra.contract.records import FieldType

if TYPE_CHECKING:
    from datainfra.catalogs.registry import SourceRegistry

################################################################################
# Module Constants
################################################################################
# 参数类型到 JSON Schema 的映射：MCP 的输入模式就是 JSON Schema
_PARAM_SCHEMAS: Final[dict[FieldType, dict[str, Any]]] = {
    FieldType.STRING: {"type": "string"},
    FieldType.INTEGER: {"type": "integer"},
    FieldType.FLOAT: {"type": "number"},
    FieldType.BOOLEAN: {"type": "boolean"},
    FieldType.DATE: {"type": "string", "format": "date"},
    FieldType.DATETIME: {"type": "string", "format": "date-time"},
}

# MCP 工具名只允许字母、数字、下划线与连字符，点号必须替换
_TOOL_NAME_SEPARATOR: Final[str] = "_"


################################################################################
# Module Functions
################################################################################
def tool_name(spec: DatasetSpec) -> str:
    """
    Derive the tool name a dataset is exposed under.

    :param spec: Dataset declaration.
    :return: Dotted name with separators replaced by underscores.
    """
    # 数据集名带点便于分级，工具名不允许，只能在边界上翻译一次
    return spec.name.replace(".", _TOOL_NAME_SEPARATOR)


def tool_spec(spec: DatasetSpec) -> dict[str, Any]:
    """
    Describe one dataset as an MCP tool.

    :param spec: Dataset declaration.
    :return: Tool description with a JSON Schema input.
    """
    # 只读与可写要在描述里分开：宿主据此决定是否要求人工确认
    return {
        "name": tool_name(spec),
        "description": spec.description or spec.name,
        "inputSchema": {
            "type": "object",
            "properties": {param.name: _param_schema(param) for param in spec.params},
            "required": [param.name for param in spec.params if param.required],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": spec.write is None,
            "destructiveHint": spec.write is not None,
        },
    }


def tool_specs(specs: Iterable[DatasetSpec]) -> list[dict[str, Any]]:
    """
    Describe several datasets as MCP tools.

    :param specs: Dataset declarations, usually ``source.catalog()``.
    :return: One tool description per dataset, in declaration order.
    """
    # 顺序保持声明顺序，便于人工比对目录与工具列表
    return [tool_spec(spec) for spec in specs]


def _param_schema(param: ParamSpec) -> dict[str, Any]:
    """
    Describe one parameter as a JSON Schema property.

    :param param: Parameter declaration.
    :return: Property schema, description included when present.
    """
    # 类型映射之外只补描述，required 由外层的 required 列表表达
    schema = dict(_PARAM_SCHEMAS.get(param.type, {"type": "string"}))
    if param.description:
        schema["description"] = param.description
    return schema


def coerce_json_params(spec: DatasetSpec, raw: Mapping[str, Any]) -> dict[str, Any]:
    """
    Parse ISO 8601 strings for ``DATE`` and ``DATETIME`` JSON parameters.

    JSON payloads from CLI flags or MCP tool calls cannot carry native Python
    ``date`` or ``datetime`` objects, while :meth:`DatasetSpec.validate_params`
    deliberately rejects strings for Python callers. Calling this helper at the
    JSON boundary bridges the two without relaxing the contract.

    :param spec: Dataset declaration supplying parameter types.
    :param raw: Raw mapping decoded from JSON.
    :return: Copy of ``raw`` with declared ISO date/datetime strings parsed.
    :raises ParamError: If a declared date/datetime string is malformed or naive.
    """
    # 只转换声明为 DATE/DATETIME 的字符串参数，其余原样交由 validate_params 校验
    converted = dict(raw)
    for param in spec.params:
        if param.name not in converted:
            continue
        value = converted[param.name]
        if not isinstance(value, str):
            continue
        if param.type is FieldType.DATE:
            try:
                converted[param.name] = date.fromisoformat(value)
            except ValueError as error:
                raise ParamError(
                    f"parameter {param.name!r} expects ISO date (YYYY-MM-DD), "
                    f"got {value!r}"
                ) from error
        elif param.type is FieldType.DATETIME:
            try:
                parsed = datetime.fromisoformat(value)
            except ValueError as error:
                raise ParamError(
                    f"parameter {param.name!r} expects ISO datetime, got {value!r}"
                ) from error
            if parsed.tzinfo is None:
                raise ParamError(
                    f"parameter {param.name!r} expects timezone-aware ISO datetime, "
                    f"got {value!r}"
                )
            converted[param.name] = parsed
    return converted


def registry_tool_specs(registry: "SourceRegistry") -> list[dict[str, Any]]:
    """
    Describe every dataset of every registered source as an MCP tool.

    Lives here, not on the registry, because ``catalogs`` must not import
    ``export``: the export layer is a terminal and nothing may depend on it.

    :param registry: Registry whose sources are described.
    :return: Tool descriptions, source by source in name order.
    """
    # 只用方法不用类型：运行期不需要导入，注解由 TYPE_CHECKING 提供
    tools: list[dict[str, Any]] = []
    for source in registry.sources().values():
        with source:
            tools.extend(tool_specs(source.catalog()))
    return tools
