################################################################################
# @Project: datainfra
# @File Path: tests/unit/test_write_types.py
# @Description: Unit tests for the write contract: modes, batching rules,
#               receipts and the declarations that must be rejected early.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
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
    DatasetSpec,
    Field,
    FieldType,
    Kind,
    Provenance,
    Schema,
    SpecError,
    WriteMode,
    WriteReceipt,
    WriteSpec,
)


################################################################################
# Module Functions
################################################################################
def test_append_is_the_only_non_idempotent_mode() -> None:
    """
    Verify which modes make a retry safe.
    """
    # 只有纯追加会在重放时产生重复行，这是重试开关的唯一依据
    assert WriteMode.APPEND.idempotent is False
    assert WriteMode.UPSERT.idempotent is True
    assert WriteMode.REPLACE.idempotent is True
    assert WriteMode.INSERT_ONLY.idempotent is True


def test_write_spec_splits_into_ceil_batches() -> None:
    """
    Verify the batch count rounds up and stays zero for empty input.
    """
    # 100 行按 30 一批是 4 批；最后一批不是满批也要发
    spec = WriteSpec(mode=WriteMode.APPEND, max_batch_rows=30)

    assert [spec.batches_for(count) for count in (0, 1, 30, 31, 100)] == [0, 1, 1, 2, 4]


def test_write_spec_rejects_a_zero_batch_size() -> None:
    """
    Verify a batch size of zero is refused.
    """
    # 批大小为 0 会让内核切出无限个空批次，等于死循环
    with pytest.raises(SpecError):
        WriteSpec(mode=WriteMode.APPEND, max_batch_rows=0)


def test_upsert_requires_a_key() -> None:
    """
    Verify an upsert without key columns is refused.
    """
    # 没有主键的 upsert 只能退化成盲目插入，语义与声明不符
    with pytest.raises(SpecError):
        WriteSpec(mode=WriteMode.UPSERT)

    assert WriteSpec(mode=WriteMode.UPSERT, key_fields=("symbol",)).key_fields == (
        "symbol",
    )


def test_write_spec_rejects_an_empty_method() -> None:
    """
    Verify a write must name the method it uses.
    """
    # 空方法名会让 HTTP 传输回落到读方法，写请求变成 GET
    with pytest.raises(SpecError):
        WriteSpec(mode=WriteMode.APPEND, method="")


def test_dataset_rejects_write_keys_outside_the_schema() -> None:
    """
    Verify a write key must be a declared column.
    """
    # 主键写错名时应该在构造期就报，而不是等到 upsert 运行时
    with pytest.raises(SpecError):
        DatasetSpec(
            name="t.bars",
            kind=Kind.TABLE,
            output=Schema(fields=(Field(name="symbol", type=FieldType.STRING),)),
            write=WriteSpec(mode=WriteMode.UPSERT, key_fields=("ticker",)),
        )


def test_write_receipt_serializes_with_a_stable_key_set() -> None:
    """
    Verify the receipt's serialized shape.
    """
    # 回执会进日志与工具输出，键集合必须稳定
    receipt = WriteReceipt(
        dataset="t.bars",
        mode=WriteMode.APPEND,
        batches=2,
        rows_written=120,
        provenance=_provenance(),
        payload={"accepted": 120},
    )

    payload = receipt.as_dict()

    assert set(payload) == {
        "dataset",
        "mode",
        "batches",
        "rows_written",
        "payload",
        "provenance",
    }
    assert payload["mode"] == "append"
    assert payload["rows_written"] == 120


def test_write_receipt_rejects_negative_counters() -> None:
    """
    Verify a receipt cannot claim a negative amount of work.
    """
    # 计数为负说明统计逻辑有 bug，越早暴露越好
    with pytest.raises(SpecError):
        WriteReceipt(
            dataset="t.bars",
            mode=WriteMode.APPEND,
            batches=-1,
            rows_written=0,
            provenance=_provenance(),
        )


def _provenance() -> Provenance:
    """
    Build a valid provenance record.

    :return: Provenance with all required fields filled.
    """
    # 供多个用例复用，避免每处重复构造参数
    return Provenance(
        source="fake",
        dataset="t.bars",
        requested_at=datetime.now(tz=UTC),
        duration_ms=1.0,
        physical_requests=1,
    )
