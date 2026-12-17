################################################################################
# @Project: datainfra
# @File Path: tests/unit/test_v090_features.py
# @Description: Unit and loopback tests for v0.9.0 features: 2D pagination,
#               MemoryTransport POST reads, GraphqlTransport, nested dot-path
#               field_map with nullable missing-key tolerance, and
#               HttpxTransport.
# @Creation Date: 2026-12-17
# @Last Update: 2026-12-17
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import json
import sys
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any
from urllib.parse import parse_qs, urlsplit
from wsgiref.simple_server import WSGIRequestHandler, make_server

# Third-Party Libraries
import pytest

# Local Modules
from datainfra import (
    AuthError,
    Cursor,
    DatasetSpec,
    DecodeError,
    Field,
    FieldType,
    Kind,
    PageLimitError,
    ParamSpec,
    Plan,
    Query,
    RateLimitError,
    Schema,
    Secret,
    Source,
    SourceSpec,
    SpecError,
    Step,
    TransportError,
    TransportRequest,
    TransportResponse,
)
from datainfra.policy import HmacSignature
from datainfra.reader import JsonReader, RecordsReader
from datainfra.sources import RestJsonSource
from datainfra.transport import (
    GraphqlTransport,
    HttpTransport,
    HttpxTransport,
    MemoryTransport,
    OffsetPaging,
    TokenPaging,
)
from datainfra.transport.httpx import _check_redirect

################################################################################
# Module Constants
################################################################################
MATCH_SCHEMA: Schema = Schema(
    fields=(
        Field(name="match_id", type=FieldType.STRING, nullable=False),
        Field(name="home_id", type=FieldType.STRING),
        Field(name="venue", type=FieldType.STRING),
    )
)

MATCH_SPEC: DatasetSpec = DatasetSpec(
    name="hkjc.matches",
    kind=Kind.DOCUMENT,
    locator="matchList",
    output=MATCH_SCHEMA,
    params=(
        ParamSpec(name="start_date", type=FieldType.STRING, required=True),
        ParamSpec(name="end_date", type=FieldType.STRING, required=True),
    ),
)

ROW_SCHEMA: Schema = Schema(
    fields=(
        Field(name="id", type=FieldType.INTEGER, nullable=False),
        Field(name="label", type=FieldType.STRING),
    )
)

ROW_SPEC: DatasetSpec = DatasetSpec(
    name="demo.rows",
    kind=Kind.DOCUMENT,
    locator="/rows",
    output=ROW_SCHEMA,
    params=(ParamSpec(name="window", type=FieldType.STRING),),
)


################################################################################
# Module Functions
################################################################################
@contextmanager
def _wsgi_server(
    app: Callable[[dict[str, Any], Callable[..., Any]], Iterable[bytes]],
) -> Iterator[str]:
    """
    Run a quiet loopback WSGI server and yield its base URL.

    :param app: WSGI callable answering test requests.
    :return: Context manager yielding ``http://127.0.0.1:<port>``.
    """
    # 端口 0 交由系统分配，用例退出时自动关停释放端口
    server = make_server("127.0.0.1", 0, app, handler_class=_QuietHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    try:
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()


def test_2d_pagination_exhausts_each_window_cursor_with_step_params() -> None:
    """
    Verify multi-step plans follow each step's cursor while keeping its params.
    """
    # 两个时间窗，每窗两页：内核必须保留每窗的 Step.params 直到该窗游标耗尽
    pages = [
        TransportResponse(
            payload=[{"id": 1, "label": "w1-p1"}], cursor=Cursor(token="w1-p2")
        ),
        TransportResponse(payload=[{"id": 2, "label": "w1-p2"}], cursor=None),
        TransportResponse(
            payload=[{"id": 3, "label": "w2-p1"}], cursor=Cursor(token="w2-p2")
        ),
        TransportResponse(payload=[{"id": 4, "label": "w2-p2"}], cursor=None),
    ]
    transport = MemoryTransport(pages=pages)
    source = _TwoWindowSource(transport=transport, reader=RecordsReader())

    batch = source.fetch("demo.rows")

    assert [row.values for row in batch.rows] == [
        (1, "w1-p1"),
        (2, "w1-p2"),
        (3, "w2-p1"),
        (4, "w2-p2"),
    ]
    assert batch.provenance.physical_requests == 4
    assert [
        (req.step, req.params["window"], req.cursor) for req in transport.requests
    ] == [
        (0, "2026-01", None),
        (1, "2026-01", Cursor(token="w1-p2")),
        (2, "2026-02", None),
        (3, "2026-02", Cursor(token="w2-p2")),
    ]


def test_2d_pagination_enforces_max_steps_across_windows() -> None:
    """
    Verify ``max_steps`` bounds total requests across both cursors and windows.
    """
    # 第一个窗口耗尽游标后恰好用满 max_steps=2，切到第二个窗口前必须触发上限错误
    pages = [
        TransportResponse(payload=[{"id": 1, "label": "a"}], cursor=Cursor(token="p2")),
        TransportResponse(payload=[{"id": 2, "label": "b"}], cursor=None),
        TransportResponse(payload=[{"id": 3, "label": "c"}], cursor=None),
    ]
    transport = MemoryTransport(pages=pages)
    source = _TwoWindowSource(transport=transport, reader=RecordsReader(), max_steps=2)

    with pytest.raises(PageLimitError, match="max_steps=2"):
        source.fetch("demo.rows")

    assert transport.request_count == 2


def test_memory_transport_serves_post_read_body_without_mode() -> None:
    """
    Verify ``MemoryTransport`` treats empty-mode body requests as reads.
    """
    # POST 读请求带 body 但 mode 为空，不应误走 _accept 写路径
    transport = MemoryTransport(pages=[TransportResponse(payload={"ok": True})])

    read_resp = transport.send(
        TransportRequest(
            dataset="gql",
            method="POST",
            body={"query": "{ ping }"},
        )
    )
    write_resp = transport.send(
        TransportRequest(
            dataset="gql",
            method="POST",
            body={"rows": [{"id": 1}]},
            mode="append",
        )
    )

    assert read_resp.payload == {"ok": True}
    assert write_resp.payload == {"accepted": 1}
    assert len(transport.requests) == 2
    assert len(transport.writes) == 1


def test_graphql_transport_validates_query_config() -> None:
    """
    Verify ``GraphqlTransport`` rejects missing or blank query strings.
    """
    inner = MemoryTransport(pages=[])

    with pytest.raises(SpecError, match="requires 'query' or 'queries'"):
        GraphqlTransport(inner)
    with pytest.raises(SpecError, match="non-empty"):
        GraphqlTransport(inner, query="   ")
    with pytest.raises(SpecError, match="non-empty"):
        GraphqlTransport(inner, queries={"matches": "  "})


def test_graphql_transport_payload_and_operation_resolution() -> None:
    """
    Verify query selection, optional ``operationName``, and variable forwarding.
    """
    inner = MemoryTransport(
        pages=[
            TransportResponse(payload='{"data": {"rows": []}}'),
            TransportResponse(payload='{"data": {"rows": []}}'),
        ]
    )
    gql = GraphqlTransport(
        inner,
        queries={"matchList": "query Matches($s: String) { matches(s: $s) { id } }"},
        operation_names={"matchList": "Matches"},
        query="query Fallback { ok }",
    )

    gql.send(
        TransportRequest(
            dataset="hkjc.matches",
            locator="matchList",
            params={"s": "2026-01-01", "opt": None},
            headers={"Authorization": "Bearer tok"},
            step=0,
        )
    )
    gql.send(
        TransportRequest(
            dataset="other",
            locator="other",
            params={"a": 1},
            step=1,
        )
    )

    first, second = inner.requests
    assert first.method == "POST"
    assert first.params == {}
    assert first.headers == {"Authorization": "Bearer tok"}
    assert first.body == {
        "query": "query Matches($s: String) { matches(s: $s) { id } }",
        "variables": {"s": "2026-01-01", "opt": None},
        "operationName": "Matches",
    }
    assert second.body == {
        "query": "query Fallback { ok }",
        "variables": {"a": 1},
    }
    assert "operationName" not in second.body


def test_graphql_transport_missing_query_and_cursor_without_builder() -> None:
    """
    Verify unmatched locators and unhandled cursors raise ``SpecError``.
    """
    inner = MemoryTransport(pages=[TransportResponse(payload="{}")])
    gql_multi = GraphqlTransport(inner, queries={"only": "{ a }"})
    with pytest.raises(SpecError, match="no GraphQL query configured"):
        gql_multi.send(TransportRequest(dataset="other", locator="missing"))

    gql_default = GraphqlTransport(inner, query="{ a }")
    with pytest.raises(SpecError, match="variables_builder"):
        gql_default.send(TransportRequest(dataset="d", cursor=Cursor(offset=20)))


def test_graphql_transport_raises_on_http_200_errors() -> None:
    """
    Verify non-empty GraphQL ``errors`` arrays raise non-retryable errors.
    """
    # 超过 3 条错误时截断摘要，且兼容非字典条目
    payload = json.dumps(
        {
            "data": None,
            "errors": [
                {"message": "bad variable"},
                {"message": "field denied"},
                "raw-error",
                {"message": "fourth"},
            ],
        }
    )
    gql = GraphqlTransport(
        MemoryTransport(pages=[TransportResponse(payload=payload)]),
        query="{ matches { id } }",
    )

    pattern = r"bad variable; field denied; raw-error.*\(\+1 more\)"
    with pytest.raises(TransportError, match=pattern) as captured:
        gql.send(TransportRequest(dataset="hkjc.matches"))

    assert captured.value.retryable is False


def test_graphql_transport_passes_non_json_and_respects_close_ownership() -> None:
    """
    Verify invalid JSON passes through to the reader and ``owns_inner`` works.
    """
    inner = MemoryTransport(pages=[TransportResponse(payload="not-json")])
    not_owned = GraphqlTransport(inner, query="{ a }", owns_inner=False)
    assert not_owned.send(TransportRequest(dataset="d")).payload == "not-json"
    not_owned.close()
    assert inner.close_count == 0

    owned = GraphqlTransport(inner, query="{ a }", owns_inner=True)
    owned.close()
    assert inner.close_count == 1


def test_graphql_2d_pagination_and_nested_reader_end_to_end() -> None:
    """
    Exercise HKJC-style 2D window x index pagination over GraphQL + HttpTransport.
    """
    # 模拟真实场景：2 个日期窗 × 每窗按 startIndex/endIndex 翻页 + 嵌套对象与可空缺键
    seen_bodies: list[dict[str, Any]] = []
    seen_paths: list[str] = []

    def app(
        environ: dict[str, Any], start_response: Callable[..., Any]
    ) -> Iterable[bytes]:
        seen_paths.append(environ["PATH_INFO"])
        length = int(environ.get("CONTENT_LENGTH") or 0)
        body = json.loads(environ["wsgi.input"].read(length))
        seen_bodies.append(body)
        vars_ = body["variables"]
        start_date = vars_["startDate"]
        start_idx = vars_["startIndex"]
        if start_date == "2026-01-01" and start_idx == 1:
            doc = {
                "data": {
                    "matchNumByDate": {"total": 2},
                    "matches": [
                        {
                            "id": "M1",
                            "homeTeam": {"id": "H1"},
                            "venue": "Sha Tin",
                        }
                    ],
                }
            }
        elif start_date == "2026-01-01" and start_idx == 2:
            doc = {
                "data": {
                    "matchNumByDate": {"total": 2},
                    "matches": [{"id": "M2", "homeTeam": None}],
                }
            }
        else:
            doc = {
                "data": {
                    "matchNumByDate": {"total": 1},
                    "matches": [
                        {
                            "id": "M3",
                            "homeTeam": {"id": "H3"},
                        }
                    ],
                }
            }
        raw = json.dumps(doc).encode("utf-8")
        start_response(
            "200 OK",
            [("Content-Type", "application/json"), ("Content-Length", str(len(raw)))],
        )
        return [raw]

    def build_vars(request: TransportRequest) -> Mapping[str, Any]:
        start_index = (
            request.cursor.offset
            if request.cursor is not None and request.cursor.offset is not None
            else 1
        )
        return {
            "startDate": request.params["start_date"],
            "endDate": request.params["end_date"],
            "startIndex": start_index,
            "endIndex": start_index,
        }

    def extract_cursor(
        doc: Mapping[str, Any], request: TransportRequest
    ) -> Cursor | None:
        total = doc["data"]["matchNumByDate"]["total"]
        current = (
            request.cursor.offset
            if request.cursor is not None and request.cursor.offset is not None
            else 1
        )
        return Cursor(offset=current + 1) if current < total else None

    with _wsgi_server(app) as base_url:
        # 尾部斜杠由 base_url + endpoint="" 精确保留，贴合 HKJC 端点要求
        http_transport = HttpTransport(f"{base_url}/graphql/base/", proxies={})
        gql_transport = GraphqlTransport(
            http_transport,
            queries={"matchList": "query matchList { matches { id } }"},
            operation_names={"matchList": "matchList"},
            variables_builder=build_vars,
            cursor_extractor=extract_cursor,
        )
        source = _HkjcDemoSource(
            transport=gql_transport,
            reader=JsonReader(
                records_path="$.data.matches",
                field_map={"match_id": "id", "home_id": "homeTeam.id"},
                missing_nullable_as_none=True,
            ),
        )

        batch = source.fetch(
            "hkjc.matches", start_date="2026-01-01", end_date="2026-02-28"
        )

    assert seen_paths == ["/graphql/base/", "/graphql/base/", "/graphql/base/"]
    assert [row.values for row in batch.rows] == [
        ("M1", "H1", "Sha Tin"),
        ("M2", None, None),
        ("M3", "H3", None),
    ]
    assert [body["variables"] for body in seen_bodies] == [
        {
            "startDate": "2026-01-01",
            "endDate": "2026-01-31",
            "startIndex": 1,
            "endIndex": 1,
        },
        {
            "startDate": "2026-01-01",
            "endDate": "2026-01-31",
            "startIndex": 2,
            "endIndex": 2,
        },
        {
            "startDate": "2026-02-01",
            "endDate": "2026-02-28",
            "startIndex": 1,
            "endIndex": 1,
        },
    ]


def test_mapping_dot_path_and_missing_nullable_rules() -> None:
    """
    Verify nested dot paths, literal dotted keys, nulls, and strictness defaults.
    """
    # 1. 嵌套点路径与字面含点号键名共存，字面键名优先
    schema = Schema(
        fields=(
            Field(name="id", type=FieldType.STRING, nullable=False),
            Field(name="nested", type=FieldType.STRING),
            Field(name="literal", type=FieldType.INTEGER),
        )
    )
    spec = DatasetSpec(name="nested", kind=Kind.DOCUMENT, output=schema)
    reader = RecordsReader(
        field_map={"nested": "a.b.c", "literal": "x.y"},
        missing_nullable_as_none=True,
    )
    page = reader.decode(
        TransportResponse(
            payload=[
                {"id": "1", "a": {"b": {"c": "ok"}}, "x.y": 7},
                {"id": "2", "a": None},
                {"id": "3", "a": {"b": {}}},
            ]
        ),
        spec,
    )
    assert [row.values for row in page.rows] == [
        ("1", "ok", 7),
        ("2", None, None),
        ("3", None, None),
    ]

    # 2. 即使开启 missing_nullable_as_none，非空列缺失仍必须失败
    with pytest.raises(DecodeError, match="missing key 'id'"):
        reader.decode(TransportResponse(payload=[{"a": {"b": {"c": "ok"}}}]), spec)

    # 3. 中间层不是映射也不是 None 时立即报 DecodeError，不静默当缺键
    with pytest.raises(DecodeError, match="expected mapping before 'b'"):
        reader.decode(TransportResponse(payload=[{"id": "1", "a": "not-a-dict"}]), spec)

    # 4. 默认严格模式（missing_nullable_as_none=False）缺可空键仍报 DecodeError
    strict_reader = JsonReader(field_map={"nested": "a.b.c"})
    with pytest.raises(DecodeError, match="missing key 'a.b.c'"):
        strict_reader.decode(
            TransportResponse(payload='[{"id": "1", "literal": 1}]'), spec
        )

    # 5. 非空列遇到中间对象为 None 时，DecodedPage 校验捕获 None 并抛 DecodeError
    non_null_schema = Schema(
        fields=(Field(name="home_id", type=FieldType.STRING, nullable=False),)
    )
    non_null_spec = DatasetSpec(
        name="strict_nested", kind=Kind.DOCUMENT, output=non_null_schema
    )
    with pytest.raises(DecodeError, match="non-nullable column 'home_id'"):
        RecordsReader(field_map={"home_id": "homeTeam.id"}).decode(
            TransportResponse(payload=[{"homeTeam": None}]), non_null_spec
        )

    # 6. 空段点路径在严格模式下视作缺键
    with pytest.raises(DecodeError, match="missing key 'a..b'"):
        RecordsReader(field_map={"nested": "a..b"}).decode(
            TransportResponse(payload=[{"id": "1", "literal": 1}]), spec
        )


def test_rest_json_source_wires_missing_nullable_as_none() -> None:
    """
    Verify ``RestJsonSource`` forwards ``missing_nullable_as_none`` to ``JsonReader``.
    """
    transport = MemoryTransport(pages=[TransportResponse(payload='[{"id": 1}]')])
    source = RestJsonSource(
        "https://api.example.invalid",
        datasets=(ROW_SPEC,),
        transport=transport,
        missing_nullable_as_none=True,
    )

    batch = source.fetch("demo.rows")

    assert [row.values for row in batch.rows] == [(1, None)]


def test_httpx_transport_validation_and_missing_package(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify ``HttpxTransport`` constructor guards and helpful missing-extra error.

    :param monkeypatch: Pytest fixture used to simulate a missing ``httpx``
        package.
    """
    with pytest.raises(SpecError, match="http or https"):
        HttpxTransport("file:///tmp/x")
    with pytest.raises(SpecError, match="timeout"):
        HttpxTransport("https://api.example.com", timeout=0)
    with pytest.raises(SpecError, match="max_redirects"):
        HttpxTransport("https://api.example.com", max_redirects=-1)

    # 构造不触发 import httpx，直到首次 send() 才报错并指引安装 datainfra[httpx]
    monkeypatch.setitem(sys.modules, "httpx", None)
    transport = HttpxTransport("https://api.example.com")
    with pytest.raises(TransportError, match=r"datainfra\[httpx\]") as captured:
        transport.send(TransportRequest(dataset="demo", locator="/items"))
    assert captured.value.retryable is False


def test_httpx_transport_loopback_paging_writes_and_signing() -> None:
    """
    Verify ``HttpxTransport`` handles offset/token paging, POST writes, and signing.
    """
    pytest.importorskip("httpx")
    seen_sigs: list[str] = []

    def app(
        environ: dict[str, Any], start_response: Callable[..., Any]
    ) -> Iterable[bytes]:
        path = environ["PATH_INFO"]
        query = parse_qs(environ.get("QUERY_STRING", ""))
        if environ.get("HTTP_AUTHORIZATION"):
            seen_sigs.append(environ["HTTP_AUTHORIZATION"])

        if environ["REQUEST_METHOD"] == "POST" and path == "/write":
            length = int(environ.get("CONTENT_LENGTH") or 0)
            body = json.loads(environ["wsgi.input"].read(length))
            raw = json.dumps({"accepted": len(body)}).encode("utf-8")
            start_response("201 Created", [("Content-Type", "application/json")])
            return [raw]

        if path == "/offset":
            offset = int(query.get("offset", ["0"])[0])
            rows = (
                [{"id": 1, "label": "a"}, {"id": 2, "label": "b"}]
                if offset == 0
                else [{"id": 3, "label": "c"}]
            )
            raw = json.dumps({"data": rows}).encode("utf-8")
            start_response("200 OK", [("Content-Type", "application/json")])
            return [raw]

        if path == "/token":
            cursor = query.get("cursor", [""])[0]
            doc = (
                {"items": [{"id": 1, "label": "a"}], "next": "p2"}
                if not cursor
                else {"items": [{"id": 2, "label": "b"}], "next": None}
            )
            raw = json.dumps(doc).encode("utf-8")
            start_response("200 OK", [("Content-Type", "application/json")])
            return [raw]

        start_response("404 Not Found", [])
        return [b"missing"]

    with _wsgi_server(app) as base_url:
        # 1. OffsetPaging + HmacSignature
        signer = HmacSignature(Secret("k"), key_id="kid")
        offset_transport = HttpxTransport(
            base_url,
            trust_env=False,
            signer=signer,
            paging=OffsetPaging(page_size=2, records_path="$.data"),
        )
        try:
            offset_spec = DatasetSpec(
                name="offset.rows",
                kind=Kind.DOCUMENT,
                locator="/offset",
                output=ROW_SCHEMA,
            )
            source = RestJsonSource(
                base_url,
                datasets=(offset_spec,),
                records_path="$.data",
                transport=offset_transport,
            )
            batch = source.fetch("offset.rows")
            assert [row.values for row in batch.rows] == [
                (1, "a"),
                (2, "b"),
                (3, "c"),
            ]
            assert len(seen_sigs) == 2

            # POST 写请求同样通过同一个连接池发送
            resp = offset_transport.send(
                TransportRequest(
                    dataset="w",
                    locator="/write",
                    method="POST",
                    body=[{"id": 1}],
                    mode="append",
                )
            )
            assert resp.status == 201
            assert json.loads(resp.payload) == {"accepted": 1}
        finally:
            offset_transport.close()
            # 幂等关闭验证
            offset_transport.close()

        # 2. TokenPaging
        token_transport = HttpxTransport(
            base_url,
            trust_env=False,
            paging=TokenPaging(token_param="cursor", token_path="$.next"),
        )
        try:
            token_spec = DatasetSpec(
                name="token.rows",
                kind=Kind.DOCUMENT,
                locator="/token",
                output=ROW_SCHEMA,
            )
            source2 = RestJsonSource(
                base_url,
                datasets=(token_spec,),
                records_path="$.items",
                transport=token_transport,
            )
            batch2 = source2.fetch("token.rows")
            assert [row.values for row in batch2.rows] == [(1, "a"), (2, "b")]
        finally:
            token_transport.close()


def test_httpx_transport_redirects_errors_and_client_ownership() -> None:
    """
    Verify redirect security guards, HTTP error mapping, and client ownership.
    """
    httpx = pytest.importorskip("httpx")
    seen_methods: list[str] = []

    def app(
        environ: dict[str, Any], start_response: Callable[..., Any]
    ) -> Iterable[bytes]:
        path = environ["PATH_INFO"]
        seen_methods.append(f"{environ['REQUEST_METHOD']} {path}")
        if path == "/redir-same":
            start_response("303 See Other", [("Location", "/target")])
            return [b""]
        if path == "/target":
            start_response("200 OK", [("Content-Type", "application/json")])
            return [b'{"ok": true}']
        if path == "/redir-cross":
            start_response(
                "302 Found", [("Location", "https://evil.example.com/steal")]
            )
            return [b""]
        if path == "/redir-file":
            start_response("302 Found", [("Location", "file:///etc/passwd")])
            return [b""]
        if path == "/redir-loop":
            start_response("302 Found", [("Location", "/redir-loop")])
            return [b""]
        if path == "/401":
            start_response("401 Unauthorized", [])
            return [b"expired token"]
        if path == "/429":
            start_response("429 Too Many Requests", [("Retry-After", "1.5")])
            return [b"slow down"]
        if path == "/503":
            start_response("503 Service Unavailable", [])
            return [b"upstream down"]
        if path == "/400":
            start_response("400 Bad Request", [])
            return [b"invalid param"]
        if path == "/bad-charset":
            start_response("200 OK", [("Content-Type", "text/plain; charset=utf-8")])
            return [b"\xff\xfe"]
        start_response("404 Not Found", [])
        return [b""]

    # https -> http 降级重定向单独用 _check_redirect 单元测试覆盖
    with pytest.raises(TransportError, match="https-to-http") as downgrade:
        _check_redirect("https://api.example.com/a", "http://api.example.com/b", "d")
    assert downgrade.value.retryable is False

    # 明文凭据到公网主机必须在发出请求前被拦截
    plain = HttpxTransport("http://api.example.com", trust_env=False)
    with pytest.raises(SpecError, match="plain http"):
        plain.prepare(
            TransportRequest(
                dataset="d", locator="/x", headers={"Authorization": "Bearer secret"}
            )
        )

    with _wsgi_server(app) as base_url:
        # 注入外部 httpx.Client：close() 不得关闭调用方持有的客户端
        injected_client = httpx.Client(trust_env=False, follow_redirects=False)
        transport = HttpxTransport(
            base_url,
            client=injected_client,
            max_redirects=2,
        )
        try:
            # 1. 同源 303 重定向：POST 转为 GET 并丢弃 body
            resp = transport.send(
                TransportRequest(
                    dataset="d",
                    locator="/redir-same",
                    method="POST",
                    body={"x": 1},
                )
            )
            assert json.loads(resp.payload) == {"ok": True}
            assert seen_methods[-2:] == ["POST /redir-same", "GET /target"]

            # 2. 跨主机重定向拒绝
            with pytest.raises(TransportError, match="cross-host") as cross:
                transport.send(TransportRequest(dataset="d", locator="/redir-cross"))
            assert cross.value.retryable is False

            # 3. 非 http(s) 重定向拒绝
            with pytest.raises(TransportError, match="refusing redirect") as bad_scheme:
                transport.send(TransportRequest(dataset="d", locator="/redir-file"))
            assert bad_scheme.value.retryable is False

            # 4. 重定向环路超出 max_redirects
            with pytest.raises(TransportError, match="too many redirects") as loop_err:
                transport.send(TransportRequest(dataset="d", locator="/redir-loop"))
            assert loop_err.value.retryable is False

            # 5. 状态码映射与错误摘要
            with pytest.raises(AuthError, match="expired token"):
                transport.send(TransportRequest(dataset="d", locator="/401"))
            with pytest.raises(RateLimitError, match="slow down") as rate_err:
                transport.send(TransportRequest(dataset="d", locator="/429"))
            assert rate_err.value.retry_after == 1.5
            with pytest.raises(TransportError, match="upstream down") as retry_err:
                transport.send(TransportRequest(dataset="d", locator="/503"))
            assert retry_err.value.retryable is True
            with pytest.raises(TransportError, match="invalid param") as bad_req:
                transport.send(TransportRequest(dataset="d", locator="/400"))
            assert bad_req.value.retryable is False

            # 6. 字符集解码失败映射为 DecodeError
            with pytest.raises(DecodeError, match="cannot decode body"):
                transport.send(TransportRequest(dataset="d", locator="/bad-charset"))

            # 7. close() 不关闭外部注入的 client
            transport.close()
            assert injected_client.is_closed is False
        finally:
            injected_client.close()

    # 8. 网络层失败（端口已关闭）收敛为可重试 TransportError
    dead_port = urlsplit(base_url).port
    broken = HttpxTransport(
        f"http://127.0.0.1:{dead_port}", trust_env=False, timeout=2.0
    )
    try:
        with pytest.raises(TransportError, match="http request failed"):
            broken.send(TransportRequest(dataset="d", locator="/target"))
    finally:
        broken.close()


################################################################################
# Module Classes
################################################################################
class _QuietHandler(WSGIRequestHandler):
    """
    WSGI request handler suppressing per-request stderr logs.
    """

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def log_message(self, format: str, *args: Any) -> None:
        """
        Drop access log lines during tests.

        :param format: Log format string.
        :param args: Log format arguments.
        """
        # 测试中静默访问日志，避免刷屏
        return


class _TwoWindowSource(Source):
    """
    Test source combining two static window steps with per-step cursor paging.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    spec = SourceSpec(id="two_window", description="2D pagination test source.")
    datasets = (ROW_SPEC,)

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self,
        *,
        transport: Any,
        reader: Any,
        max_steps: int = 10,
    ) -> None:
        """
        Store the maximum step ceiling and wire ports.

        :param transport: Underlying transport.
        :param reader: Response reader.
        :param max_steps: Request ceiling across windows and cursors.
        """
        # 将上限保存到实例，用于测试跨窗口总步数保护
        super().__init__(transport=transport, reader=reader)
        self._max_steps = max_steps

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def plan(self, query: Query, spec: DatasetSpec) -> Plan:
        """
        Emit two static window steps with ``follow_cursor=True``.

        :param query: Validated query.
        :param spec: Dataset declaration.
        :return: Two-window plan that follows cursors inside each window.
        """
        # 两个静态时间窗均携带各自 Step.params，测试每窗独立追游标
        return Plan(
            steps=(
                Step(index=0, params={"window": "2026-01"}),
                Step(index=1, params={"window": "2026-02"}),
            ),
            follow_cursor=True,
            max_steps=self._max_steps,
        )


class _HkjcDemoSource(Source):
    """
    Minimal source demonstrating HKJC-style 2D window x cursor GraphQL fetching.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    spec = SourceSpec(id="hkjc_demo", description="HKJC 2D GraphQL demo source.")
    datasets = (MATCH_SPEC,)

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def plan(self, query: Query, spec: DatasetSpec) -> Plan:
        """
        Split the requested range into two monthly slices with cursor following.

        :param query: Validated query.
        :param spec: Dataset declaration.
        :return: Two-slice plan with ``follow_cursor=True``.
        """
        # 模拟 31 天时间窗切片与窗内 startIndex/endIndex 游标组合
        return Plan(
            steps=(
                Step(
                    index=0,
                    params={"start_date": "2026-01-01", "end_date": "2026-01-31"},
                ),
                Step(
                    index=1,
                    params={"start_date": "2026-02-01", "end_date": "2026-02-28"},
                ),
            ),
            follow_cursor=True,
            max_steps=20,
        )
