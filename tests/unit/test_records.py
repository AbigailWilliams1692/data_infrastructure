################################################################################
# @Project: datainfra
# @File Path: tests/unit/test_records.py
# @Description: Value object rules: field, schema, record, page and
#               provenance invariants.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-16
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from datetime import UTC, datetime

# Third-Party Libraries
import pytest

# Local Modules
from datainfra import (
    DecodedPage,
    DecodeError,
    Field,
    FieldType,
    Provenance,
    Record,
    RecordBatch,
    Schema,
    SpecError,
)

################################################################################
# Module Constants
################################################################################
TWO_COLUMNS: Schema = Schema(
    fields=(
        Field(name="symbol", type=FieldType.STRING, nullable=False),
        Field(name="close", type=FieldType.FLOAT),
    )
)


################################################################################
# Module Functions
################################################################################
def test_field_signature_combines_name_and_type() -> None:
    """
    Verify the signature is the unit of schema comparison.
    """
    # 只比名字会漏掉类型漂移，签名把两者捏在一起
    field = Field(name="close", type=FieldType.FLOAT)

    assert field.signature == "close:float"


def test_field_rejects_empty_name() -> None:
    """
    Verify a nameless column is refused.
    """
    # 没有列名就无法取值，构造期拒绝比运行期 KeyError 更早暴露
    with pytest.raises(SpecError):
        Field(name="", type=FieldType.STRING)


def test_schema_rejects_empty_and_duplicate_fields() -> None:
    """
    Verify ambiguous schemas are refused.
    """
    # 空 schema 无法校验任何行，重名列会让字典转换丢数据
    with pytest.raises(SpecError):
        Schema(fields=())
    with pytest.raises(SpecError):
        Schema(
            fields=(
                Field(name="close", type=FieldType.FLOAT),
                Field(name="close", type=FieldType.STRING),
            )
        )


def test_schema_exposes_order_and_lookup() -> None:
    """
    Verify column order and index lookup stay aligned.
    """
    # 位置与列名必须一一对应，否则按位取值会错列
    assert TWO_COLUMNS.column_names == ("symbol", "close")
    assert TWO_COLUMNS.signatures == ("symbol:string", "close:float")
    assert TWO_COLUMNS.index_of("close") == 1

    with pytest.raises(KeyError):
        TWO_COLUMNS.index_of("volume")


def test_record_round_trips_through_dict() -> None:
    """
    Verify a record can be paired with its column names.
    """
    # as_dict 是下游最常见的用法，顺序必须与 schema 一致
    record = Record(values=("AAA", 1.5))

    assert record.as_dict(TWO_COLUMNS) == {"symbol": "AAA", "close": 1.5}


def test_record_width_mismatch_is_a_decode_error() -> None:
    """
    Verify a record with the wrong width is refused.
    """
    # 宽度不符时按名配对只会得到错位的字典，必须报错
    with pytest.raises(DecodeError):
        Record(values=("AAA",)).as_dict(TWO_COLUMNS)


def test_decoded_page_rejects_malformed_rows() -> None:
    """
    Verify a page refuses rows that do not match its schema.
    """
    # 解码器少写一列属于解码 bug，不能等下游碰到才算
    with pytest.raises(DecodeError):
        DecodedPage(schema=TWO_COLUMNS, rows=(Record(values=("AAA",)),))


def test_decoded_page_enforces_non_nullable_columns() -> None:
    """
    Verify ``nullable=False`` columns refuse ``None`` while nullable ones pass.
    """
    # symbol 声明了 nullable=False，读侧出现 None 必须立报 DecodeError
    with pytest.raises(DecodeError, match="non-nullable column 'symbol'"):
        DecodedPage(schema=TWO_COLUMNS, rows=(Record(values=(None, 1.5)),))

    # close 默认 nullable=True，允许携带 None
    page = DecodedPage(schema=TWO_COLUMNS, rows=(Record(values=("AAA", None)),))
    assert page.rows[0].values == ("AAA", None)


def test_batch_reports_empty_and_count() -> None:
    """
    Verify the envelope exposes emptiness and row count.
    """
    # 空批次是正常结果，调用方需要一个稳定的判断入口
    provenance = _provenance()
    empty = RecordBatch(schema=TWO_COLUMNS, rows=(), provenance=provenance)
    filled = RecordBatch(
        schema=TWO_COLUMNS,
        rows=(Record(values=("AAA", 1.5)),),
        provenance=provenance,
    )

    assert empty.is_empty
    assert empty.row_count == 0
    assert not filled.is_empty
    assert filled.row_count == 1


def test_provenance_requires_aware_timestamp() -> None:
    """
    Verify a naive timestamp is refused.
    """
    # 无时区时间戳在跨机器日志里无法排序
    with pytest.raises(SpecError):
        Provenance(
            source="fake",
            dataset="equity.bars",
            requested_at=datetime(2026, 1, 1),  # noqa: DTZ001
            duration_ms=1.0,
            physical_requests=1,
        )


def test_provenance_rejects_negative_counters() -> None:
    """
    Verify counters cannot go below zero.
    """
    # 负数是计算错误，不该被静默记录
    with pytest.raises(SpecError):
        Provenance(
            source="fake",
            dataset="equity.bars",
            requested_at=datetime.now(tz=UTC),
            duration_ms=1.0,
            physical_requests=-1,
        )


def test_provenance_serializes_stably() -> None:
    """
    Verify the serialized key set is stable and JSON friendly.
    """
    # 键集合是日志与导出管道的契约
    payload = _provenance().as_dict()

    assert set(payload) == {
        "source",
        "dataset",
        "requested_at",
        "duration_ms",
        "physical_requests",
        "retries",
        "rate_limit_wait_ms",
        "retry_owner",
        "cache_hit",
        "params",
    }
    assert isinstance(payload["requested_at"], str)


def _provenance() -> Provenance:
    """
    Build a valid provenance record.

    :return: Provenance with all required fields filled.
    """
    # 供多个用例复用，避免每处重复构造参数
    return Provenance(
        source="fake",
        dataset="equity.bars",
        requested_at=datetime.now(tz=UTC),
        duration_ms=1.5,
        physical_requests=1,
    )
