################################################################################
# @Project: datainfra
# @File Path: tests/unit/test_transports.py
# @Description: Transport behaviour that can be checked without a
#               network: path rendering, cursor parsing, SQL binding.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-14
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import sqlite3
from contextlib import closing

# Third-Party Libraries
import pytest

# Local Modules
from datainfra import (
    Cursor,
    Secret,
    SpecError,
    TransportCapabilities,
    TransportRequest,
    TransportResponse,
)
from datainfra.policy import HmacSignature
from datainfra.transport import HttpTransport, SqlTransport


################################################################################
# Module Functions
################################################################################
def test_http_rejects_non_http_base_url() -> None:
    """
    Verify only http and https prefixes are accepted.
    """
    # file:// 会让"取数"变成读本地文件，属于意外行为
    with pytest.raises(SpecError):
        HttpTransport("file:///etc/passwd")


def test_http_renders_locator_and_moves_rest_to_query() -> None:
    """
    Verify placeholders consume parameters and the rest become query args.
    """
    # 路径占位符与查询串的分工必须稳定，否则每家 API 都要特判
    transport = HttpTransport("https://api.example.com")
    request = TransportRequest(
        dataset="issues",
        params={"owner": "acme", "repo": "widgets", "state": "open"},
        locator="/repos/{owner}/{repo}/issues",
    )

    prepared = transport.prepare(request)

    assert prepared.url == (
        "https://api.example.com/repos/acme/widgets/issues?state=open"
    )
    assert prepared.method == "GET"


def test_http_prefers_next_url_from_cursor() -> None:
    """
    Verify a link cursor wins over template rendering.
    """
    # 链接式分页只给完整 URL，模板在这条路径上必须让位
    transport = HttpTransport("https://api.example.com")
    request = TransportRequest(
        dataset="issues",
        params={"owner": "acme"},
        cursor=Cursor(next_url="https://api.example.com/pages/2"),
        locator="/repos/{owner}/issues",
    )

    prepared = transport.prepare(request)

    assert prepared.url == "https://api.example.com/pages/2"


def test_http_missing_locator_parameter_is_a_spec_error() -> None:
    """
    Verify a missing placeholder value fails instead of building half a URL.
    """
    # 拼出半截 URL 会打到错误的端点，比直接报错难查得多
    transport = HttpTransport("https://api.example.com")
    request = TransportRequest(
        dataset="issues", params={}, locator="/repos/{owner}/issues"
    )

    with pytest.raises(SpecError):
        transport.prepare(request)


def test_http_reads_next_cursor_from_link_header() -> None:
    """
    Verify the Link header is parsed into a next-url cursor.
    """
    # GitHub 式分页只有这个头能给出下一页
    transport = HttpTransport("https://api.example.com")
    header = (
        '<https://api.example.com/items?page=2>; rel="next", '
        '<https://api.example.com/items?page=9>; rel="last"'
    )

    cursor = transport._next_cursor({"link": header})

    assert cursor == Cursor(next_url="https://api.example.com/items?page=2")


def test_http_ignores_link_header_without_next() -> None:
    """
    Verify a Link header without ``rel="next"`` yields no cursor.
    """
    # 只有最后一页时不应产生游标，否则内核会无限续页
    transport = HttpTransport("https://api.example.com")

    assert transport._next_cursor({"link": '<x>; rel="prev"'}) is None


def test_sql_rejects_unsafe_identifier() -> None:
    """
    Verify table names are validated before being interpolated.
    """
    # 标识符无法参数化，形状校验是唯一防线
    with closing(sqlite3.connect(":memory:")) as connection:
        transport = SqlTransport(connection)

        with pytest.raises(SpecError):
            transport.send(
                TransportRequest(dataset="x", locator="Track; DROP TABLE Track")
            )


def test_sql_binds_filters_and_pages_by_offset() -> None:
    """
    Verify filters bind as parameters and the cursor advances.
    """
    # 两行一页：第一页给游标，第二页给空游标
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.execute("CREATE TABLE Track (TrackId INTEGER, Name TEXT)")
        connection.executemany(
            "INSERT INTO Track VALUES (?, ?)",
            [(1, "a"), (2, "b"), (3, "c")],
        )
        transport = SqlTransport(connection, page_size=2)

        first = transport.send(TransportRequest(dataset="tracks", locator="Track"))

        assert [row["TrackId"] for row in first.payload] == [1, 2]
        assert first.cursor == Cursor(offset=2)

        second = transport.send(
            TransportRequest(dataset="tracks", locator="Track", cursor=first.cursor)
        )

        assert [row["TrackId"] for row in second.payload] == [3]
        assert second.cursor is None


def test_sql_applies_equality_filters() -> None:
    """
    Verify declared parameters become bound equality filters.
    """
    # 过滤值走占位符，不参与字符串拼接
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.execute("CREATE TABLE Track (TrackId INTEGER, Name TEXT)")
        connection.executemany("INSERT INTO Track VALUES (?, ?)", [(1, "a"), (2, "b")])
        transport = SqlTransport(connection)

        response = transport.send(
            TransportRequest(dataset="tracks", locator="Track", params={"Name": "b"})
        )

        assert [row["TrackId"] for row in response.payload] == [2]


def test_memory_transport_satisfies_the_port() -> None:
    """
    Verify the scripted transport still returns what it was given.
    """
    # 端口是三件套约定，这里只验最基础的一条，避免回归时静默失配
    transport = MemoryTransportStub()

    assert transport.capabilities.thread_safe is True
    assert transport.send(TransportRequest(dataset="x")) == TransportResponse(
        payload=[], cursor=None
    )


class MemoryTransportStub:
    """
    Trivial transport used to assert the port shape.

    :param none: Takes no configuration.
    """

    capabilities = TransportCapabilities()

    def send(self, request: TransportRequest) -> TransportResponse:
        """
        Return an empty page.

        :param request: Ignored request.
        :return: Empty response.
        """
        # 只用于端口形状断言，不承载业务语义
        return TransportResponse(payload=[], cursor=None)

    def close(self) -> None:
        """
        Release nothing.
        """
        # 无状态桩，无需清理
        return


def test_http_refuses_a_token_cursor() -> None:
    """
    Verify a cursor this transport cannot express fails instead of looping.
    """
    # token 的参数名由供应商决定：静默忽略它会让翻页反复取第一页
    transport = HttpTransport("https://api.example.com")

    with pytest.raises(SpecError, match="token cursor"):
        transport.prepare(
            TransportRequest(
                dataset="bars",
                locator="/bars",
                cursor=Cursor(token="page-2"),
            )
        )


def test_sql_rejects_an_unsafe_filter_name() -> None:
    """
    Verify filter names are whitelisted, not just filter values.
    """
    # 列名位置无法参数化，拼进去的就是标识符；名字不校验等于留了第二个注入面
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.execute("CREATE TABLE Track (TrackId INTEGER)")
        transport = SqlTransport(connection)

        with pytest.raises(SpecError, match="unsafe filter identifier"):
            transport.send(
                TransportRequest(
                    dataset="tracks",
                    locator="Track",
                    params={"TrackId = 1 OR 1": 1},
                )
            )


def test_http_merges_extra_query_into_next_url_without_duplicate_question_mark() -> (
    None
):
    """
    Verify query credentials merge cleanly onto a ``next_url`` with a query.
    """
    # Link 翻页地址自带 ?page=2，再叠 ApiKey(query_param) 时不能拼出双问号
    transport = HttpTransport("https://api.example.com")
    request = TransportRequest(
        dataset="issues",
        locator="/issues",
        cursor=Cursor(next_url="https://api.example.com/issues?page=2"),
        extra_query={"api_key": "secret-value"},
    )

    prepared = transport.prepare(request)

    assert prepared.url == (
        "https://api.example.com/issues?page=2&api_key=secret-value"
    )
    assert prepared.url.count("?") == 1


def test_http_url_encodes_locator_placeholder_values() -> None:
    """
    Verify path template values are percent-encoded against path injection.
    """
    # 路径参数里出现 / 或 ? 时必须编码，避免篡改路径结构或注入查询串
    transport = HttpTransport("https://api.example.com")
    request = TransportRequest(
        dataset="bars",
        locator="/symbols/{symbol}/bars",
        params={"symbol": "BRK/B?admin=1"},
    )

    prepared = transport.prepare(request)

    assert prepared.url == "https://api.example.com/symbols/BRK%2FB%3Fadmin%3D1/bars"


def test_http_serializes_write_body_before_signing() -> None:
    """
    Verify HMAC signing receives serialized bytes and Content-Type on writes.
    """
    # 写载荷必须先序列化成 bytes 再签名，否则 HmacSignature 对 list[dict] 取摘要必崩
    signer = HmacSignature(Secret("top-secret"), key_id="kid-1", clock=lambda: 1000.0)
    transport = HttpTransport("https://api.example.com", signer=signer)
    request = TransportRequest(
        dataset="bars",
        locator="/bars",
        method="POST",
        body=[{"symbol": "AAA", "close": 1.5}],
    )

    prepared = transport.prepare(request)

    assert isinstance(prepared.body, bytes)
    assert prepared.headers["Content-Type"] == "application/json; charset=utf-8"
    assert prepared.headers["Authorization"].startswith("HMAC-SHA256 key_id=kid-1")
