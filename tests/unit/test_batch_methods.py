################################################################################
# @Project: datainfra
# @File Path: tests/unit/test_batch_methods.py
# @Description: Conversion methods on RecordBatch: they delegate to the export
#               layer without the contract importing it, so a caller needs no
#               extra import to go from a batch to a frame or JSON.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import json
from datetime import UTC, datetime

# Third-Party Libraries
import pytest

# Local Modules
from datainfra import (
    ExportError,
    Field,
    FieldType,
    Provenance,
    Record,
    RecordBatch,
    Schema,
    SpecError,
)
from datainfra.contract.records import convert_batch, register_exporter
from datainfra.export import to_frame, to_records

################################################################################
# Module Constants
################################################################################
SCHEMA = Schema(
    fields=(
        Field(name="symbol", type=FieldType.STRING, nullable=False),
        Field(name="close", type=FieldType.FLOAT),
        Field(name="ts", type=FieldType.DATETIME),
    )
)


################################################################################
# Module Functions
################################################################################
def _batch() -> RecordBatch:
    """
    Build a small batch with a datetime and a null value.

    :return: Two-row batch.
    """
    # 带时间与空值：转换方法必须处理这两种非 JSON 原生类型
    return RecordBatch(
        schema=SCHEMA,
        rows=(
            Record(values=("AAA", 1.5, datetime(2026, 12, 1, 9, 30, tzinfo=UTC))),
            Record(values=("BBB", None, datetime(2026, 12, 1, 9, 31, tzinfo=UTC))),
        ),
        provenance=Provenance(
            source="unit",
            dataset="unit.bars",
            requested_at=datetime(2026, 12, 1, tzinfo=UTC),
            duration_ms=1.0,
            physical_requests=1,
        ),
    )


def test_to_records_matches_the_function() -> None:
    """
    Verify the method is the function, not a second implementation.
    """
    # 方法与函数同源，否则两套转换逻辑迟早漂移
    batch = _batch()

    assert batch.to_records() == to_records(batch)
    assert batch.to_records()[0]["symbol"] == "AAA"


def test_to_dataframe_matches_the_function() -> None:
    """
    Verify the method produces the same frame as ``to_frame``.
    """
    # pandas 是可选依赖：没装 extras 时这条用例跳过，而不是让整棵树变红
    pytest.importorskip("pandas")
    # 列顺序与 dtype 都由同一条路径决定
    batch = _batch()

    frame = batch.to_dataframe()

    assert list(frame.columns) == ["symbol", "close", "ts"]
    assert frame.equals(to_frame(batch))


def test_to_jsonl_keeps_one_object_per_line() -> None:
    """
    Verify the JSON Lines rendering keeps the trailing newline contract.
    """
    # 行式输出的最后一行也带换行，追加写才不会粘行
    text = _batch().to_jsonl()

    assert text.endswith("\n")
    assert len(text.splitlines()) == 2


def test_to_json_renders_one_array() -> None:
    """
    Verify the array spelling and its indentation option.
    """
    # 整份文档需要能被 json.loads 直接吃下
    batch = _batch()

    payload = json.loads(batch.to_json())

    assert [row["symbol"] for row in payload] == ["AAA", "BBB"]
    assert payload[1]["close"] is None
    assert "\n  " in batch.to_json(indent=2)


def test_unknown_converter_explains_the_import() -> None:
    """
    Verify a missing registration fails with an actionable message.
    """
    # 报错要说清「怎么修」，而不是只抛一个 KeyError
    with pytest.raises(ExportError, match="no exporter registered"):
        convert_batch("parquet", _batch())


def test_registration_rejects_an_empty_name() -> None:
    """
    Verify a blank name cannot be registered.
    """
    # 空名字会让登记与查找永远对不上
    with pytest.raises(SpecError):
        register_exporter("", lambda batch: batch)


def test_custom_converter_can_be_registered() -> None:
    """
    Verify the slot is open to downstream formats.
    """
    # 第三方格式（Parquet、Arrow）应当登记即可用，不必改契约
    register_exporter("symbols", lambda batch: [row.values[0] for row in batch.rows])

    assert _batch().to_records()  # 内置转换仍可用
    assert convert_batch("symbols", _batch()) == ["AAA", "BBB"]
