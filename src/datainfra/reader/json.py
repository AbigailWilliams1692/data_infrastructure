################################################################################
# @Project: datainfra
# @File Path: src/datainfra/reader/json.py
# @Description: Reader for JSON payloads, with dot-path record extraction.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-17
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import json
from collections.abc import Mapping, Sequence
from typing import Any, Final

# Local Modules
from datainfra.contract.dataset import DatasetSpec
from datainfra.contract.errors import DecodeError, SpecError
from datainfra.contract.ports import TransportResponse
from datainfra.contract.records import DecodedPage, Schema
from datainfra.reader.mapping import records_from_mappings

################################################################################
# Module Constants
################################################################################
# 根路径写法：$ 表示整个文档，$.data.items 表示逐层下钻
ROOT_PATH: Final[str] = "$"


################################################################################
# Module Functions
################################################################################
def _parse_records_path(path: str) -> tuple[str, ...]:
    """
    Validate and split a dot path rooted at ``$``.

    :param path: Dot path such as ``$`` or ``$.data.items``.
    :return: Path segments to walk from the root document.
    :raises SpecError: If the path is not ``$`` or contains empty segments.
    """
    # 路径语法错误属于声明问题，构造期拒绝比运行时拿空或错段更早暴露
    if path == ROOT_PATH:
        return ()
    if not path.startswith(f"{ROOT_PATH}."):
        raise SpecError(
            f"records_path must be {ROOT_PATH!r} or start with '{ROOT_PATH}.', "
            f"got {path!r}"
        )
    segments = tuple(path[len(ROOT_PATH) + 1 :].split("."))
    if any(not segment for segment in segments):
        raise SpecError(f"records_path contains an empty segment: {path!r}")
    return segments


################################################################################
# Module Classes
################################################################################
class JsonReader:
    """
    Decode a JSON payload and extract the record array from a dot path.

    Most APIs wrap the rows one or two levels deep (``{"data": {"items": []}}``),
    so the extraction path is part of the declaration rather than something the
    caller has to pre-navigate.

    :param schema: Produced schema; ``None`` falls back to the dataset spec.
    :param records_path: Dot path to the record array, ``$`` for the root.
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
        records_path: str = ROOT_PATH,
        field_map: Mapping[str, str] | None = None,
        missing_nullable_as_none: bool = False,
    ) -> None:
        """
        Store the produced schema, the extraction path and the key mapping.

        :param schema: Produced schema; ``None`` falls back to the dataset spec.
        :param records_path: Dot path to the record array, ``$`` for the root.
        :param field_map: Column name mapped to payload key or dot path;
            identity by default.
        :param missing_nullable_as_none: Whether absent keys for nullable
            columns decode as ``None``.
        :raises SpecError: If ``records_path`` is malformed.
        """
        # 路径在构造期解析并校验，避免 "$foo" 或 "$.a..b" 潜伏到取数时才暴露
        self._schema = schema
        self._records_path = records_path
        self._segments = _parse_records_path(records_path)
        self._field_map = dict(field_map or {})
        self._missing_nullable_as_none = missing_nullable_as_none

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def decode(self, response: TransportResponse, spec: DatasetSpec) -> DecodedPage:
        """
        Parse JSON, extract the record array and build the page.

        :param response: Raw response from the transport; payload is text or an
            already decoded document.
        :param spec: Declaration of the dataset being fetched.
        :return: Decoded page carrying this reader's schema.
        :raises DecodeError: If the payload is not JSON, the path is missing, or
            the extracted node is not a sequence.
        """
        # 传输层已解码成文本，这里再解析一次结构；已是对象时直接复用
        document = self._as_document(response.payload, spec)
        node = self._dig(document, spec)
        if isinstance(node, str) or not isinstance(node, Sequence):
            raise DecodeError(
                f"path {self._records_path!r} of {spec.name!r} must hold a "
                f"list, got {type(node).__name__}"
            )

        target = self._schema or spec.output
        rows = records_from_mappings(
            target,
            node,
            self._field_map,
            spec,
            missing_nullable_as_none=self._missing_nullable_as_none,
        )
        return DecodedPage(schema=target, rows=rows)

    ############################################################################
    # Helper Methods
    ############################################################################
    def _as_document(self, payload: Any, spec: DatasetSpec) -> Any:
        """
        Coerce the payload into a decoded JSON document.

        :param payload: Text or already decoded document.
        :param spec: Declaration used for error context.
        :return: Decoded document.
        :raises DecodeError: If the text is not valid JSON.
        """
        # 传输层给的是文本；内存传输可能直接给对象，两种都接受
        if not isinstance(payload, str):
            return payload
        try:
            return json.loads(payload)
        except json.JSONDecodeError as error:
            message = f"invalid json for {spec.name!r}: {error.msg}"
            raise DecodeError(message, dataset=spec.name) from error

    def _dig(self, document: Any, spec: DatasetSpec) -> Any:
        """
        Walk the dot path down to the record array.

        :param document: Decoded document.
        :param spec: Declaration used for error context.
        :return: Node found at the path.
        :raises DecodeError: If a declared segment is missing from the payload.
        """
        # 逐段下钻，缺段时报出缺失的那一段而不是笼统的 KeyError
        node = document
        for segment in self._segments:
            if not isinstance(node, Mapping) or segment not in node:
                raise DecodeError(f"missing path segment {segment!r} for {spec.name!r}")
            node = node[segment]
        return node
