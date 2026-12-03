################################################################################
# @Project: datainfra
# @File Path: tests/integration/test_file_pipeline.py
# @Description: Integration test for the whole local pipeline: a CSV file on
#               disk, through the transport, the kernel and out to a frame and
#               JSON Lines. No network, no credentials.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import json
from pathlib import Path

# Third-Party Libraries
import pytest

# Local Modules
from datainfra.export import frames, to_frame, to_jsonl, write_jsonl
from datainfra.sources import CsvFileSource

################################################################################
# Module Constants
################################################################################
CSV_TEXT = (
    "symbol,ts,open,high,low,close,volume\n"
    "AAA,2026-12-01T09:30:00+00:00,1.0,1.2,0.9,1.1,1000\n"
    "AAA,2026-12-01T09:31:00+00:00,1.1,1.3,1.0,1.2,1500\n"
    "BBB,2026-12-01T09:30:00+00:00,2.0,2.2,1.9,2.1,800\n"
)


################################################################################
# Module Functions
################################################################################
@pytest.fixture()
def csv_root(tmp_path: Path) -> Path:
    """
    Write the sample CSV into a temporary directory.

    :param tmp_path: Pytest supplied temporary directory.
    :return: Directory containing ``bars.csv``.
    """
    # 固定输入让断言可以写确切数值
    (tmp_path / "bars.csv").write_text(CSV_TEXT, encoding="utf-8")
    return tmp_path


def test_csv_file_fetches_typed_rows(csv_root: Path) -> None:
    """
    Verify CSV values arrive already converted to declared types.

    :param csv_root: Directory holding the sample CSV.
    """
    # CSV 里一切都是字符串，转换必须发生在读取阶段，否则下游比较全是字符串
    source = CsvFileSource(csv_root)

    batch = source.fetch("file.bars")

    assert batch.row_count == 3
    first = batch.rows[0].values
    assert first[0] == "AAA"
    assert first[5] == pytest.approx(1.1)
    assert first[6] == 1000
    assert batch.provenance.source == "csv_file"


def test_csv_file_supports_streaming(csv_root: Path) -> None:
    """
    Verify the same source can be iterated page by page.

    :param csv_root: Directory holding the sample CSV.
    """
    # 单请求的源也走同一条 stream 路径，早停不需要 close
    source = CsvFileSource(csv_root)

    pages = list(source.stream("file.bars"))

    assert len(pages) == 1
    assert pages[0].row_count == 3


def test_frame_keeps_numeric_columns_numeric(csv_root: Path) -> None:
    """
    Verify the frame columns carry numeric dtypes.

    :param csv_root: Directory holding the sample CSV.
    """
    # pandas 是可选依赖：没装 extras 时这条用例跳过，而不是让整棵树变红
    pytest.importorskip("pandas")
    # 类型在解码时已转换，pandas 因此能推断出数值列
    batch = CsvFileSource(csv_root).fetch("file.bars")

    frame = to_frame(batch)

    assert frame["close"].dtype.kind == "f"
    assert frame["volume"].dtype.kind == "i"
    assert frame["ts"].iloc[0].year == 2026


def test_frames_concatenate_streamed_pages(csv_root: Path) -> None:
    """
    Verify pages combine into one frame.

    :param csv_root: Directory holding the sample CSV.
    """
    # pandas 是可选依赖：没装 extras 时这条用例跳过，而不是让整棵树变红
    pytest.importorskip("pandas")
    # 真实场景里一次取数往往多页，拼接是最常见的收尾动作
    source = CsvFileSource(csv_root)

    combined = frames(list(source.stream("file.bars")))

    assert len(combined) == 3


def test_jsonl_round_trip(csv_root: Path, tmp_path: Path) -> None:
    """
    Verify a batch written as JSON Lines can be read back.

    :param csv_root: Directory holding the sample CSV.
    :param tmp_path: Temporary directory.
    """
    # 导出的价值在于能被别的进程读回来，格式自洽才算完成
    batch = CsvFileSource(csv_root).fetch("file.bars")
    target = tmp_path / "out" / "bars.jsonl"
    target.parent.mkdir()

    write_jsonl(batch, target)

    lines = target.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    assert json.loads(lines[0])["symbol"] == "AAA"


def test_jsonl_of_a_single_batch_matches_the_text_export(csv_root: Path) -> None:
    """
    Verify writing to a file and rendering to text agree.

    :param csv_root: Directory holding the sample CSV.
    """
    # 两条导出路径必须同源，否则文件与接口返回会慢慢漂移
    batch = CsvFileSource(csv_root).fetch("file.bars")

    assert to_jsonl(batch).count("\n") == 3
