################################################################################
# @Project: datainfra
# @File Path: src/datainfra/contract/write.py
# @Description: Types for the write pipeline: how a dataset accepts records,
#               and what a caller learns after handing them over.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import enum
from dataclasses import dataclass, field
from typing import Any

# Local Modules
from datainfra.contract.errors import SpecError
from datainfra.contract.provenance import Provenance

################################################################################
# Module Constants
################################################################################
# 一次写入最多携带的行数，按批切分由内核机械完成，源不参与
DEFAULT_MAX_BATCH_ROWS: int = 500

# 列式载荷的键名：编码器生产、传输消费，两端共用同一对常量。
# 放在契约里而不是编码器里，是因为传输不允许 import 编码器（依赖矩阵）。
COLUMNAR_COLUMNS_KEY: str = "columns"
COLUMNAR_ROWS_KEY: str = "rows"


################################################################################
# Module Classes
################################################################################
class WriteMode(enum.StrEnum):
    """
    How a dataset accepts records, which decides whether a retry is safe.

    The mode is a declaration on the dataset, not a per-call argument: a source
    that supports one mode cannot be asked to behave like another, and the
    retry policy has to read the mode before repeating a request (ADR-0011).

    :cvar APPEND: Add rows; repeating a request inserts them twice.
    :cvar UPSERT: Insert or update by key; repeating is harmless.
    :cvar REPLACE: Replace a range wholesale; repeating converges.
    :cvar INSERT_ONLY: Fail on conflict instead of updating.
    """

    APPEND = "append"
    UPSERT = "upsert"
    REPLACE = "replace"
    INSERT_ONLY = "insert_only"

    @property
    def idempotent(self) -> bool:
        """
        Report whether repeating the same write is harmless.

        :return: ``True`` for every mode except ``APPEND``.
        """
        # 只有纯追加会在重放时产生重复行，其余三种按语义收敛
        return self is not WriteMode.APPEND


@dataclass(frozen=True, slots=True)
class WriteSpec:
    """
    What a dataset accepts on the way back.

    A dataset without a ``WriteSpec`` is read-only, and ``write()`` on it fails
    with :class:`CapabilityError`. Declaring one is therefore a deliberate
    statement, not an accident of implementation.

    :param mode: Write semantics, which decide retry safety.
    :param max_batch_rows: Rows per request; the kernel splits larger inputs.
    :param key_fields: Columns identifying a row for upsert, empty otherwise.
    :param method: Method used by transports that speak HTTP, e.g. ``POST``.
    :param description: Human readable note, exported as tool help.
    :raises SpecError: If the batch size is not positive, the method is empty,
        or upsert names no key.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    mode: WriteMode
    max_batch_rows: int = DEFAULT_MAX_BATCH_ROWS
    key_fields: tuple[str, ...] = ()
    method: str = "POST"
    description: str = ""

    def __post_init__(self) -> None:
        """
        Reject declarations the kernel cannot honour.

        :raises SpecError: If the batch size is not positive, the method is
            empty, or upsert names no key.
        """
        # 批大小为 0 会让内核切出无限个空批次
        if self.max_batch_rows < 1:
            raise SpecError(f"max_batch_rows must be >= 1, got {self.max_batch_rows}")

        # 空方法名会让 HTTP 传输回落到自己的读方法，写请求变成 GET
        if not self.method:
            raise SpecError("write method must not be empty")

        # upsert 没有主键就无法判断「更新哪一行」，只能退化成盲目插入
        if self.mode is WriteMode.UPSERT and not self.key_fields:
            raise SpecError("upsert requires at least one key field")

    ############################################################################
    # Utility Methods
    ############################################################################
    def batches_for(self, row_count: int) -> int:
        """
        Return how many requests a given input splits into.

        :param row_count: Rows the caller supplied.
        :return: Number of batches, ``0`` for an empty input.
        :raises SpecError: If ``row_count`` is negative.
        """
        # 负数说明调用方算错了，静默返回 0 会让问题漂到别处
        if row_count < 0:
            raise SpecError(f"row_count must be >= 0, got {row_count}")
        if row_count == 0:
            return 0
        return (row_count + self.max_batch_rows - 1) // self.max_batch_rows


@dataclass(frozen=True, slots=True)
class WriteReceipt:
    """
    What one ``write()`` call actually did.

    Returned on success, and attached to :class:`PartialWriteError` on failure:
    a caller must be able to tell how much of the input already landed, which
    is why a write never fails silently (ADR-0011).

    :param dataset: Dataset that accepted the rows.
    :param mode: Mode the rows were written with.
    :param batches: Requests sent, at least one for a non-empty input.
    :param rows_written: Rows handed to the transport in successful batches.
    :param payload: Last server response body, kept raw for diagnostics: a
        mapping for in-process transports, text for HTTP. The library does not
        parse it, so nothing is invented about what the server accepted.
    :param provenance: Where the write went and what it cost.
    :raises SpecError: If the counters are negative.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    dataset: str
    mode: WriteMode
    batches: int
    rows_written: int
    provenance: Provenance
    payload: Any = field(default_factory=dict)

    def __post_init__(self) -> None:
        """
        Reject receipts whose counters cannot be true.

        :raises SpecError: If a counter is negative.
        """
        # 计数为负说明统计逻辑有 bug，越早炸越好
        if self.batches < 0:
            raise SpecError(f"batches must be >= 0, got {self.batches}")
        if self.rows_written < 0:
            raise SpecError(f"rows_written must be >= 0, got {self.rows_written}")

    ############################################################################
    # Utility Methods
    ############################################################################
    def as_dict(self) -> dict[str, Any]:
        """
        Serialize the receipt for logs and agent output.

        :return: JSON-serializable mapping with a stable key set.
        """
        # 键集合稳定，日志管道与工具描述都依赖它
        return {
            "dataset": self.dataset,
            "mode": self.mode.value,
            "batches": self.batches,
            "rows_written": self.rows_written,
            "payload": self.payload,
            "provenance": self.provenance.as_dict(),
        }
