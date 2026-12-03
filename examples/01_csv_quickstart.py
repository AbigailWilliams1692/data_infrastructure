################################################################################
# @Project: datainfra
# @File Path: examples/01_csv_quickstart.py
# @Description: Quickstart: read a CSV file through the pipeline and hand the
#               rows to pandas. No network, no credentials.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

"""读取本地 CSV：最小的完整流程。

运行：python examples/01_csv_quickstart.py

它演示五件事：
1. 构造一个源不需要网络，也不需要凭据；
2. `catalog()` 能问出这个源提供什么；
3. `fetch()` 拿到的是带 schema 与出处的批次，不是裸字典；
4. 同一批数据可以直接变成 DataFrame（`batch.to_dataframe()`）；
5. 同一个源也能 `write()` 回去——CSV 不只是只读的。
"""

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path

# Local Modules
from datainfra.sources import CsvFileSource

################################################################################
# Module Constants
################################################################################
# 数据文件与脚本同目录，从任意工作目录运行都能找到
DATA_DIR = Path(__file__).with_name("data")


def main() -> None:
    """
    跑通取数并打印前几行。
    """
    # 构造期零 IO：这里只是把根目录与解码器接起来
    source = CsvFileSource(DATA_DIR)

    # 目录是程序的第一个问题「你能给我什么」，答案是机器可读的
    for spec in source.catalog():
        columns = ", ".join(spec.output.column_names)
        print(f"dataset: {spec.name}  kind={spec.kind.value}")
        print(f"columns: {columns}")
        print(f"params : {[param.name for param in spec.params]}")

    # 取一次数：类型转换、schema 校验、出处记录都在这一行里完成
    batch = source.fetch("file.bars")
    print(f"\nrows={batch.row_count}  source={batch.provenance.source}")
    print(f"requested_at={batch.provenance.requested_at.isoformat()}")

    # 出处还告诉你这次取数花了多久、发了几次请求
    print(f"duration_ms={batch.provenance.duration_ms:.1f}")
    print(f"physical_requests={batch.provenance.physical_requests}")

    # 分析代码最常走这一步：附带类型的表。
    # to_dataframe 直接长在批次上，不必再 import 一个转换函数
    frame = batch.to_dataframe()
    print("\n", frame.to_string(index=False), sep="")

    # 按标的过滤是分析里最常见的动作，过滤之后再算一次均价
    aapl = frame[frame["symbol"] == "AAPL"]
    print(
        f"\nAAPL 均价: {aapl['close'].mean():.4f}  成交量合计: {aapl['volume'].sum()}"
    )

    demo_write()


def demo_write() -> None:
    """
    往 CSV 追加一行，再读回来验证。
    """
    # 复制到临时目录：示例不该改动仓库里的数据文件
    with tempfile.TemporaryDirectory() as scratch:
        target = Path(scratch) / "bars.csv"
        shutil.copy(DATA_DIR / "bars.csv", target)
        source = CsvFileSource(scratch)

        before = source.fetch("file.bars").row_count

        # 校验、切批、编码、写盘都在这一行里；行数超限会自动分批
        receipt = source.write(
            "file.bars",
            [
                {
                    "symbol": "MSFT",
                    "ts": datetime(2026, 12, 1, 9, 30, tzinfo=UTC),
                    "open": 420.1,
                    "high": 421.0,
                    "low": 419.9,
                    "close": 420.5,
                    "volume": 2_100_000,
                }
            ],
        )

        after = source.fetch("file.bars")
        print("\n--- 写回同一份 CSV ---")
        print(
            f"写入 {receipt.rows_written} 行，{receipt.batches} 批，模式 {receipt.mode}"
        )
        print(f"行数 {before} -> {after.row_count}")

        # 追加时不重复写表头：整份文件里列名只出现一次。
        # 示例数据带 BOM，所以按 utf-8-sig 读，否则第一个列名会带一个不可见字符
        text = target.read_text(encoding="utf-8-sig")
        print(f"表头出现次数 {text.count('symbol,ts,open,high,low,close,volume')}")
        print(f"最后一行 {after.rows[-1].values}")


if __name__ == "__main__":
    main()
