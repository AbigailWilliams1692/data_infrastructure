################################################################################
# @Project: datainfra
# @File Path: tests/unit/test_export.py
# @Description: Unit tests for the export layer: records, JSON Lines, DataFrames
#               and MCP tool descriptions.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-16
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import json
from datetime import UTC, date, datetime
from pathlib import Path

# Third-Party Libraries
import pytest

# Local Modules
from datainfra import (
    DatasetSpec,
    ExportError,
    Field,
    FieldType,
    Kind,
    ParamError,
    ParamSpec,
    Provenance,
    Record,
    RecordBatch,
    Schema,
    WriteMode,
    WriteSpec,
)
from datainfra.export import (
    coerce_json_params,
    frames,
    to_frame,
    to_jsonl,
    to_records,
    tool_spec,
    tool_specs,
    write_jsonl,
)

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

SPEC = DatasetSpec(
    name="equity.daily",
    kind=Kind.SERIES,
    output=SCHEMA,
    params=(
        ParamSpec(name="symbol", type=FieldType.STRING, required=True),
        ParamSpec(name="start", type=FieldType.DATE, description="Inclusive."),
    ),
    description="Daily close price.",
)

MOMENT = datetime(2026, 12, 2, 9, 30, tzinfo=UTC)


################################################################################
# Module Functions
################################################################################
def test_to_records_returns_column_keyed_mappings() -> None:
    """
    Verify the dependency free export keeps declaration order.
    """
    # 顺序稳定，让 CSV 与 JSON 输出的列序可预期
    rows = to_records(_batch())

    assert list(rows[0]) == ["symbol", "close", "ts"]
    assert rows[0]["symbol"] == "AAA"


def test_to_jsonl_writes_one_object_per_line() -> None:
    """
    Verify the format is line delimited and newline terminated.
    """
    # 每行一个对象才能追加与断点续写，数组做不到
    text = to_jsonl(_batch())

    lines = text.splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["symbol"] == "AAA"
    assert text.endswith("\n")


def test_to_jsonl_serializes_datetimes() -> None:
    """
    Verify datetimes become ISO 8601 text.
    """
    # json 模块不认识 datetime，必须由导出层决定表示法
    payload = json.loads(to_jsonl(_batch()).splitlines()[0])

    assert payload["ts"] == MOMENT.isoformat()


def test_to_jsonl_of_an_empty_batch_is_empty_text() -> None:
    """
    Verify zero rows produce zero lines.
    """
    # 空结果不该产出一个空数组或一个空对象
    assert to_jsonl(_batch(rows=())) == ""


def test_write_jsonl_can_append(tmp_path: Path) -> None:
    """
    Verify append mode keeps earlier lines.

    :param tmp_path: Temporary directory.
    """
    # 分片写入依赖追加：每天一批，不读回已有内容
    target = tmp_path / "bars.jsonl"

    write_jsonl(_batch(), target)
    write_jsonl(_batch(), target, append=True)

    assert len(target.read_text(encoding="utf-8").splitlines()) == 4


def test_to_frame_builds_a_dataframe() -> None:
    """
    Verify a batch becomes a typed frame with declared columns.
    """
    # pandas 是可选依赖：没装 extras 时这条用例跳过，而不是让整棵树变红
    pytest.importorskip("pandas")
    # 分析代码最常走这一步，列名必须与声明一致
    frame = to_frame(_batch())

    assert list(frame.columns) == ["symbol", "close", "ts"]
    assert len(frame) == 2


def test_frames_concatenate_pages(tmp_path: Path) -> None:
    """
    Verify several pages combine into one frame.

    :param tmp_path: Temporary directory.
    """
    # pandas 是可选依赖：没装 extras 时这条用例跳过，而不是让整棵树变红
    pytest.importorskip("pandas")
    # 流式取数一次一页，分析通常要整段
    combined = frames([_batch(), _batch()])

    assert len(combined) == 4


def test_frames_of_nothing_is_an_empty_frame() -> None:
    """
    Verify no pages yields an empty frame instead of an error.
    """
    # pandas 是可选依赖：没装 extras 时这条用例跳过，而不是让整棵树变红
    pytest.importorskip("pandas")
    # 休市日返回空批次是正常结果，不是错误
    assert len(frames([])) == 0


def test_frame_export_explains_a_missing_pandas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify a missing pandas becomes a structured error.

    :param monkeypatch: Fixture used to patch interpreter state.
    """
    # 让 import 失败，模拟没装 extras 的环境
    monkeypatch.setitem(__import__("sys").modules, "pandas", None)

    with pytest.raises(Exception) as caught:
        to_frame(_batch())

    assert caught.value.stage.value == "export"


def test_tool_spec_exposes_required_parameters() -> None:
    """
    Verify the JSON Schema input lists required parameters.
    """
    # 宿主靠 required 判断哪些参数必须由用户提供
    spec = tool_spec(SPEC)

    assert spec["name"] == "equity_daily"
    assert spec["inputSchema"]["required"] == ["symbol"]
    assert spec["inputSchema"]["properties"]["start"]["format"] == "date"


def test_tool_spec_marks_read_only_datasets() -> None:
    """
    Verify write capability is declared as an annotation.
    """
    # 会改状态的工具需要宿主额外确认，标注不能靠猜
    assert tool_spec(SPEC)["annotations"]["readOnlyHint"] is True

    writable = DatasetSpec(
        name="equity.ingest",
        kind=Kind.TABLE,
        output=SCHEMA,
        write=WriteSpec(mode=WriteMode.APPEND),
    )

    assert tool_spec(writable)["annotations"]["readOnlyHint"] is False


def test_tool_specs_keep_declaration_order() -> None:
    """
    Verify several datasets are described in declaration order.
    """
    # 顺序稳定，人工比对目录与工具列表时才不需要排序
    names = [spec["name"] for spec in tool_specs((SPEC, SPEC))]

    assert names == ["equity_daily", "equity_daily"]


def test_coerce_json_params_parses_iso_dates_and_datetimes() -> None:
    """
    Verify JSON boundary coercion converts declared ISO dates and datetimes.
    """
    # CLI 与 MCP 只能传 JSON 字符串；边界函数按声明转为 Python 对象且拒绝无时区时间
    spec = DatasetSpec(
        name="equity.window",
        kind=Kind.SERIES,
        output=SCHEMA,
        params=(
            ParamSpec(name="day", type=FieldType.DATE),
            ParamSpec(name="since", type=FieldType.DATETIME),
            ParamSpec(name="symbol", type=FieldType.STRING),
        ),
    )

    coerced = coerce_json_params(
        spec,
        {
            "day": "2026-12-16",
            "since": "2026-12-16T09:30:00+00:00",
            "symbol": "AAA",
        },
    )

    assert coerced["day"] == date(2026, 12, 16)
    assert coerced["since"] == datetime(2026, 12, 16, 9, 30, tzinfo=UTC)
    assert coerced["symbol"] == "AAA"

    with pytest.raises(ParamError, match="ISO date"):
        coerce_json_params(spec, {"day": "not-a-date"})
    with pytest.raises(ParamError, match="timezone-aware"):
        coerce_json_params(spec, {"since": "2026-12-16T09:30:00"})


def test_frames_rejects_mismatched_schemas_and_keeps_empty_columns() -> None:
    """
    Verify ``frames`` refuses schema drift and preserves columns on empty pages.
    """
    pytest.importorskip("pandas")
    empty_frame = frames([_batch(rows=()), _batch(rows=())])
    assert list(empty_frame.columns) == ["symbol", "close", "ts"]
    assert len(empty_frame) == 0

    other_schema = Schema(fields=(Field(name="symbol", type=FieldType.STRING),))
    other_batch = RecordBatch(
        schema=other_schema,
        rows=(Record(values=("AAA",)),),
        provenance=_batch().provenance,
    )
    with pytest.raises(ExportError, match="does not match"):
        frames([_batch(), other_batch])


def _batch(rows: tuple[Record, ...] | None = None) -> RecordBatch:
    """
    Build a batch for export tests.

    :param rows: Records to carry, defaults to two rows.
    :return: Batch with valid provenance.
    """
    # 两行数据覆盖有值、无值与时间三种情况
    default = (
        Record(values=("AAA", 1.5, MOMENT)),
        Record(values=("BBB", None, MOMENT)),
    )
    return RecordBatch(
        schema=SCHEMA,
        rows=default if rows is None else rows,
        provenance=Provenance(
            source="fake",
            dataset="equity.daily",
            requested_at=MOMENT,
            duration_ms=1.0,
            physical_requests=1,
        ),
    )
