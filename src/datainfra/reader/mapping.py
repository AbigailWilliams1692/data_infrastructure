################################################################################
# @Project: datainfra
# @File Path: src/datainfra/reader/mapping.py
# @Description: Shared mapping logic: turn column-keyed mappings into
#               records aligned with a schema.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-17
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from collections.abc import Mapping, Sequence
from typing import Any

# Local Modules
from datainfra.contract.dataset import DatasetSpec
from datainfra.contract.errors import DecodeError
from datainfra.contract.records import Record, Schema


################################################################################
# Module Functions
################################################################################
def records_from_mappings(
    schema: Schema,
    items: Sequence[Any],
    field_map: Mapping[str, str] | None,
    spec: DatasetSpec,
    *,
    missing_nullable_as_none: bool = False,
) -> tuple[Record, ...]:
    """
    Convert column-keyed mappings into records aligned with a schema.

    Every reader that ends up with a mapping per row shares this function, so
    the "missing key" error and the column order stay identical no matter which
    format the payload arrived in. Values in ``field_map`` may be flat keys or
    dot paths such as ``"homeTeam.id"`` for nested JSON objects; an exact flat
    key match always takes precedence over dot-path traversal.

    :param schema: Schema the records are built against.
    :param items: One mapping per row.
    :param field_map: Column name mapped to payload key or dot path; identity
        by default.
    :param spec: Declaration used for error context.
    :param missing_nullable_as_none: When ``True``, an omitted key whose schema
        field has ``nullable=True`` resolves to ``None`` instead of raising
        :class:`DecodeError`. Non-nullable fields still fail when absent.
    :return: Records in the order of ``items``.
    :raises DecodeError: If an entry is not a mapping, a nested path crosses a
        non-mapping scalar, or a required key is missing.
    """
    # 映射表缺省为空，表示列名与键名一致
    mapping = field_map or {}
    rows: list[Record] = []
    for index, item in enumerate(items):
        # 非映射条目说明协议理解错了，继续解析只会得到一串无意义的行
        if not isinstance(item, Mapping):
            raise DecodeError(
                f"row {index} of {spec.name!r} must be a mapping, "
                f"got {type(item).__name__}"
            )

        # 按 schema 顺序取值，支持嵌套点路径；缺键按可空策略决定报错或补 None
        values: list[Any] = []
        for field in schema.fields:
            key = mapping.get(field.name, field.name)
            found, value = _extract_value(item, key, spec, field.name)
            if not found:
                if missing_nullable_as_none and field.nullable:
                    values.append(None)
                    continue
                raise DecodeError(
                    f"missing key {key!r} for column {field.name!r} in {spec.name!r}"
                )
            values.append(value)
        rows.append(Record(values=tuple(values)))
    return tuple(rows)


def _extract_value(
    item: Mapping[str, Any],
    key: str,
    spec: DatasetSpec,
    column: str,
) -> tuple[bool, Any]:
    """
    Extract one value from a mapping by exact key or nested dot path.

    :param item: Mapping representing one decoded row.
    :param key: Flat key or dot-separated path such as ``"homeTeam.id"``.
    :param spec: Dataset declaration used for error context.
    :param column: Target column name used for error context.
    :return: Pair ``(found, value)``; an explicit ``None`` intermediate object
        returns ``(True, None)`` so nullable columns decode cleanly while
        non-nullable columns fail validation on the resulting ``None``.
    :raises DecodeError: If an intermediate segment is neither a mapping nor
        ``None``.
    """
    # 精确键名优先，确保字面含点号的平铺键名（如 "a.b"）向后兼容
    if key in item:
        return True, item[key]
    if "." not in key:
        return False, None
    segments = key.split(".")
    if any(not segment for segment in segments):
        return False, None

    node: Any = item
    for segment in segments:
        if node is None:
            return True, None
        if not isinstance(node, Mapping):
            raise DecodeError(
                f"cannot traverse {key!r} for column {column!r} in {spec.name!r}: "
                f"expected mapping before {segment!r}, got {type(node).__name__}"
            )
        if segment not in node:
            return False, None
        node = node[segment]
    return True, node
