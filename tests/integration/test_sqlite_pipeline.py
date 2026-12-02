################################################################################
# @Project: datainfra
# @File Path: tests/integration/test_sqlite_pipeline.py
# @Description: Integration test for the round trip through SQLite: create a
#               table, write rows through the kernel, read them back, export.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import sqlite3
from pathlib import Path

# Third-Party Libraries
import pytest

# Local Modules
from datainfra import PartialWriteError, WriteMode
from datainfra.export import to_records
from datainfra.sources import SqliteSource
from datainfra.sources.sqlite import TRACK_SCHEMA

################################################################################
# Module Constants
################################################################################
# 三行初始数据，列名用 Chinook 的 CamelCase，验证映射是双向的
SEED_ROWS = ((1, "t1", 1, 0.99), (2, "t2", 1, 0.99), (3, "t3", 2, 1.29))


################################################################################
# Module Functions
################################################################################
@pytest.fixture()
def connection(tmp_path: Path) -> sqlite3.Connection:
    """
    Build a file backed SQLite database with the Chinook Track table.

    :param tmp_path: Pytest supplied temporary directory.
    :return: Open connection, closed by the fixture.
    """
    # 用文件而不是 :memory:，让提交行为与真实部署一致
    conn = sqlite3.connect(tmp_path / "chinook.db")
    conn.execute(
        "CREATE TABLE Track (TrackId INTEGER, Name TEXT, AlbumId INTEGER, "
        "UnitPrice REAL)"
    )
    conn.executemany("INSERT INTO Track VALUES (?, ?, ?, ?)", SEED_ROWS)
    conn.commit()
    yield conn
    conn.close()


def test_write_then_read_round_trip(connection: sqlite3.Connection) -> None:
    """
    Verify written rows come back through the read path.

    :param connection: Open SQLite connection.
    """
    # 写入与读取共用同一份声明，映射方向相反，正确性靠往返验证
    source = SqliteSource(connection)

    receipt = source.write(
        "chinook.tracks",
        [
            {"track_id": 10, "name": "new-a", "album_id": 3, "unit_price": 1.29},
            {"track_id": 11, "name": "new-b", "album_id": 3, "unit_price": 1.29},
        ],
    )
    batch = source.fetch("chinook.tracks")

    assert receipt.mode is WriteMode.APPEND
    assert receipt.rows_written == 2
    assert batch.row_count == 5
    assert [record["name"] for record in to_records(batch)][-2:] == ["new-a", "new-b"]


def test_write_respects_the_declared_schema(connection: sqlite3.Connection) -> None:
    """
    Verify the round trip preserves declared column names and order.

    :param connection: Open SQLite connection.
    """
    # 表里叫 TrackId，声明里叫 track_id；两边都不能泄漏到对方那一侧
    source = SqliteSource(connection)

    source.write(
        "chinook.tracks",
        [{"track_id": 42, "name": "x", "album_id": 1, "unit_price": 0.5}],
    )
    batch = source.fetch("chinook.tracks")

    assert batch.schema.column_names == TRACK_SCHEMA.column_names
    assert batch.rows[-1].values[0] == 42


def test_write_splits_into_pages(connection: sqlite3.Connection) -> None:
    """
    Verify batching sends one insert per declared batch.

    :param connection: Open SQLite connection.
    """
    # 声明里 max_batch_rows=100，这里写 120 行必然切两批
    source = SqliteSource(connection)
    rows = [
        {"track_id": index, "name": f"n{index}", "album_id": 1, "unit_price": 0.99}
        for index in range(100, 220)
    ]

    receipt = source.write("chinook.tracks", rows)

    assert receipt.batches == 2
    assert receipt.rows_written == 120
    assert source.fetch("chinook.tracks").row_count == 123


def test_partial_write_reports_the_accepted_prefix(
    connection: sqlite3.Connection,
) -> None:
    """
    Verify a failure on the second batch still reports the first.

    :param connection: Open SQLite connection.
    """
    # 第二批的主键类型错误会被驱动拒绝，第一批已经落库
    source = SqliteSource(connection)
    rows = [
        {"track_id": index, "name": f"n{index}", "album_id": 1, "unit_price": 0.99}
        for index in range(100, 220)
    ]
    rows[-1]["name"] = object()

    with pytest.raises(PartialWriteError) as caught:
        source.write("chinook.tracks", rows)

    receipt = caught.value.receipt
    assert receipt.rows_written == 100
    assert receipt.batches == 1
    assert source.fetch("chinook.tracks").row_count == 103
