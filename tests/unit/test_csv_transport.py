################################################################################
# @Project: datainfra
# @File Path: tests/unit/test_csv_transport.py
# @Description: CSV file transport: rendering, header handling, atomic replace
#               and the refusals that keep a write from corrupting a file.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-14
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from datetime import UTC, date, datetime
from pathlib import Path

# Third-Party Libraries
import pytest

# Local Modules
from datainfra import (
    CapabilityError,
    SpecError,
    TransportRequest,
    TransportResponse,
)
from datainfra.contract.write import COLUMNAR_COLUMNS_KEY, COLUMNAR_ROWS_KEY
from datainfra.transport import CsvTransport

################################################################################
# Module Constants
################################################################################
COLUMNS: tuple[str, ...] = ("symbol", "ts", "close")


################################################################################
# Module Functions
################################################################################
def _write_request(
    *columns: str,
    rows: list[list[object]],
    locator: str = "bars.csv",
    mode: str = "append",
) -> TransportRequest:
    """
    Build a write request shaped like the one the kernel sends.

    :param columns: Header columns.
    :param rows: Value rows.
    :param locator: Path relative to the transport root.
    :param mode: Write mode the kernel derived from the declaration.
    :return: Request carrying a columnar payload.
    """
    # 载荷形状必须与 TableRows 一致，否则测的不是真实接线
    body = {COLUMNAR_COLUMNS_KEY: list(columns), COLUMNAR_ROWS_KEY: rows}
    return TransportRequest(dataset="file.bars", locator=locator, body=body, mode=mode)


def test_append_writes_header_and_rows(tmp_path: Path) -> None:
    """
    Verify a first append creates the file with a header.

    :param tmp_path: Temporary directory.
    """
    # 新建文件时必须写表头，否则读侧拿不到列名
    transport = CsvTransport(tmp_path)
    request = _write_request(*COLUMNS, rows=[["AAPL", "2026-12-01", 100.5]])

    response = transport.send(request)

    assert (tmp_path / "bars.csv").read_text(encoding="utf-8") == (
        "symbol,ts,close\nAAPL,2026-12-01,100.5\n"
    )
    assert response.payload["rows_written"] == 1


def test_second_append_does_not_repeat_the_header(tmp_path: Path) -> None:
    """
    Verify the header appears exactly once across appends.

    :param tmp_path: Temporary directory.
    """
    # 表头重复会让第二次读取把 "symbol" 当成一行数据
    (tmp_path / "bars.csv").write_text("symbol,ts,close\nAAA,2026-12-01,1.0\n", "utf-8")
    transport = CsvTransport(tmp_path)

    transport.send(_write_request(*COLUMNS, rows=[["BBB", "2026-12-01", 2.0]]))

    text = (tmp_path / "bars.csv").read_text(encoding="utf-8")
    assert text.count("symbol,ts,close") == 1
    assert text.endswith("BBB,2026-12-01,2.0\n")


def test_append_to_empty_file_writes_the_header(tmp_path: Path) -> None:
    """
    Verify a zero-byte file still gets a header.

    :param tmp_path: Temporary directory.
    """
    # 空文件存在但没内容：不写表头就会得到一张无列名的表
    (tmp_path / "bars.csv").write_text("", "utf-8")
    transport = CsvTransport(tmp_path)

    transport.send(_write_request(*COLUMNS, rows=[["AAA", "2026-12-01", 1.0]]))

    assert (
        (tmp_path / "bars.csv")
        .read_text(encoding="utf-8")
        .startswith("symbol,ts,close\n")
    )


def test_replace_drops_previous_content(tmp_path: Path) -> None:
    """
    Verify replace rewrites the file instead of appending to it.

    :param tmp_path: Temporary directory.
    """
    # 快照语义：同一份数据重放两次，结果必须一致
    (tmp_path / "bars.csv").write_text("symbol,ts,close\nOLD,2026-01-01,9.9\n", "utf-8")
    transport = CsvTransport(tmp_path)
    request = _write_request(
        *COLUMNS, rows=[["NEW", "2026-12-01", 1.0]], mode="replace"
    )

    transport.send(request)
    transport.send(request)

    assert (tmp_path / "bars.csv").read_text(encoding="utf-8") == (
        "symbol,ts,close\nNEW,2026-12-01,1.0\n"
    )


def test_values_are_rendered_for_round_trip(tmp_path: Path) -> None:
    """
    Verify None, dates and booleans survive a read-back.

    :param tmp_path: Temporary directory.
    """
    # 空值写成 "None" 会让读侧得到字符串 "None" 而不是缺失
    transport = CsvTransport(tmp_path)
    request = _write_request(
        "symbol",
        "ts",
        "close",
        rows=[
            [
                "AAPL",
                datetime(2026, 12, 1, 9, 30, tzinfo=UTC),
                None,
            ],
            ["MSFT", date(2026, 12, 1), True],
        ],
    )

    transport.send(request)

    lines = (tmp_path / "bars.csv").read_text(encoding="utf-8").splitlines()
    assert lines[1] == "AAPL,2026-12-01T09:30:00+00:00,"
    assert lines[2] == "MSFT,2026-12-01,true"


def test_commas_and_quotes_are_escaped(tmp_path: Path) -> None:
    """
    Verify the csv module handles quoting instead of naive joining.

    :param tmp_path: Temporary directory.
    """
    # 手写 join 会在第一个带逗号的标题上把列数写错
    transport = CsvTransport(tmp_path)
    request = _write_request(
        "symbol", "ts", "close", rows=[['A,"B"', "2026-12-01", 1.0]]
    )

    transport.send(request)

    line = (tmp_path / "bars.csv").read_text(encoding="utf-8").splitlines()[1]
    assert line.startswith('"A,""B"""')


def test_replace_leaves_no_temporary_file(tmp_path: Path) -> None:
    """
    Verify the atomic swap cleans up its staging file.

    :param tmp_path: Temporary directory.
    """
    # 残留 .tmp 文件会让下一次「目录里有什么」的判断出错
    transport = CsvTransport(tmp_path)
    transport.send(
        _write_request(*COLUMNS, rows=[["AAA", "2026-12-01", 1.0]], mode="replace")
    )

    assert [item.name for item in tmp_path.iterdir()] == ["bars.csv"]


def test_unsupported_mode_is_refused(tmp_path: Path) -> None:
    """
    Verify file writes reject modes a file cannot express.

    :param tmp_path: Temporary directory.
    """
    # upsert 需要主键索引，文件没有；静默当成 append 会产生重复行
    transport = CsvTransport(tmp_path)

    with pytest.raises(CapabilityError):
        transport.send(
            _write_request(*COLUMNS, rows=[["AAA", "2026-12-01", 1.0]], mode="upsert")
        )


def test_non_columnar_payload_is_refused(tmp_path: Path) -> None:
    """
    Verify a payload from the wrong encoder fails before touching the disk.

    :param tmp_path: Temporary directory.
    """
    # 接错编码器是接线错误，应该在写盘前炸掉
    transport = CsvTransport(tmp_path)
    request = TransportRequest(
        dataset="file.bars", locator="bars.csv", body=[{"symbol": "AAA"}], mode="append"
    )

    with pytest.raises(SpecError):
        transport.send(request)


def test_row_width_must_match_the_header(tmp_path: Path) -> None:
    """
    Verify a short row is refused rather than written misaligned.

    :param tmp_path: Temporary directory.
    """
    # 宽度不符会写出一张错位的表，比直接失败难查得多
    transport = CsvTransport(tmp_path)

    with pytest.raises(SpecError):
        transport.send(_write_request(*COLUMNS, rows=[["AAA", "2026-12-01"]]))


def test_escape_above_root_is_refused(tmp_path: Path) -> None:
    """
    Verify writes cannot leave the root either.

    :param tmp_path: Temporary directory.
    """
    # 写路径与读路径共用同一套路径校验，逃逸必须同样被拒
    (tmp_path / "inside").mkdir()
    transport = CsvTransport(tmp_path / "inside")

    with pytest.raises(Exception, match="escapes the root"):
        transport.send(
            _write_request(
                *COLUMNS, rows=[["AAA", "2026-12-01", 1.0]], locator="../x.csv"
            )
        )


def test_missing_directory_is_refused(tmp_path: Path) -> None:
    """
    Verify a typo in the locator does not silently create directories.

    :param tmp_path: Temporary directory.
    """
    # 静默建目录会让拼错的路径也「成功」，问题推迟到读的时候才出现
    transport = CsvTransport(tmp_path)

    with pytest.raises(Exception, match="does not exist"):
        transport.send(
            _write_request(
                *COLUMNS, rows=[["AAA", "2026-12-01", 1.0]], locator="nested/bars.csv"
            )
        )


def test_read_still_returns_raw_text(tmp_path: Path) -> None:
    """
    Verify the same transport keeps serving the read path.

    :param tmp_path: Temporary directory.
    """
    # 读写共用一个传输是这套设计的关键，读侧行为不能因为加了写而变
    (tmp_path / "bars.csv").write_text("symbol,ts,close\nAAA,2026-12-01,1.0\n", "utf-8")
    transport = CsvTransport(tmp_path)

    response = transport.send(TransportRequest(dataset="file.bars", locator="bars.csv"))

    assert isinstance(response, TransportResponse)
    assert response.payload.startswith("symbol,ts,close")


def test_formula_guard_is_off_by_default(tmp_path: Path) -> None:
    """
    Verify the default keeps the bytes as given.

    :param tmp_path: Temporary directory.
    """
    # 默认不改数据：机器往返与「写什么读什么」是更高的优先级
    transport = CsvTransport(tmp_path)
    transport.send(_write_request(*COLUMNS, rows=[["=1+1", "2026-12-01", 1.0]]))

    assert (tmp_path / "bars.csv").read_text(encoding="utf-8").splitlines()[1] == (
        "=1+1,2026-12-01,1.0"
    )


def test_formula_guard_neutralises_dangerous_leading_characters(
    tmp_path: Path,
) -> None:
    """
    Verify the opt-in guard prefixes cells a spreadsheet would execute.

    :param tmp_path: Temporary directory.
    """
    # CSV injection：= + - @ 开头的单元格会被表格软件当公式执行
    transport = CsvTransport(tmp_path, formula_guard=True)
    transport.send(
        _write_request(
            *COLUMNS,
            rows=[
                ["=1+1", "2026-12-01", 1.0],
                ["-2+3", "2026-12-01", 2.0],
                ["@SUM(A1)", "2026-12-01", 3.0],
            ],
        )
    )

    lines = (tmp_path / "bars.csv").read_text(encoding="utf-8").splitlines()
    assert lines[1].startswith("'=1+1,")
    assert lines[2].startswith("'-2+3,")
    assert lines[3].startswith("'@SUM(A1),")


def test_formula_guard_leaves_numbers_and_plain_text_alone(tmp_path: Path) -> None:
    """
    Verify the guard only touches cells that start with a formula character.

    :param tmp_path: Temporary directory.
    """
    # 数值与普通文本不该被加前缀，否则读回去的数据全变了
    transport = CsvTransport(tmp_path, formula_guard=True)
    transport.send(_write_request(*COLUMNS, rows=[["AAA", "2026-12-01", -1.5]]))

    assert (tmp_path / "bars.csv").read_text(encoding="utf-8").splitlines()[1] == (
        "AAA,2026-12-01,-1.5"
    )


def test_append_inserts_newline_when_existing_file_lacks_one(tmp_path: Path) -> None:
    """
    Verify appending to a file without a trailing newline does not glue rows.

    :param tmp_path: Temporary directory.
    """
    # 手工编辑过的 CSV 常缺末尾换行，追加前必须先补换行，否则两行会黏在一起
    (tmp_path / "bars.csv").write_text("symbol,ts,close\nAAA,2026-12-01,1.0", "utf-8")
    transport = CsvTransport(tmp_path)

    transport.send(_write_request(*COLUMNS, rows=[["BBB", "2026-12-01", 2.0]]))

    lines = (tmp_path / "bars.csv").read_text(encoding="utf-8").splitlines()
    assert lines == [
        "symbol,ts,close",
        "AAA,2026-12-01,1.0",
        "BBB,2026-12-01,2.0",
    ]


def test_json_cell_values_are_rendered_as_valid_json(tmp_path: Path) -> None:
    """
    Verify nested dict/list cells render as JSON rather than Python repr.

    :param tmp_path: Temporary directory.
    """
    # 嵌套字典按标准 JSON 落盘，读侧 CsvReader 的 json.loads 才能往返还原
    transport = CsvTransport(tmp_path)
    transport.send(_write_request("symbol", "meta", rows=[["AAA", {"k": [1, 2]}]]))

    text = (tmp_path / "bars.csv").read_text(encoding="utf-8")
    assert '"{""k"": [1, 2]}"' in text


def test_replace_cleans_up_temp_file_on_swap_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Verify a failed atomic swap removes its temporary staging file.

    :param tmp_path: Temporary directory.
    :param monkeypatch: Fixture used to simulate a failing ``os.replace``.
    """

    # os.replace 失败（如 Windows 文件被占用）时不能留下孤儿 .tmp 文件
    def fail_replace(src: object, dst: object) -> None:
        raise OSError("locked")

    monkeypatch.setattr("datainfra.transport.csv.os.replace", fail_replace)
    transport = CsvTransport(tmp_path)

    with pytest.raises(Exception, match="cannot replace"):
        transport.send(
            _write_request(*COLUMNS, rows=[["AAA", "2026-12-01", 1.0]], mode="replace")
        )

    assert list(tmp_path.iterdir()) == []
