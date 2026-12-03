################################################################################
# @Project: datainfra
# @File Path: tests/unit/test_reader_guards.py
# @Description: Parser guards: XML refuses a DOCTYPE (entity expansion has no
#               place in a feed) while still accepting ordinary documents.
# @Creation Date: 2026-12-03
# @Last Update: 2026-12-03
################################################################################

################################################################################
# Import Libraries
################################################################################
# Third-Party Libraries
import pytest

# Local Modules
from datainfra import (
    DatasetSpec,
    DecodeError,
    Field,
    FieldType,
    Kind,
    Schema,
    TransportResponse,
)
from datainfra.reader import XmlReader

################################################################################
# Module Constants
################################################################################
SCHEMA = Schema(
    fields=(
        Field(name="title", type=FieldType.STRING),
        Field(name="link", type=FieldType.STRING),
    )
)

SPEC = DatasetSpec(name="feed.items", kind=Kind.DOCUMENT, output=SCHEMA)


################################################################################
# Module Functions
################################################################################
def _decode(payload: str) -> object:
    """
    Decode one XML payload through the feed reader.

    :param payload: XML text to decode.
    :return: Decoded page.
    """
    # 条目名与字段名固定，测试只关心安全护栏是否生效
    return XmlReader(item_tag="item").decode(TransportResponse(payload=payload), SPEC)


def test_xml_with_a_doctype_is_refused() -> None:
    """
    Verify a document declaring a DOCTYPE is rejected before parsing.
    """
    # DOCTYPE 是实体扩展（billion laughs）的入口，RSS / Atom 从不需要它
    payload = (
        '<?xml version="1.0"?>'
        '<!DOCTYPE rss [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;">]>'
        "<rss><channel><item><title>&b;</title></item></channel></rss>"
    )

    with pytest.raises(DecodeError, match="DOCTYPE"):
        _decode(payload)


def test_ordinary_feed_still_decodes() -> None:
    """
    Verify the guard does not block the format it exists to serve.
    """
    # 护栏过严会让所有真实 feed 失效，这一条是反向证明
    payload = (
        '<?xml version="1.0"?>'
        "<rss><channel><item>"
        "<title>hello</title><link>https://example.com/a</link>"
        "</item></channel></rss>"
    )

    page = _decode(payload)

    assert len(page.rows) == 1  # type: ignore[attr-defined]
