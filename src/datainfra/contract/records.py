################################################################################
# @Project: datainfra
# @File Path: src/datainfra/contract/records.py
# @Description: Value objects for tabular results: fields, schema,
#               records, decoded pages and the result envelope.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-01
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

# Local Modules
from datainfra.contract.errors import DecodeError, SpecError
from datainfra.contract.provenance import Provenance
from datainfra.contract.query import Cursor


################################################################################
# Module Classes
################################################################################
class FieldType(StrEnum):
    """
    Logical type of a column or parameter.

    The set is deliberately small: it describes what a value means, not how a
    driver happens to store it. ``JSON`` exists for nested payloads that are
    carried through untouched instead of being flattened.

    :cvar STRING: Text.
    :cvar INTEGER: Whole number, booleans excluded.
    :cvar FLOAT: Real number.
    :cvar BOOLEAN: True or false.
    :cvar DATETIME: Timezone-aware timestamp.
    :cvar DATE: Calendar date without time.
    :cvar JSON: Arbitrary nested value carried as-is.
    """

    STRING = "string"
    INTEGER = "integer"
    FLOAT = "float"
    BOOLEAN = "boolean"
    DATETIME = "datetime"
    DATE = "date"
    JSON = "json"


@dataclass(frozen=True, slots=True)
class Field:
    """
    One column of a result.

    :param name: Snake case column name, stable across releases.
    :param type: Logical type used for validation and export.
    :param nullable: Whether the column may carry ``None``.
    :raises SpecError: If ``name`` is empty.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    name: str
    type: FieldType
    nullable: bool = True

    def __post_init__(self) -> None:
        """
        Reject an empty column name.

        :raises SpecError: If ``name`` is empty.
        """
        # 列名是下游取值的唯一依据，空名字会让 as_dict 静默覆盖
        if not self.name:
            raise SpecError("field name must not be empty")

    ############################################################################
    # Utility Methods
    ############################################################################
    @property
    def signature(self) -> str:
        """
        Render the column as ``name:type``.

        :return: Stable text used for schema comparison and error messages.
        """
        # 只比名字会漏掉类型漂移，签名把两者捏成一个可比较的字符串
        return f"{self.name}:{self.type.value}"


@dataclass(frozen=True, slots=True)
class Schema:
    """
    Ordered set of columns describing a result.

    Equality is structural, which is what the schema-mismatch check relies on:
    same columns in the same order with the same types is the only accepted
    shape.

    :param fields: Columns in declaration order.
    :raises SpecError: If ``fields`` is empty or contains duplicate names.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    fields: tuple[Field, ...]

    def __post_init__(self) -> None:
        """
        Reject empty and ambiguous schemas.

        :raises SpecError: If no fields are given or names repeat.
        """
        # 空 schema 无法验证任何记录，重复列名会让 as_dict 丢数据
        if not self.fields:
            raise SpecError("schema must declare at least one field")
        names = [field.name for field in self.fields]
        if len(names) != len(set(names)):
            raise SpecError(f"duplicate column names in schema: {names}")

    ############################################################################
    # Utility Methods
    ############################################################################
    @property
    def column_names(self) -> tuple[str, ...]:
        """
        Return the column names in order.

        :return: Column name tuple.
        """
        # 列名顺序即记录内元组的顺序，下游按位取值依赖它
        return tuple(field.name for field in self.fields)

    @property
    def signatures(self) -> tuple[str, ...]:
        """
        Return ``name:type`` signatures in order.

        :return: Signature tuple used for schema comparison.
        """
        # 比签名而不是比对象，错误信息与比较口径保持一致
        return tuple(field.signature for field in self.fields)

    def index_of(self, name: str) -> int:
        """
        Return the position of a column.

        :param name: Column name to look up.
        :return: Zero-based position.
        :raises KeyError: If the column does not exist.
        """
        # 用列名反查位置，避免调用方自己维护一份顺序表
        for index, field in enumerate(self.fields):
            if field.name == name:
                return index
        raise KeyError(name)


@dataclass(frozen=True, slots=True)
class Record:
    """
    One row of values aligned to :class:`Schema`.

    :param values: Values in the same order as the schema fields.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    values: tuple[Any, ...]

    ############################################################################
    # Utility Methods
    ############################################################################
    def as_dict(self, schema: Schema) -> dict[str, Any]:
        """
        Pair the values with their column names.

        :param schema: Schema the record was decoded against.
        :return: Mapping from column name to value.
        :raises DecodeError: If the record width does not match the schema.
        """
        # 宽度不符说明解码器越界写值，此时按名配对只会得到错位的字典
        if len(self.values) != len(schema.fields):
            raise DecodeError(
                f"record has {len(self.values)} values, "
                f"schema declares {len(schema.fields)}"
            )
        return dict(zip(schema.column_names, self.values, strict=True))


@dataclass(frozen=True, slots=True)
class DecodedPage:
    """
    One page of records produced by a reader.

    The reader reports the schema it actually produced, not the one it was
    asked for. That is what makes schema drift detectable instead of silently
    reshaped.

    :param schema: Schema produced by the reader.
    :param rows: Records in this page.
    :raises DecodeError: If any record width does not match ``schema``.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    schema: Schema
    rows: tuple[Record, ...]

    def __post_init__(self) -> None:
        """
        Reject records whose width does not match the produced schema.

        :raises DecodeError: If a record carries the wrong number of values.
        """
        # 宽度错误必须在这一层炸掉：再往下就只能靠下游偶然报错才发现
        width = len(self.schema.fields)
        for index, row in enumerate(self.rows):
            if len(row.values) != width:
                raise DecodeError(
                    f"row {index} has {len(row.values)} values, schema declares {width}"
                )


@dataclass(frozen=True, slots=True)
class RecordBatch:
    """
    Result envelope returned by every source.

    :param schema: Schema the rows conform to.
    :param rows: Records in this batch.
    :param provenance: Where this batch came from and what it cost.
    :param cursor: Position of the next page, ``None`` when exhausted.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    schema: Schema
    rows: tuple[Record, ...]
    provenance: Provenance
    cursor: Cursor | None = None

    ############################################################################
    # Utility Methods
    ############################################################################
    @property
    def is_empty(self) -> bool:
        """
        Tell whether the batch carries no rows.

        :return: ``True`` when there are no rows.
        """
        # 空批次是正常结果而不是错误，下游用这个属性分支即可
        return not self.rows

    @property
    def row_count(self) -> int:
        """
        Return the number of rows.

        :return: Row count.
        """
        # 避免调用方到处写 len(batch.rows)
        return len(self.rows)
