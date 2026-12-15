################################################################################
# @Project: datainfra
# @File Path: src/datainfra/reader/csv.py
# @Description: Reader for comma separated text. CSV carries no types, so this
#               reader converts each value according to the declaration.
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
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Final

# Local Modules
from datainfra.contract.dataset import DatasetSpec
from datainfra.contract.errors import DecodeError
from datainfra.contract.ports import TransportResponse
from datainfra.contract.records import DecodedPage, FieldType, Record, Schema

################################################################################
# Module Constants
################################################################################
# 默认只有空串视作缺失；NA / null 等字面量保留给下游清洗，必要时经 null_tokens 显式开启
_DEFAULT_NULL_TOKENS: Final[frozenset[str]] = frozenset()

# 布尔字段接受的写法：各家导出的惯例，全小写比较
_TRUE_TOKENS: Final[frozenset[str]] = frozenset({"true", "1", "yes", "y"})
_FALSE_TOKENS: Final[frozenset[str]] = frozenset({"false", "0", "no", "n"})


################################################################################
# Module Classes
################################################################################
@dataclass(frozen=True, slots=True)
class CsvReader:
    """
    Decode CSV text into records, converting values by declared type.

    CSV is the one format where conversion genuinely belongs to the reader:
    everything arrives as text, and a ``FLOAT`` column that yields ``"1.5"``
    would break every downstream comparison silently. JSON and XML do not need
    this because they carry their own types.

    :param schema: Produced schema; ``None`` falls back to the dataset spec.
    :param field_map: Column name mapped to CSV header; identity by default.
    :param delimiter: Field separator.
    :param coerce: Whether values are converted to their declared types.
    :param null_tokens: Extra case-insensitive tokens treated as ``None`` on
        top of the empty string. Empty by default so literal strings such as
        ``"NA"`` or ``"null"`` stay untouched for downstream cleaning.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    schema: Schema | None = None
    field_map: Mapping[str, str] = field(default_factory=dict)
    delimiter: str = ","
    coerce: bool = True
    null_tokens: frozenset[str] = _DEFAULT_NULL_TOKENS

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def decode(self, response: TransportResponse, spec: DatasetSpec) -> DecodedPage:
        """
        Turn CSV text into a page of records.

        :param response: Response whose payload is the file text.
        :param spec: Declaration of the dataset being read.
        :return: Decoded page carrying the produced schema.
        :raises DecodeError: If the payload is not text, a row is malformed, or a
            value cannot be converted to its declared type.
        """
        # 载荷必须是文本：二进制载荷说明传输或解码器接错了
        if not isinstance(response.payload, str):
            raise DecodeError(
                f"csv payload of {spec.name!r} must be text, "
                f"got {type(response.payload).__name__}"
            )

        target = self.schema or spec.output
        # BOM 是 Windows 导出的常见残留，不剥掉会让第一个列名带上不可见字符
        text = response.payload.lstrip("\ufeff")
        # 交给 csv 模块解析引号与转义，自己 split 会在第一个带逗号的字段上出错；
        # delimiter 必须按关键字传，DictReader 的第二个位置参数是 fieldnames
        try:
            reader = csv.DictReader(io.StringIO(text), delimiter=self.delimiter)
            items = list(reader)
        except csv.Error as error:
            raise DecodeError(f"malformed csv for {spec.name!r}: {error}") from error

        # 即使文件只有表头没有数据行，也要核对列名是否漂移，避免 0 行掩盖缺列
        if reader.fieldnames is not None:
            headers = set(reader.fieldnames)
            for column in target.fields:
                key = self.field_map.get(column.name, column.name)
                if key not in headers:
                    raise DecodeError(
                        f"missing column {key!r} for {column.name!r} in {spec.name!r}"
                    )

        rows = tuple(
            self._record(item, target, spec, index) for index, item in enumerate(items)
        )
        return DecodedPage(schema=target, rows=rows)

    ############################################################################
    # Helper Methods
    ############################################################################
    def _record(
        self, item: Mapping[str, Any], target: Schema, spec: DatasetSpec, index: int
    ) -> Any:
        """
        Convert one CSV row into a record.

        :param item: Header keyed mapping produced by ``csv``.
        :param target: Schema the record must match.
        :param spec: Declaration used for error context.
        :param index: Zero-based row number, used in errors.
        :return: Record in declaration order.
        :raises DecodeError: If a header is missing or a value is malformed.
        """
        # 超出表头宽度的多余单元格会被 DictReader 挂在 None 键下，不能静默丢弃
        if None in item:
            raise DecodeError(
                f"row {index} of {spec.name!r} has extra columns beyond the header"
            )

        # 按声明顺序取值，记录只承载位置化的值
        values: list[Any] = []
        for column in target.fields:
            key = self.field_map.get(column.name, column.name)
            if key not in item:
                raise DecodeError(
                    f"missing column {key!r} for {column.name!r} in {spec.name!r}"
                )
            raw = item[key]
            values.append(self._coerce(raw, column.type, spec, index))
        return Record(values=tuple(values))

    def _coerce(
        self, raw: str | None, field_type: FieldType, spec: DatasetSpec, index: int
    ) -> Any:
        """
        Convert one cell to the declared type.

        :param raw: Cell text as read from the file.
        :param field_type: Declared type of the column.
        :param spec: Declaration used for error context.
        :param index: Zero-based row number, used in errors.
        :return: Converted value, ``None`` for empty cells.
        :raises DecodeError: If the text does not parse as the declared type.
        """
        # 关闭转换时原样返回，留给调用方自己处理
        if not self.coerce or raw is None:
            return raw

        # 空串固定表示缺失；字符串列不裁空白也不把 NA/null 当缺失，留给下游清洗
        if raw == "":
            return None
        if field_type is FieldType.STRING:
            if self.null_tokens and raw.lower() in self.null_tokens:
                return None
            return raw

        text = raw.strip()
        if text == "" or (self.null_tokens and text.lower() in self.null_tokens):
            return None

        try:
            return self._convert(text, field_type)
        except ValueError as error:
            # 报出列与行号，否则一个坏值要在大文件里靠肉眼找
            raise DecodeError(
                f"row {index} of {spec.name!r}: {text!r} is not "
                f"a valid {field_type.value}"
            ) from error

    def _convert(self, text: str, field_type: FieldType) -> Any:
        """
        Parse text into the declared type.

        :param text: Non-empty cell text.
        :param field_type: Declared type of the column.
        :return: Parsed value.
        :raises ValueError: If the text does not parse.
        """
        # 布尔先于数值判断：int("1") 成功会吞掉布尔的语义
        if field_type is FieldType.BOOLEAN:
            lowered = text.lower()
            if lowered in _TRUE_TOKENS:
                return True
            if lowered in _FALSE_TOKENS:
                return False
            raise ValueError(text)
        if field_type is FieldType.INTEGER:
            # 直接 int(text)：走 float 会静默截断 "1.9" 并丢失 64 位大整数精度
            return int(text)
        if field_type is FieldType.FLOAT:
            return float(text)
        if field_type is FieldType.DATE:
            return date.fromisoformat(text)
        if field_type is FieldType.DATETIME:
            parsed = datetime.fromisoformat(text)
            if parsed.tzinfo is None:
                raise ValueError("datetime must be timezone-aware")
            return parsed
        if field_type is FieldType.JSON:
            return json.loads(text)
        return text
