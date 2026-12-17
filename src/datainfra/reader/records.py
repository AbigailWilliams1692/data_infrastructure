################################################################################
# @Project: datainfra
# @File Path: src/datainfra/reader/records.py
# @Description: Reader turning a sequence of mappings into records.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-17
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
from datainfra.contract.records import DecodedPage, Schema
from datainfra.reader.mapping import records_from_mappings


################################################################################
# Module Classes
################################################################################
class RecordsReader:
    """
    Decode a payload shaped as a list of mappings.

    This is the common shape of JSON APIs that return ``[{"col": 1}, ...]``.
    The reader owns the column-to-key mapping so a source can rename fields
    without touching the pipeline.

    :param schema: Schema this reader produces, compared against the dataset
        declaration by the kernel.
    :param field_map: Column name mapped to payload key or dot path; identity
        by default.
    :param missing_nullable_as_none: When ``True``, absent keys for nullable
        columns decode as ``None`` instead of raising :class:`DecodeError`.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self,
        schema: Schema | None = None,
        *,
        field_map: Mapping[str, str] | None = None,
        missing_nullable_as_none: bool = False,
    ) -> None:
        """
        Store the produced schema and the key mapping.

        :param schema: Produced schema; ``None`` falls back to the dataset spec.
        :param field_map: Column name mapped to payload key or dot path;
            identity by default.
        :param missing_nullable_as_none: Whether absent keys for nullable
            columns decode as ``None``.
        """
        # 映射表缺省为空，表示列名与键名一致
        self._schema = schema
        self._field_map = dict(field_map or {})
        self._missing_nullable_as_none = missing_nullable_as_none

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def decode(self, response: TransportResponse, spec: DatasetSpec) -> DecodedPage:
        """
        Turn a list payload into a page.

        :param response: Raw response from the transport.
        :param spec: Declaration of the dataset being fetched.
        :return: Decoded page carrying this reader's schema.
        :raises DecodeError: If the payload is not a list of mappings or a
            declared key is missing.
        """
        # 载荷形状不符属于解码失败，而不是空结果，必须区分开
        items = self._as_sequence(response.payload, spec)
        target = self._schema or spec.output
        rows = records_from_mappings(
            target,
            items,
            self._field_map,
            spec,
            missing_nullable_as_none=self._missing_nullable_as_none,
        )
        return DecodedPage(schema=target, rows=rows)

    ############################################################################
    # Helper Methods
    ############################################################################
    def _as_sequence(self, payload: Any, spec: DatasetSpec) -> Sequence[Any]:
        """
        Validate that the payload is a non-string sequence.

        :param payload: Raw payload.
        :param spec: Declaration used for error context.
        :return: Payload as a sequence.
        :raises DecodeError: If the payload is not a sequence.
        """
        # 字符串也是 Sequence，必须单独排除，否则会按字符逐条解码
        if isinstance(payload, str) or not isinstance(payload, Sequence):
            raise DecodeError(
                f"expected a list of mappings for {spec.name!r}, "
                f"got {type(payload).__name__}"
            )
        return payload
