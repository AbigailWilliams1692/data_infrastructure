################################################################################
# @Project: datainfra
# @File Path: tests/integration/test_csv_write.py
# @Description: Integration test for the CSV write pipeline: rows validated by
#               the kernel, encoded, appended by the transport, read back by the
#               same source.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-14
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

# Third-Party Libraries
import pytest

# Local Modules
from datainfra import DatasetSpec, Field, FieldType, Schema
from datainfra.contract.dataset import Kind
from datainfra.contract.write import WriteMode, WriteSpec
from datainfra.sources import CsvFileSource, SqliteSource

################################################################################
# Module Constants
################################################################################
CSV_TEXT = (
    "symbol,ts,open,high,low,close,volume\n"
    "AAA,2026-12-01T09:30:00+00:00,1.0,1.2,0.9,1.1,1000\n"
)

# 整体替换的数据集：只用于证明 replace 会清空旧内容
SNAPSHOT_SCHEMA = Schema(
    fields=(
        Field(name="symbol", type=FieldType.STRING, nullable=False),
        Field(name="ts", type=FieldType.DATETIME, nullable=False),
        Field(name="close", type=FieldType.FLOAT),
    )
)

SNAPSHOT = DatasetSpec(
    name="file.snapshot",
    kind=Kind.SERIES,
    output=SNAPSHOT_SCHEMA,
    locator="snapshot.csv",
    write=WriteSpec(mode=WriteMode.REPLACE, max_batch_rows=100),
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
    # 固定输入让追加之后的断言可以写确切行数
    (tmp_path / "bars.csv").write_text(CSV_TEXT, encoding="utf-8")
    return tmp_path


def test_append_then_read_back(csv_root: Path) -> None:
    """
    Verify rows written through the kernel are readable by the same source.

    :param csv_root: Directory holding the sample CSV.
    """
    # 写进去读不回来就只是把数据加密了：往返一致才算闭环
    source = CsvFileSource(csv_root)
    before = source.fetch("file.bars").row_count

    receipt = source.write(
        "file.bars",
        [
            {
                "symbol": "BBB",
                "ts": datetime(2026, 12, 1, 9, 31, tzinfo=UTC),
                "open": 2.0,
                "high": 2.2,
                "low": 1.9,
                "close": 2.1,
                "volume": 800,
            }
        ],
    )

    after = source.fetch("file.bars")
    assert receipt.rows_written == 1
    assert receipt.batches == 1
    assert after.row_count == before + 1

    # 类型必须经过写盘仍然成立：读侧的转换与写侧的渲染是一对
    written = after.rows[-1].values
    assert written[0] == "BBB"
    assert written[1] == datetime(2026, 12, 1, 9, 31, tzinfo=UTC)
    assert written[5] == pytest.approx(2.1)
    assert written[6] == 800


def test_append_is_not_deduplicated(csv_root: Path) -> None:
    """
    Verify a second write appends again instead of overwriting.

    :param csv_root: Directory holding the sample CSV.
    """
    # APPEND 的语义就是「再来一遍就是两遍」，去重是 upsert 的事
    source = CsvFileSource(csv_root)
    row = {
        "symbol": "CCC",
        "ts": datetime(2026, 12, 1, 9, 32, tzinfo=UTC),
        "open": 3.0,
        "high": 3.1,
        "low": 2.9,
        "close": 3.0,
        "volume": 10,
    }

    source.write("file.bars", [row])
    source.write("file.bars", [row])

    assert source.fetch("file.bars").row_count == 3


def test_append_write_reports_no_retry_layer(csv_root: Path) -> None:
    """
    Verify an append write is not silently retried.

    :param csv_root: Directory holding the sample CSV.
    """
    # 重放会把同一批行写两次，因此内核在这种情况下不提供重试能力
    receipt = CsvFileSource(csv_root).write(
        "file.bars",
        [
            {
                "symbol": "DDD",
                "ts": datetime(2026, 12, 1, 9, 33, tzinfo=UTC),
                "open": 4.0,
                "high": 4.1,
                "low": 3.9,
                "close": 4.0,
                "volume": 20,
            }
        ],
    )

    assert receipt.provenance.retry_owner == "none"
    assert receipt.provenance.retries == 0


def test_replace_dataset_rewrites_the_file(tmp_path: Path) -> None:
    """
    Verify a REPLACE dataset converges instead of growing.

    :param tmp_path: Temporary directory.
    """
    # 快照语义：同一份数据写两次，文件内容必须完全相同
    source = CsvFileSource(tmp_path, datasets=(SNAPSHOT,))
    rows = [{"symbol": "AAA", "ts": datetime(2026, 12, 1, tzinfo=UTC), "close": 1.5}]

    source.write("file.snapshot", rows)
    first = (tmp_path / "snapshot.csv").read_text(encoding="utf-8")
    source.write("file.snapshot", rows)

    assert (tmp_path / "snapshot.csv").read_text(encoding="utf-8") == first
    assert first.count("AAA") == 1


def test_batches_are_split_by_the_declaration(csv_root: Path) -> None:
    """
    Verify the kernel splits a large input using ``max_batch_rows``.

    :param csv_root: Directory holding the sample CSV.
    """
    # 切批是内核的机械工作，源不该自己数行
    rows = [
        {
            "symbol": f"S{index}",
            "ts": datetime(2026, 12, 1, tzinfo=UTC),
            "open": 1.0,
            "high": 1.0,
            "low": 1.0,
            "close": 1.0,
            "volume": index,
        }
        for index in range(1200)
    ]

    receipt = CsvFileSource(csv_root).write("file.bars", rows)

    assert receipt.batches == 3
    assert receipt.rows_written == 1200
    assert receipt.provenance.physical_requests == 3


def test_sqlite_rows_land_in_a_csv_file(tmp_path: Path) -> None:
    """
    Verify a batch can move from one source to another through the same kernel.

    :param tmp_path: Temporary directory.
    """
    # 「取数 → 落本地文件」是最常见的组合，两个源必须共用一条写管道
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.execute(
            "CREATE TABLE Track "
            "(TrackId INTEGER, Name TEXT, AlbumId INTEGER, UnitPrice REAL)"
        )
        connection.executemany(
            "INSERT INTO Track VALUES (?,?,?,?)",
            [(1, "one", 1, 0.99), (2, "two", 1, 1.29)],
        )
        sqlite_source = SqliteSource(connection)
        batch = sqlite_source.fetch("chinook.tracks")

    csv_source = CsvFileSource(tmp_path, datasets=(SNAPSHOT,))
    rows = [
        {
            "symbol": row.values[1],
            "ts": datetime(2026, 12, 1, tzinfo=UTC),
            "close": row.values[3],
        }
        for row in batch.rows
    ]
    csv_source.write("file.snapshot", rows)

    reloaded = csv_source.fetch("file.snapshot")
    assert [row.values[0] for row in reloaded.rows] == ["one", "two"]
    assert reloaded.rows[0].values[2] == pytest.approx(0.99)


def test_write_to_a_read_only_dataset_is_refused(csv_root: Path) -> None:
    """
    Verify a dataset without a write spec rejects writes before any I/O.

    :param csv_root: Directory holding the sample CSV.
    """
    # 只读数据集必须明确拒绝，而不是走到传输层才发现没地方写
    source = CsvFileSource(csv_root)
    readonly = DatasetSpec(
        name="file.readonly",
        kind=Kind.SERIES,
        output=SNAPSHOT_SCHEMA,
        locator="bars.csv",
    )
    source_with_readonly = CsvFileSource(csv_root, datasets=(readonly,))

    with pytest.raises(Exception, match="does not declare support"):
        source_with_readonly.write(
            "file.readonly",
            [{"symbol": "X", "ts": datetime(2026, 12, 1, tzinfo=UTC), "close": 1.0}],
        )
    # 与只读源对照：同一个根目录下，声明了 write 的数据集可以写
    assert source.catalog().get("file.bars").write is not None
