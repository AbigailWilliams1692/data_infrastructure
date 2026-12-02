################################################################################
# @Project: datainfra
# @File Path: src/datainfra/reader/xml.py
# @Description: Reader for XML payloads: RSS and Atom item extraction.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import xml.etree.ElementTree as ElementTree
from collections.abc import Mapping
from typing import Any

# Local Modules
from datainfra.contract.dataset import DatasetSpec
from datainfra.contract.errors import DecodeError
from datainfra.contract.ports import TransportResponse
from datainfra.contract.records import DecodedPage, Schema
from datainfra.reader.mapping import records_from_mappings


################################################################################
# Module Functions
################################################################################
def _local_name(tag: str) -> str:
    """
    Strip the namespace from an XML tag.

    :param tag: Tag as reported by ElementTree, e.g. ``{uri}title``.
    :return: Local name, e.g. ``title``.
    """
    # 带命名空间的标签形如 {uri}name，取最后一段才能按名字匹配
    return tag.rsplit("}", 1)[-1]


################################################################################
# Module Classes
################################################################################
class XmlReader:
    """
    Decode an XML feed into records.

    Each item element becomes one row; its direct children become column
    values keyed by local tag name. Namespaces are stripped, because RSS and
    Atom feeds routinely mix several of them and the caller cares about
    ``title``, not about the namespace URI.

    :param schema: Produced schema; ``None`` falls back to the dataset spec.
    :param item_tag: Item element name, e.g. ``item`` or ``entry``.
    :param field_map: Column name mapped to child tag name; identity by default.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self,
        schema: Schema | None = None,
        *,
        item_tag: str,
        field_map: Mapping[str, str] | None = None,
    ) -> None:
        """
        Store the produced schema, the item tag and the key mapping.

        :param schema: Produced schema; ``None`` falls back to the dataset spec.
        :param item_tag: Item element name, e.g. ``item`` or ``entry``.
        :param field_map: Column name mapped to child tag name; identity by default.
        """
        # 条目名是这类载荷唯一的固定结构，必须由声明方给出
        self._schema = schema
        self._item_tag = item_tag
        self._field_map = dict(field_map or {})

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def decode(self, response: TransportResponse, spec: DatasetSpec) -> DecodedPage:
        """
        Parse the document, extract items and build the page.

        :param response: Raw response from the transport; payload is XML text.
        :param spec: Declaration of the dataset being fetched.
        :return: Decoded page carrying this reader's schema.
        :raises DecodeError: If the payload is not XML text or an item is not a
            mapping of children.
        """
        # 载荷必须是文本；二进制或已解析对象都视为形状错误
        payload = response.payload
        if not isinstance(payload, str):
            raise DecodeError(
                f"expected xml text for {spec.name!r}, got {type(payload).__name__}"
            )

        # 解析失败说明响应被截断或不是 XML，必须当场报出而不是返回空页
        try:
            root = ElementTree.fromstring(payload)  # noqa: S314
        except ElementTree.ParseError as error:
            message = f"invalid xml for {spec.name!r}: {error}"
            raise DecodeError(message, dataset=spec.name) from error

        # 条目可以出现在任意层级（RSS 在 channel 下，Atom 在根下）
        items = [
            element
            for element in root.iter()
            if _local_name(element.tag) == self._item_tag
        ]
        mappings = [self._to_mapping(element) for element in items]
        target = self._schema or spec.output
        rows = records_from_mappings(target, mappings, self._field_map, spec)
        return DecodedPage(schema=target, rows=rows)

    ############################################################################
    # Helper Methods
    ############################################################################
    def _to_mapping(self, element: ElementTree.Element) -> dict[str, Any]:
        """
        Turn one item element into a column-keyed mapping.

        :param element: Item element.
        :return: Child local names mapped to their text, stripped.
        """
        # 只有直接子节点参与建行；再深的嵌套结构留给专门的解码器
        mapping: dict[str, Any] = {}
        for child in element:
            text = child.text
            mapping[_local_name(child.tag)] = text.strip() if text else None
        return mapping
