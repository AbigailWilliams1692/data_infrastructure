################################################################################
# @Project: datainfra
# @File Path: src/datainfra/transport/csv.py
# @Description: CSV file transport: reads raw text for the CSV reader, and
#               writes columnar payloads as rows, header included only once.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-14
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import csv
import io
import json
import os
import tempfile
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Any, Final

# Local Modules
from datainfra.contract.errors import CapabilityError, SpecError, TransportError
from datainfra.contract.ports import (
    TransportCapabilities,
    TransportRequest,
    TransportResponse,
)
from datainfra.contract.write import COLUMNAR_COLUMNS_KEY, COLUMNAR_ROWS_KEY, WriteMode
from datainfra.transport.file import DEFAULT_ENCODING, FileTransport

################################################################################
# Module Constants
################################################################################
# 换行固定为 \n：让同一份数据在 Windows 与 Linux 上产出完全相同的字节
LINE_TERMINATOR: Final[str] = "\n"

# 支持写入的模式：追加与整体替换；upsert / insert_only 在文件上没有可表达的含义
WRITABLE_MODES: Final[frozenset[str]] = frozenset(
    {WriteMode.APPEND.value, WriteMode.REPLACE.value}
)

# 表格软件会把这些开头的单元格当成公式执行（CSV injection）。
# 只在显式开启防护时处理：默认不改数据，机器往返优先。
_FORMULA_PREFIXES: Final[frozenset[str]] = frozenset({"=", "+", "-", "@", "\t", "\r"})

# 前缀单引号是表格软件里「按文本处理」的写法，读回去时仍是字符
_FORMULA_GUARD: Final[str] = "'"


################################################################################
# Module Classes
################################################################################
class CsvTransport(FileTransport):
    """
    Treat a CSV file as a wire: text in, text out, formatting decided here.

    Reading returns the file text for :class:`CsvReader`, exactly like the plain
    file transport. Writing is the part that cannot be delegated: CSV has a
    header that must appear once, values that must be quoted and escaped, and a
    file that has to be replaced atomically. Those are format decisions, so they
    live in the format's transport rather than in a generic file writer or in
    the caller.

    Writes take the columnar payload produced by ``TableRows``
    (``{"columns": [...], "rows": [...]}``), which is why the same encoder
    serves SQL, CSV and anything else that speaks rows.

    :param root: Directory the locators are resolved against.
    :param encoding: Text encoding used to read and write files.
    :param delimiter: Field separator.
    :param formula_guard: Whether to neutralise cells a spreadsheet would run.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    # 写入要看目标文件的现状（是否已有表头），因此不能被多个线程同时使用
    capabilities = TransportCapabilities(thread_safe=False)

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self,
        root: str | Path = ".",
        *,
        encoding: str = DEFAULT_ENCODING,
        delimiter: str = ",",
        formula_guard: bool = False,
    ) -> None:
        """
        Resolve the root and the dialect.

        :param root: Directory the locators are resolved against.
        :param encoding: Text encoding used to read and write files.
        :param delimiter: Field separator.
        :param formula_guard: Whether to neutralise cells a spreadsheet would
            treat as a formula. Off by default: it changes the bytes on disk, so
            a machine reading the file back would see the added prefix.
        """
        super().__init__(root, encoding=encoding)
        self._delimiter = delimiter
        self._formula_guard = formula_guard

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def send(self, request: TransportRequest) -> TransportResponse:
        """
        Read the file, or append rows to it when the request carries a body.

        :param request: Request whose ``locator`` is a path relative to root.
        :return: File text for reads; a small receipt mapping for writes.
        :raises SpecError: If the payload is not columnar.
        :raises CapabilityError: If the write mode is not supported by a file.
        :raises TransportError: If the file is missing, outside the root, or not
            writable.
        """
        # 载荷方向决定语义：有 body 就是写，没有就是读
        if request.body is None:
            return super().send(request)
        return self._write(request)

    ############################################################################
    # Helper Methods
    ############################################################################
    def _write(self, request: TransportRequest) -> TransportResponse:
        """
        Render the payload as CSV and put it on disk.

        :param request: Write request carrying the columnar payload.
        :return: Receipt mapping with the relative path and rows written.
        :raises SpecError: If the payload is not columnar, or a row is wider
            than the header.
        :raises CapabilityError: If the file cannot express the write mode.
        :raises TransportError: If the target directory or file is unusable.
        """
        mode = request.mode or WriteMode.APPEND.value
        if mode not in WRITABLE_MODES:
            raise CapabilityError(
                f"write mode {mode!r} on a file",
                subject=request.dataset,
            )

        columns, rows = self._payload(request)
        relative = request.locator or request.dataset
        path = self._resolve(relative, request.dataset)
        self._ensure_parent(path, relative, request.dataset)

        # 追加时只在文件不存在或为空时写表头，否则同一个表头会出现两次
        existing = path.exists() and path.stat().st_size > 0
        text = self._render(
            columns, rows, include_header=not (existing and mode == "append")
        )

        if mode == WriteMode.REPLACE.value:
            self._replace(path, text, request.dataset)
        else:
            self._append(path, text, request.dataset)

        return TransportResponse(
            payload={
                "path": relative,
                "mode": mode,
                "rows_written": len(rows),
            }
        )

    def _payload(self, request: TransportRequest) -> tuple[list[str], list[list[Any]]]:
        """
        Unpack and shape-check the columnar payload.

        :param request: Write request carrying the payload.
        :return: Header columns and value rows.
        :raises SpecError: If the payload is not columnar or a row is too wide.
        """
        body = request.body
        # 传错编码器是接线错误，不是数据问题，因此按声明错误报出
        if not isinstance(body, Mapping):
            raise SpecError(
                f"csv write of {request.dataset!r} needs a columnar payload, "
                f"got {type(body).__name__}"
            )

        # 表头必须是文本：列名来自声明，非字符串只可能是接线错误
        columns = [str(name) for name in body.get(COLUMNAR_COLUMNS_KEY, ())]
        rows = [list(row) for row in body.get(COLUMNAR_ROWS_KEY, ())]
        if not columns:
            raise SpecError(f"csv write of {request.dataset!r} has no columns")

        # 宽度不符说明编码器与声明不同步，写下去会得到错位的表
        for index, row in enumerate(rows):
            if len(row) != len(columns):
                raise SpecError(
                    f"row {index} of {request.dataset!r} has {len(row)} values "
                    f"for {len(columns)} columns"
                )
        return columns, rows

    def _render(
        self,
        columns: Sequence[str],
        rows: Sequence[Sequence[Any]],
        *,
        include_header: bool,
    ) -> str:
        """
        Render header and rows as CSV text.

        :param columns: Header columns.
        :param rows: Value rows.
        :param include_header: Whether the header line is emitted.
        :return: CSV text with Unix line endings.
        """
        buffer = io.StringIO()
        # 引号与转义交给 csv 模块：手写 join 会在第一个带逗号的字段上出错
        writer = csv.writer(
            buffer, delimiter=self._delimiter, lineterminator=LINE_TERMINATOR
        )
        if include_header:
            writer.writerow(columns)
        writer.writerows([[self._cell(value) for value in row] for row in rows])
        return buffer.getvalue()

    def _cell(self, value: Any) -> str:
        """
        Convert one value into the text CSV can carry.

        :param value: Value from a record.
        :return: Text cell, empty for ``None``.
        """
        # None 落成空串而不是 "None"：读回来才能还原成缺失
        if value is None:
            return ""
        # 时间统一走 ISO，读侧 datetime.fromisoformat 才保证往返一致
        if isinstance(value, (datetime, date)):
            return value.isoformat()
        if isinstance(value, bool):
            return "true" if value else "false"
        # JSON 嵌套值按标准 JSON 编码，读侧 json.loads 才保证往返一致
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)

        # 防护只对字符串生效：数值 -1.5 的开头也是 "-"，但它不是公式
        if isinstance(value, str):
            if self._formula_guard and value[:1] in _FORMULA_PREFIXES:
                return f"{_FORMULA_GUARD}{value}"
            return value
        return str(value)

    def _append(self, path: Path, text: str, dataset: str) -> None:
        """
        Append rendered text to the file.

        :param path: Resolved target path.
        :param text: CSV text to append.
        :param dataset: Dataset name, used in the error message.
        :raises TransportError: If the file cannot be opened or written.
        """
        try:
            # 既有文件末尾缺换行时先补一行，避免新行黏在最后一行末尾破坏两行数据
            prefix = LINE_TERMINATOR if self._needs_leading_newline(path) else ""
            with path.open("a", encoding=self._encoding, newline="") as handle:
                handle.write(f"{prefix}{text}")
        except OSError as error:
            message = f"cannot append to {path.name!r}: {error}"
            raise TransportError(message, dataset=dataset, retryable=False) from error

    def _replace(self, path: Path, text: str, dataset: str) -> None:
        """
        Replace the file atomically, so a crash never leaves half a table.

        :param path: Resolved target path.
        :param text: Full CSV text.
        :param dataset: Dataset name, used in the error message.
        :raises TransportError: If the temporary file or the swap fails.
        """
        # 先写同目录的临时文件再 os.replace：跨文件系统替换不是原子的
        temporary: str | None = None
        try:
            handle, temporary = tempfile.mkstemp(
                dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp"
            )
            with os.fdopen(handle, "w", encoding=self._encoding, newline="") as stream:
                stream.write(text)
            os.replace(temporary, path)
            temporary = None
        except OSError as error:
            message = f"cannot replace {path.name!r}: {error}"
            raise TransportError(message, dataset=dataset, retryable=False) from error
        finally:
            # 写盘或替换失败时清理临时文件，避免目录残留 .tmp 垃圾
            if temporary is not None:
                Path(temporary).unlink(missing_ok=True)

    def _needs_leading_newline(self, path: Path) -> bool:
        """
        Tell whether an existing non-empty file lacks a trailing newline.

        :param path: Target file path.
        :return: ``True`` when the file is non-empty and lacks a trailing newline.
        """
        # 只读最后一个字节即可判断，不需要把整个大文件读进内存
        if not path.exists() or path.stat().st_size == 0:
            return False
        with path.open("rb") as handle:
            handle.seek(-1, os.SEEK_END)
            return handle.read(1) != b"\n"

    def _ensure_parent(self, path: Path, relative: str, dataset: str) -> None:
        """
        Refuse to invent missing directories.

        :param path: Resolved target path.
        :param relative: Locator as written in the declaration.
        :param dataset: Dataset name, used in the error message.
        :raises TransportError: If the parent directory does not exist.
        """
        # 静默建目录会让拼错的路径也"成功"，这里宁可失败
        if not path.parent.is_dir():
            message = f"directory for {relative!r} of {dataset!r} does not exist"
            raise TransportError(message, dataset=dataset, retryable=False)
