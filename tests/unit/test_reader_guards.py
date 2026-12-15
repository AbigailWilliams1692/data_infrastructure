################################################################################
# @Project: datainfra
# @File Path: tests/unit/test_reader_guards.py
# @Description: Parser guards: XML refuses a DOCTYPE (entity expansion has no
#               place in a feed) while still accepting ordinary documents.
# @Creation Date: 2026-12-03
# @Last Update: 2026-12-14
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
    SpecError,
    TransportResponse,
)
from datainfra.reader import CsvReader, JsonReader, XmlReader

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


def test_xml_reader_extracts_atom_link_href() -> None:
    """
    Verify Atom self-closing ``<link href="..."/>`` elements yield their URL.
    """
    # Atom 的 link 是空内容标签，URL 在 href 属性里，不能解成 None
    payload = (
        '<?xml version="1.0"?>'
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        "<entry><title>Atom Note</title>"
        '<link rel="alternate" href="https://example.com/atom/1"/>'
        "</entry></feed>"
    )

    page = XmlReader(item_tag="entry").decode(TransportResponse(payload=payload), SPEC)

    assert page.rows[0].values == ("Atom Note", "https://example.com/atom/1")


def test_json_reader_rejects_malformed_records_path_at_construction() -> None:
    """
    Verify malformed dot paths fail immediately when building the reader.
    """
    # "$foo" 与 "$.a..b" 属于声明语法错误，必须在构造期拒绝
    with pytest.raises(SpecError):
        JsonReader(records_path="$foo")
    with pytest.raises(SpecError):
        JsonReader(records_path="$.data..items")
    with pytest.raises(SpecError):
        JsonReader(records_path="data")


def test_csv_reader_keeps_literal_na_and_null_in_string_columns() -> None:
    """
    Verify only empty strings become ``None`` by default in string columns.
    """
    # 金融代码 "NA" 与字面 "null" 必须原样保留，仅 "" 视作缺失
    schema = Schema(
        fields=(
            Field(name="ticker", type=FieldType.STRING),
            Field(name="note", type=FieldType.STRING),
        )
    )
    spec = DatasetSpec(name="csv.strings", kind=Kind.TABLE, output=schema)
    payload = "ticker,note\nNA,null\n,none\n"

    page = CsvReader().decode(TransportResponse(payload=payload), spec)

    assert page.rows[0].values == ("NA", "null")
    assert page.rows[1].values == (None, "none")


def test_csv_reader_preserves_64bit_integers_and_rejects_floats() -> None:
    """
    Verify integer columns avoid float precision loss and reject decimals.
    """
    # int(float(...)) 会把 "1.9" 静默截断且损坏超过 2^53 的 64 位整数
    schema = Schema(fields=(Field(name="id", type=FieldType.INTEGER),))
    spec = DatasetSpec(name="csv.ints", kind=Kind.TABLE, output=schema)

    big = CsvReader().decode(
        TransportResponse(payload="id\n9007199254740993\n"),
        spec,
    )
    assert big.rows[0].values == (9007199254740993,)

    with pytest.raises(DecodeError, match="integer"):
        CsvReader().decode(TransportResponse(payload="id\n1.9\n"), spec)


def test_csv_reader_validates_headers_even_on_zero_rows_and_rejects_extra_cells() -> (
    None
):
    """
    Verify header drift on empty CSV files and ragged extra cells fail loudly.
    """
    # 0 行但表头写错时不能静默返回空页；超出表头的单元格不能被静默丢弃
    schema = Schema(fields=(Field(name="symbol", type=FieldType.STRING),))
    spec = DatasetSpec(name="csv.empty", kind=Kind.TABLE, output=schema)

    with pytest.raises(DecodeError, match="missing column"):
        CsvReader().decode(TransportResponse(payload="wrong_col\n"), spec)

    with pytest.raises(DecodeError, match="extra columns"):
        CsvReader().decode(TransportResponse(payload="symbol\nAAA,EXTRA\n"), spec)


def test_csv_reader_decodes_json_columns() -> None:
    """
    Verify ``FieldType.JSON`` columns are parsed back into Python structures.
    """
    # JSON 列读回来必须是 dict/list，而不是裸字符串
    schema = Schema(fields=(Field(name="meta", type=FieldType.JSON),))
    spec = DatasetSpec(name="csv.json", kind=Kind.TABLE, output=schema)

    page = CsvReader().decode(
        TransportResponse(payload='meta\n"{""k"": [1, 2]}"\n'),
        spec,
    )

    assert page.rows[0].values == ({"k": [1, 2]},)
