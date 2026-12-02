################################################################################
# @Project: datainfra
# @File Path: examples/02_sqlite_read_write.py
# @Description: Read and write through SQLite: the same pipeline in both
#               directions, with a receipt that says what landed.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

"""SQLite 读写往返：写入为什么需要回执。

运行：python examples/02_sqlite_read_write.py

它演示：
1. 数据集用一份声明描述输出，读与写共用同一份；
2. `write()` 自动按 `max_batch_rows` 切批，不需要调用方自己分页；
3. 回执告诉你写了几批、几行、发了几次请求；
4. 只读数据集调用 `write()` 会立刻报 `CapabilityError`，而不是发出坏请求。
"""

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import sqlite3
from dataclasses import replace

# Local Modules
from datainfra import CapabilityError
from datainfra.export import to_records
from datainfra.sources import BARS, CsvFileSource, SqliteSource


################################################################################
# Module Functions
################################################################################
def main() -> None:
    """
    建库、写入、读回，并演示只读数据集的拒绝行为。
    """
    # 内存库没有文件生命周期，脚本结束即消失，适合演示
    connection = sqlite3.connect(":memory:")
    connection.execute(
        "CREATE TABLE Track (TrackId INTEGER, Name TEXT, AlbumId INTEGER, "
        "UnitPrice REAL)"
    )

    # 连接由调用方持有，源不负责打开或关闭它
    source = SqliteSource(connection, page_size=2)

    # 写入：行可以是字典，字段名用声明里的名字（track_id，而不是 TrackId）
    rows = [
        {"track_id": 1, "name": "So What", "album_id": 1, "unit_price": 0.99},
        {
            "track_id": 2,
            "name": "Freddie Freeloader",
            "album_id": 1,
            "unit_price": 0.99,
        },
        {"track_id": 3, "name": "Blue in Green", "album_id": 1, "unit_price": 1.29},
    ]
    receipt = source.write("chinook.tracks", rows)

    print("写入回执")
    print(f"  dataset     : {receipt.dataset}")
    print(f"  mode        : {receipt.mode.value}")
    print(f"  batches     : {receipt.batches}")
    print(f"  rows_written: {receipt.rows_written}")
    print(f"  requests    : {receipt.provenance.physical_requests}")

    # 读回：同一份声明，映射方向相反
    batch = source.fetch("chinook.tracks")
    print(
        f"\n读回 {batch.row_count} 行（page_size=2，所以发了 "
        f"{batch.provenance.physical_requests} 次请求）"
    )
    for row in to_records(batch):
        print(f"  {row['track_id']:>2}  {row['name']:<20} {row['unit_price']}")

    # 只读数据集：声明里没有 write，写它会得到明确的能力错误。
    # 声明是不可变的，去掉写入能力只需派生一份，不必改源码
    frozen = replace(BARS, name="file.bars.readonly", write=None)
    read_only = CsvFileSource("examples/data", datasets=(frozen,))
    try:
        read_only.write(
            "file.bars.readonly", [{"symbol": "X", "ts": None, "open": 1.0}]
        )
    except CapabilityError as error:
        print(f"\n只读数据集拒绝写入: {error}")


if __name__ == "__main__":
    main()
