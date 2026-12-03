################################################################################
# @Project: datainfra
# @File Path: src/datainfra/export/jsonl.py
# @Description: Line delimited JSON export: one object per row, appendable and
#               streamable without loading the whole set.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

# Local Modules
from datainfra.contract.errors import ExportError
from datainfra.contract.records import RecordBatch
from datainfra.export.frame import to_records


################################################################################
# Module Functions
################################################################################
def to_jsonl(batch: RecordBatch) -> str:
    """
    Render a batch as JSON Lines text.

    One object per line, no enclosing array: the format survives a crash
    halfway through and can be appended to, which is why dump pipelines prefer
    it to a JSON array.

    :param batch: Batch to render.
    :return: Text with one JSON object per line, trailing newline included.
    :raises ExportError: If a value cannot be serialized.
    """
    # 空批次返回空串：产出零行不应该产出一个空数组
    lines: list[str] = []
    for row in to_records(batch):
        try:
            lines.append(json.dumps(row, ensure_ascii=False, default=_default))
        except (TypeError, ValueError) as error:
            raise ExportError(
                f"cannot serialize row of {batch.provenance.dataset!r}: {error}"
            ) from error
    return "".join(f"{line}\n" for line in lines)


def to_json(batch: RecordBatch, *, indent: int | None = None) -> str:
    """
    Render a batch as one JSON array.

    The other JSON spelling: a single document instead of one object per line.
    Use it when something downstream expects an array — a tool response, a
    config file, a test fixture — and ``to_jsonl`` when the result may grow or
    be appended to.

    :param batch: Batch to render.
    :param indent: Indentation passed to the JSON encoder, ``None`` for compact.
    :return: JSON array text, ``[]`` for an empty batch.
    :raises ExportError: If a value cannot be serialized.
    """
    try:
        # ensure_ascii=False 让中文保持可读；默认序列化器复用同一套时间规则
        return json.dumps(
            to_records(batch), ensure_ascii=False, indent=indent, default=_default
        )
    except (TypeError, ValueError) as error:
        raise ExportError(
            f"cannot serialize batch of {batch.provenance.dataset!r}: {error}"
        ) from error


def write_jsonl(batch: RecordBatch, path: str | Path, *, append: bool = False) -> Path:
    """
    Write a batch to a JSON Lines file.

    :param batch: Batch to write.
    :param path: Destination file; parent directories must exist.
    :param append: Whether to append instead of overwrite.
    :return: The path written to.
    :raises ExportError: If the file cannot be written.
    """
    # 追加模式让「每天一批」的分片写入不必先读后拼
    target = Path(path)
    mode = "a" if append else "w"
    try:
        with target.open(mode, encoding="utf-8") as handle:
            handle.write(to_jsonl(batch))
    except OSError as error:
        raise ExportError(f"cannot write {target}: {error}") from error
    return target


def _default(value: Any) -> str:
    """
    Serialize the types records carry but JSON does not.

    :param value: Value the encoder did not know how to handle.
    :return: ISO 8601 text for dates and datetimes.
    :raises TypeError: For every other type, so the failure names the type.
    """
    # 记录里最常见的是时间，统一按 ISO 8601 输出，下游普遍可直接解析
    if isinstance(value, datetime | date):
        return value.isoformat()
    raise TypeError(f"object of type {type(value).__name__} is not JSON serializable")
