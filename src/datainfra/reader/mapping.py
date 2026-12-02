################################################################################
# @Project: datainfra
# @File Path: src/datainfra/reader/mapping.py
# @Description: Shared mapping logic: turn column-keyed mappings into
#               records aligned with a schema.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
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
) -> tuple[Record, ...]:
    """
    Convert column-keyed mappings into records aligned with a schema.

    Every reader that ends up with a mapping per row shares this function, so
    the "missing key" error and the column order stay identical no matter which
    format the payload arrived in.

    :param schema: Schema the records are built against.
    :param items: One mapping per row.
    :param field_map: Column name mapped to payload key; identity by default.
    :param spec: Declaration used for error context.
    :return: Records in the order of ``items``.
    :raises DecodeError: If an entry is not a mapping or a key is missing.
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

        # 按 schema 顺序取值，缺键直接报出列名与原始键名
        values: list[Any] = []
        for field in schema.fields:
            key = mapping.get(field.name, field.name)
            if key not in item:
                raise DecodeError(
                    f"missing key {key!r} for column {field.name!r} in {spec.name!r}"
                )
            values.append(item[key])
        rows.append(Record(values=tuple(values)))
    return tuple(rows)
