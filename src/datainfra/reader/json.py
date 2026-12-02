################################################################################
# @Project: datainfra
# @File Path: src/datainfra/reader/json.py
# @Description: Reader for JSON payloads, with dot-path record extraction.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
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
from datainfra.contract.errors import DecodeError
from datainfra.contract.ports import TransportResponse
from datainfra.contract.records import DecodedPage, Schema
from datainfra.reader.mapping import records_from_mappings

################################################################################
# Module Constants
################################################################################
# 根路径写法：$ 表示整个文档，$.data.items 表示逐层下钻
ROOT_PATH: Final[str] = "$"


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
    :param field_map: Column name mapped to payload key; identity by default.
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
    ) -> None:
        """
        Store the produced schema, the extraction path and the key mapping.

        :param schema: Produced schema; ``None`` falls back to the dataset spec.
        :param records_path: Dot path to the record array, ``$`` for the root.
        :param field_map: Column name mapped to payload key; identity by default.
        """
        # 路径只接受 $ 开头，避免与真正的键名混淆
        self._schema = schema
        self._records_path = records_path
        self._field_map = dict(field_map or {})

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
        rows = records_from_mappings(target, node, self._field_map, spec)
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
        :raises DecodeError: If the path does not start with ``$`` or a segment
            is missing.
        """
        # 路径语法错误属于声明问题，报错时带上原始路径
        if not self._records_path.startswith(ROOT_PATH):
            raise DecodeError(
                f"records_path must start with {ROOT_PATH!r}, "
                f"got {self._records_path!r}"
            )

        # 逐段下钻，缺段时报出缺失的那一段而不是笼统的 KeyError
        node = document
        segments = [item for item in self._records_path.split(".") if item != ROOT_PATH]
        for segment in segments:
            if not isinstance(node, Mapping) or segment not in node:
                raise DecodeError(f"missing path segment {segment!r} for {spec.name!r}")
            node = node[segment]
        return node
