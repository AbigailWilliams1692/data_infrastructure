################################################################################
# @Project: datainfra
# @File Path: src/datainfra/reader/columns.py
# @Description: Reader turning column-major mappings into records.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-01
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from collections.abc import Mapping, Sequence
from typing import Any

# Local Modules
from datainfra.contract.dataset import DatasetSpec
from datainfra.contract.errors import DecodeError
from datainfra.contract.ports import TransportResponse
from datainfra.contract.records import DecodedPage, Record, Schema


################################################################################
# Module Classes
################################################################################
class ColumnsReader:
    """
    Decode a payload shaped as a mapping of column name to values.

    Some APIs return ``{"ts": [...], "close": [...]}`` instead of one object
    per row. Supporting both shapes at the reader level is what keeps the
    transport and the kernel unaware of the difference.

    :param schema: Schema this reader produces, compared against the dataset
        declaration by the kernel.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(self, schema: Schema | None = None) -> None:
        """
        Store the produced schema.

        :param schema: Produced schema; ``None`` falls back to the dataset spec.
        """
        # 列式载荷的列名就是 schema 的列名，不做额外映射
        self._schema = schema

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def decode(self, response: TransportResponse, spec: DatasetSpec) -> DecodedPage:
        """
        Turn a column-major payload into a page.

        :param response: Raw response from the transport.
        :param spec: Declaration of the dataset being fetched.
        :return: Decoded page carrying this reader's schema.
        :raises DecodeError: If the payload is not a mapping, a column is
            missing, or columns have different lengths.
        """
        # 形状先校验：列式载荷必须是映射，否则后面全是无意义的类型错误
        payload = response.payload
        if not isinstance(payload, Mapping):
            raise DecodeError(
                f"expected a mapping of columns for {spec.name!r}, "
                f"got {type(payload).__name__}"
            )

        # 逐列取出并校验长度，长度不一致说明上游少了一行
        columns: list[Sequence[Any]] = []
        target = self._schema or spec.output
        for field in target.fields:
            column = payload.get(field.name)
            if column is None:
                raise DecodeError(f"missing column {field.name!r} in {spec.name!r}")
            if isinstance(column, str) or not isinstance(column, Sequence):
                raise DecodeError(
                    f"column {field.name!r} must be a sequence, "
                    f"got {type(column).__name__}"
                )
            columns.append(column)

        # 以第一列长度为基准，其余列必须一致，避免静默截断
        width = len(columns[0])
        for field, column in zip(target.fields, columns, strict=True):
            if len(column) != width:
                raise DecodeError(
                    f"column {field.name!r} has {len(column)} values, expected {width}"
                )

        # 按行转置，strict 已由上面的长度校验保证不会触发
        rows = tuple(
            Record(values=tuple(values)) for values in zip(*columns, strict=True)
        )
        return DecodedPage(schema=target, rows=rows)
