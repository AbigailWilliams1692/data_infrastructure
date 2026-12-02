################################################################################
# @Project: datainfra
# @File Path: tests/unit/test_encoders.py
# @Description: Unit tests for record to payload encoding, the write side of
#               the codec axis.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries

# Third-Party Libraries
import pytest

# Local Modules
from datainfra import DatasetSpec, Field, FieldType, Kind, Record, Schema, SpecError
from datainfra.encoder import JsonRows, TableRows

################################################################################
# Module Constants
################################################################################
SCHEMA = Schema(
    fields=(
        Field(name="track_id", type=FieldType.INTEGER, nullable=False),
        Field(name="name", type=FieldType.STRING),
        Field(name="price", type=FieldType.FLOAT),
    )
)

SPEC = DatasetSpec(name="t.tracks", kind=Kind.TABLE, output=SCHEMA)

ROWS = (
    Record(values=(1, "alpha", 0.99)),
    Record(values=(2, None, 1.99)),
)


################################################################################
# Module Functions
################################################################################
def test_json_rows_use_declared_column_names() -> None:
    """
    Verify mapping rows are keyed by declaration, not by storage name.
    """
    # 列名来自声明，记录本身只持有位置化的值
    encoded = JsonRows().encode(ROWS, SPEC)

    assert encoded == [
        {"track_id": 1, "name": "alpha", "price": 0.99},
        {"track_id": 2, "name": None, "price": 1.99},
    ]


def test_json_rows_can_drop_nulls() -> None:
    """
    Verify nulls can be omitted for APIs that treat them as deletions.
    """
    # 某些接口把显式 null 解释为「清空该字段」，省略与置空是两回事
    encoded = JsonRows(include_none=False).encode(ROWS, SPEC)

    assert "name" not in encoded[1]
    assert encoded[0]["name"] == "alpha"


def test_table_rows_apply_the_field_map() -> None:
    """
    Verify storage column names are emitted, values stay positional.
    """
    # 表里的列叫 TrackId，声明里叫 track_id；写出去必须用表里的名字
    encoded = TableRows(field_map={"track_id": "TrackId", "price": "UnitPrice"}).encode(
        ROWS, SPEC
    )

    assert encoded["columns"] == ["TrackId", "name", "UnitPrice"]
    assert encoded["rows"] == [[1, "alpha", 0.99], [2, None, 1.99]]


def test_table_rows_write_a_column_subset_in_order() -> None:
    """
    Verify a subset keeps the order the caller asked for.
    """
    # SQL 依赖列顺序与值顺序一致，子集不能按声明顺序重排
    encoded = TableRows(columns=("name", "track_id")).encode(ROWS[:1], SPEC)

    assert encoded["columns"] == ["name", "track_id"]
    assert encoded["rows"] == [["alpha", 1]]


def test_table_rows_reject_unknown_columns() -> None:
    """
    Verify a column that is not declared fails at encode time.
    """
    # 让驱动去报错会得到一句看不懂的话，编码期拦截才有可读消息
    with pytest.raises(SpecError):
        TableRows(columns=("track",)).encode(ROWS, SPEC)


def test_table_rows_write_nothing_for_empty_input() -> None:
    """
    Verify an empty input still produces a well formed payload.
    """
    # 空输入不该产出半个载荷，传输据此直接跳过发送
    encoded = TableRows().encode((), SPEC)

    assert encoded == {"columns": ["track_id", "name", "price"], "rows": []}
