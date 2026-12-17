################################################################################
# @Project: datainfra
# @File Path: tests/contract/support.py
# @Description: Shared fixtures for the contract suite: fake sources,
#               a loopback HTTP server and the builders named by the
#               witness registry.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-17
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from __future__ import annotations

import atexit
import json
import sqlite3
import tempfile
import threading
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from wsgiref.simple_server import WSGIRequestHandler, make_server

# Local Modules
from datainfra import (
    Cursor,
    DatasetSpec,
    Field,
    FieldType,
    Kind,
    ParamSpec,
    Plan,
    Policies,
    Query,
    Reader,
    Schema,
    Secret,
    Source,
    SourceSpec,
    Step,
    Transport,
    TransportCapabilities,
    TransportError,
    TransportRequest,
    TransportResponse,
    WriteMode,
    WriteSpec,
)
from datainfra.encoder import JsonRows
from datainfra.policy import (
    AuthManager,
    Backoff,
    Bearer,
    RetryPolicy,
    TokenBucket,
)
from datainfra.reader import ColumnsReader, CsvReader, JsonReader, RecordsReader
from datainfra.sources import CsvFileSource, RestJsonSource, RssSource, SqliteSource
from datainfra.transport import (
    CallableTransport,
    FileTransport,
    GraphqlTransport,
    HttpTransport,
    HttpxTransport,
    MemoryTransport,
    SdkTransport,
)

################################################################################
# Module Constants
################################################################################
# 契约套件共用的最小数据集：两列、一个必填参数，刚好够验证信封形状
BARS_SCHEMA: Schema = Schema(
    fields=(
        Field(name="symbol", type=FieldType.STRING, nullable=False),
        Field(name="close", type=FieldType.FLOAT),
    )
)

BARS_SPEC: DatasetSpec = DatasetSpec(
    name="equity.bars",
    kind=Kind.SERIES,
    output=BARS_SCHEMA,
    params=(ParamSpec(name="symbol", type=FieldType.STRING, required=True),),
    description="Daily close price per symbol.",
)

PAGE_ROWS: tuple[dict[str, Any], ...] = (
    {"symbol": "AAA", "close": 1.5},
    {"symbol": "BBB", "close": 2.5},
)

PAGE_COLUMNS: dict[str, tuple[Any, ...]] = {
    "symbol": ("AAA", "BBB"),
    "close": (1.5, 2.5),
}

# 本地服务第一页：一行一条，便于断言页数而不是行数
ISSUES_JSON_PAGE_1: str = json.dumps(
    [{"number": 1, "title": "first", "state": "open", "created_at": "c1"}]
)
ISSUES_JSON_PAGE_2: str = json.dumps(
    [{"number": 2, "title": "second", "state": "closed", "created_at": "c2"}]
)

# 两个 item 的 RSS，覆盖 title / link / pubDate 三列
RSS_XML: str = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    "<rss version='2.0'><channel>"
    "<item><title>Alpha</title><link>u1</link>"
    "<pubDate>Mon, 01 Dec 2026 00:00:00 GMT</pubDate></item>"
    "<item><title>Beta</title><link>u2</link>"
    "<pubDate>Tue, 02 Dec 2026 00:00:00 GMT</pubDate></item>"
    "</channel></rss>"
)

# 本地服务的路由表：路径 → 响应体
ROUTES: dict[str, str] = {
    "/issues": ISSUES_JSON_PAGE_1,
    "/issues2": ISSUES_JSON_PAGE_2,
    "/feed.xml": RSS_XML,
}

# 共享的回环服务器句柄：懒启动，session 结束时由 fixture 关闭
_SERVER: Any = None


# 见证用的最小 CSV：一行数据即可，断言不依赖行数
CSV_BARS: str = (
    "symbol,ts,open,high,low,close,volume\n"
    "AAA,2026-12-01T09:30:00+00:00,1.0,1.2,0.9,1.1,1000\n"
)

SNAPSHOT_CSV: str = "symbol,close\nOLD,9.9\n"

# 整体替换的数据集：与 append 对照，证明模式不是写死的
SNAPSHOT_SPEC: DatasetSpec = DatasetSpec(
    name="file.snapshot",
    kind=Kind.SERIES,
    output=Schema(
        fields=(
            Field(name="symbol", type=FieldType.STRING, nullable=False),
            Field(name="close", type=FieldType.FLOAT),
        )
    ),
    locator="snapshot.csv",
    write=WriteSpec(mode=WriteMode.REPLACE, max_batch_rows=10),
)


# 见证用到的临时目录：持有引用直到进程结束，避免被回收时删掉
_SCRATCH: list[tempfile.TemporaryDirectory[str]] = []

# 见证与契约用例创建的连接：必须持有引用直到进程结束，
# 否则会被提前 GC，Python 3.13+ 会为「未关闭的数据库」发 ResourceWarning
_OPEN_CONNECTIONS: list[sqlite3.Connection] = []

# 见证创建的长生命周期传输（如 HttpxTransport）：退出前统一关闭连接池
_OPEN_TRANSPORTS: list[Transport] = []


def close_connections() -> None:
    """
    Close every connection and transport handle this module handed out.

    Registered with :mod:`atexit`: a test run should not end with open handles,
    and holding the references keeps them out of the garbage collector's way
    while the tests are still using them.
    """
    # 关闭后清空，重复调用安全
    while _OPEN_TRANSPORTS:
        _OPEN_TRANSPORTS.pop().close()
    while _OPEN_CONNECTIONS:
        _OPEN_CONNECTIONS.pop().close()


def cleanup() -> None:
    """
    Close connections and remove scratch directories.

    Registered with :mod:`atexit` and run before interpreter finalisation: doing
    it later would leave ``TemporaryDirectory.__del__`` to complain while the
    process is already shutting down, which turns into a warning nobody can act
    on.
    """
    # 先吞连接再删目录：文件句柄还在时删目录在 Windows 上会失败
    close_connections()
    while _SCRATCH:
        _SCRATCH.pop().cleanup()


atexit.register(cleanup)


################################################################################
# Module Functions
################################################################################
def serve_routes(
    environ: dict[str, Any], start_response: Callable[..., Any]
) -> Iterable[bytes]:
    """
    Answer the fixture routes as a WSGI application.

    :param environ: WSGI environment of the request.
    :param start_response: WSGI callback used to send status and headers.
    :return: Response body chunks.
    """
    # 查询串不参与路由，只有路径决定响应
    path = urlparse(environ.get("PATH_INFO", "")).path

    # GraphQL POST 路由：校验标准 query/variables 结构后返回嵌套 JSON
    if environ.get("REQUEST_METHOD") == "POST" and path == "/graphql":
        length = int(environ.get("CONTENT_LENGTH") or 0)
        raw = environ["wsgi.input"].read(length) if length else b"{}"
        body_doc = json.loads(raw or b"{}")
        if "query" not in body_doc:
            error_body = json.dumps(
                {"errors": [{"message": "missing query field"}]}
            ).encode("utf-8")
            start_response(
                "200 OK",
                [
                    ("Content-Type", "application/json"),
                    ("Content-Length", str(len(error_body))),
                ],
            )
            return [error_body]
        gql_payload = json.dumps({"data": {"issues": json.loads(ISSUES_JSON_PAGE_1)}})
        encoded = gql_payload.encode("utf-8")
        start_response(
            "200 OK",
            [
                ("Content-Type", "application/json"),
                ("Content-Length", str(len(encoded))),
            ],
        )
        return [encoded]

    # 写请求走同一条路径：回执里报告收到了多少行，形状贴近真实接口
    if environ.get("REQUEST_METHOD") == "POST":
        length = int(environ.get("CONTENT_LENGTH") or 0)
        raw = environ["wsgi.input"].read(length) if length else b"[]"
        accepted = len(json.loads(raw or b"[]"))
        echoed = json.dumps({"accepted": accepted}).encode("utf-8")
        start_response(
            "201 Created",
            [
                ("Content-Type", "application/json"),
                ("Content-Length", str(len(echoed))),
            ],
        )
        return [echoed]

    body = ROUTES.get(path)
    if body is None:
        start_response("404 Not Found", [("Content-Length", "0")])
        return [b""]

    payload = body.encode("utf-8")
    content_type = "application/xml" if path.endswith(".xml") else "application/json"
    headers: list[tuple[str, str]] = [
        ("Content-Type", content_type),
        ("Content-Length", str(len(payload))),
    ]
    if path == "/issues":
        # 真实 API 的 Link 头给的是绝对 URL，这里照做
        host = environ.get("HTTP_HOST", "127.0.0.1")
        headers.append(("Link", f'<http://{host}/issues2>; rel="next"'))
    start_response("200 OK", headers)
    return [payload]


def page(rows: tuple[dict[str, Any], ...] = PAGE_ROWS) -> TransportResponse:
    """
    Build a single-page response from row mappings.

    :param rows: Row mappings to carry in the payload.
    :return: Transport response wrapping the rows.
    """
    # 行式载荷由 RecordsReader 消费
    return TransportResponse(payload=list(rows))


def records_source() -> tuple[Source, MemoryTransport]:
    """
    Build a source using the memory transport and the records reader.

    :return: Source and the transport it was built with.
    """
    # 返回传输实例，测试才能断言请求次数与关闭次数
    transport = MemoryTransport(pages=[page()])
    source = FakeSource(transport=transport, reader=RecordsReader(BARS_SCHEMA))
    return source, transport


def paged_source() -> tuple[Source, MemoryTransport]:
    """
    Build a three-step source backed by the memory transport.

    :return: Source and the transport it was built with.
    """
    # 三页对应 plan 的三步，缺一页就会暴露「计划与脚本不一致」
    transport = MemoryTransport(pages=[page(), page(), page()])
    source = PagedSource(transport=transport, reader=RecordsReader(BARS_SCHEMA))
    return source, transport


def faulted_source(error: Exception) -> tuple[Source, MemoryTransport]:
    """
    Build a source whose first request raises the given error.

    :param error: Exception raised by the scripted transport.
    :return: Source and the transport it was built with.
    """
    # 空页表加故障表：第一次调用必然抛错，用来验证错误收敛
    transport = MemoryTransport(pages=[], faults={0: error})
    source = FakeSource(transport=transport, reader=RecordsReader(BARS_SCHEMA))
    return source, transport


def source_with_reader(reader: Reader) -> tuple[Source, MemoryTransport]:
    """
    Build a source with a caller supplied reader.

    :param reader: Reader used to decode responses.
    :return: Source and the transport it was built with.
    """
    # 用于构造 schema 漂移场景：解码器报告的形状与声明不一致
    transport = MemoryTransport(pages=[page()])
    source = FakeSource(transport=transport, reader=reader)
    return source, transport


def source_with_transport(transport: Transport, *, owns: bool = False) -> Source:
    """
    Build a source over an explicitly supplied transport.

    :param transport: Transport to inject.
    :param owns: Whether the source is responsible for closing it.
    :return: Configured source.
    """
    # owns 决定 close 的归属，是「库不发明所有权模型」的直接体现
    return FakeSource(
        transport=transport,
        reader=RecordsReader(BARS_SCHEMA),
        owns_transport=owns,
    )


def chinook_connection(rows: int = 3) -> sqlite3.Connection:
    """
    Build an in-memory Chinook-like database.

    :param rows: Number of tracks to insert.
    :return: Open SQLite connection.
    """
    # 内存库没有文件生命周期，连接关闭即消失
    connection = sqlite3.connect(":memory:")
    _OPEN_CONNECTIONS.append(connection)
    connection.execute(
        "CREATE TABLE Track (TrackId INTEGER, Name TEXT, AlbumId INTEGER, "
        "UnitPrice REAL)"
    )
    connection.executemany(
        "INSERT INTO Track VALUES (?, ?, ?, ?)",
        [(index, f"t{index}", 1, 0.99) for index in range(1, rows + 1)],
    )
    return connection


def issues_spec(locator: str = "/issues") -> DatasetSpec:
    """
    Build the JSON dataset used by the HTTP witnesses.

    :param locator: Path served by the loopback fixture server.
    :return: Dataset declaration matching the fixture payload.
    """
    # 与 GITHUB_ISSUES 同形状，但 locator 指向本地路由
    return DatasetSpec(
        name="fixture.issues",
        kind=Kind.DOCUMENT,
        locator=locator,
        output=Schema(
            fields=(
                Field(name="number", type=FieldType.INTEGER, nullable=False),
                Field(name="title", type=FieldType.STRING),
                Field(name="state", type=FieldType.STRING),
                Field(name="created_at", type=FieldType.STRING),
            )
        ),
    )


def get_server() -> LocalFeedServer:
    """
    Return the shared loopback server, starting it on first use.

    :return: Running server.
    """
    # 见证构造器没有 fixture 可用，只能在模块内懒启动一个共享实例
    global _SERVER
    if _SERVER is None:
        _SERVER = LocalFeedServer().start()
    return _SERVER


def stop_server() -> None:
    """
    Stop the shared loopback server if it was started.
    """
    # 由 session 级 fixture 调用，避免端口挂到进程退出
    global _SERVER
    if _SERVER is not None:
        _SERVER.stop()
        _SERVER = None


def _bars_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the memory-plus-records witness.

    :return: Source, dataset name and parameters.
    """
    # 最基础的一组：能跑通就说明内核与信封没问题
    return records_source()[0], "equity.bars", {"symbol": "AAA"}


def _callable_records_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the callable-plus-records witness.

    :return: Source, dataset name and parameters.
    """
    # 换传输不动解码器
    transport = CallableTransport(lambda request: page())
    source = FakeSource(transport=transport, reader=RecordsReader(BARS_SCHEMA))
    return source, "equity.bars", {"symbol": "AAA"}


def _memory_columns_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the memory-plus-columns witness.

    :return: Source, dataset name and parameters.
    """
    # 换解码器不动传输
    transport = MemoryTransport(pages=[TransportResponse(payload=PAGE_COLUMNS)])
    source = FakeSource(transport=transport, reader=ColumnsReader())
    return source, "equity.bars", {"symbol": "AAA"}


def _callable_columns_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the callable-plus-columns witness.

    :return: Source, dataset name and parameters.
    """
    # 两个轴同时替换仍然可运行
    transport = CallableTransport(
        lambda request: TransportResponse(payload=PAGE_COLUMNS)
    )
    source = FakeSource(transport=transport, reader=ColumnsReader())
    return source, "equity.bars", {"symbol": "AAA"}


def _http_json_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the real-HTTP-plus-JSON witness.

    :return: Source, dataset name and parameters.
    """
    # 真走 socket，但不碰公网；显式绕过系统代理避免本机代理拦截回环地址
    server = get_server()
    transport = HttpTransport(server.base_url, proxies={})
    source = RestJsonSource(
        server.base_url, datasets=(issues_spec(),), transport=transport
    )
    return source, "fixture.issues", {}


def _http_xml_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the real-HTTP-plus-XML witness.

    :return: Source, dataset name and parameters.
    """
    # 同一台服务器换一个路由，验证 XML 解码与 HTTP 传输互不干扰
    transport = HttpTransport("", proxies={})
    source = RssSource(f"{get_server().base_url}/feed.xml", transport=transport)
    return source, "news.items", {}


def _memory_json_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the memory-plus-JSON witness.

    :return: Source, dataset name and parameters.
    """
    # 内存传输直接给文本，验证 JSON 解码不依赖 HTTP
    transport = MemoryTransport(pages=[TransportResponse(payload=ISSUES_JSON_PAGE_1)])
    source = RestJsonSource(
        "https://api.example.invalid",
        datasets=(issues_spec(),),
        transport=transport,
    )
    return source, "fixture.issues", {}


def _callable_xml_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the callable-plus-XML witness.

    :return: Source, dataset name and parameters.
    """
    # 函数即传输：调用方可以把手里的任意客户端塞进来
    transport = CallableTransport(lambda request: TransportResponse(payload=RSS_XML))
    source = RssSource("https://feed.example.invalid/rss.xml", transport=transport)
    return source, "news.items", {}


def _csv_root(files: dict[str, str]) -> Path:
    """
    Create a scratch directory holding the given CSV files.

    :param files: File name to file text.
    :return: Directory the CSV transport can be rooted at.
    """
    # 目录对象必须被持有：TemporaryDirectory 一旦被回收就会删掉整个目录
    handle = tempfile.TemporaryDirectory()
    _SCRATCH.append(handle)
    root = Path(handle.name)
    for name, content in files.items():
        (root / name).write_text(content, encoding="utf-8")
    return root


def _csv_bars_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the CSV witness that reads and appends through one transport.

    :return: Source, dataset name and parameters.
    """
    # file.bars 声明了 append，见证因此同时覆盖读与写两个方向
    source = CsvFileSource(_csv_root({"bars.csv": CSV_BARS}))
    return source, "file.bars", {}


def _csv_snapshot_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the CSV witness that replaces the file instead of appending.

    :return: Source, dataset name and parameters.
    """
    # 换一种写模式，证明同一传输能表达两种含义且行为不同
    source = CsvFileSource(
        _csv_root({"snapshot.csv": SNAPSHOT_CSV}), datasets=(SNAPSHOT_SPEC,)
    )
    return source, "file.snapshot", {}


def _sql_offset_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the SQL witness that pages in two steps.

    :return: Source, dataset name and parameters.
    """
    # 两行一页、三行数据：必然产生两次请求
    source = SqliteSource(chinook_connection(3), page_size=2)
    return source, "chinook.tracks", {}


def _sql_single_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the SQL witness that finishes in one step.

    :return: Source, dataset name and parameters.
    """
    # 页大小大于行数：一次取完，覆盖「无游标」分支
    source = SqliteSource(chinook_connection(2), page_size=10)
    return source, "chinook.tracks", {}


def _callable_records_retry_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the callable-plus-retry witness.

    :return: Source, dataset name and parameters.
    """
    # 第一次失败、第二次成功：见证重试与函数传输可以拼在一起
    state = {"failed": False}

    def handler(request: TransportRequest) -> TransportResponse:
        if not state["failed"]:
            state["failed"] = True
            raise TransportError("503", dataset=request.dataset)
        return page()

    transport = CallableTransport(handler)
    source = FakeSource(
        transport=transport,
        reader=RecordsReader(BARS_SCHEMA),
        policies=Policies(retry=_fast_retry()),
    )
    return source, "equity.bars", {"symbol": "AAA"}


def _sql_retry_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the SQL-plus-retry witness.

    :return: Source, dataset name and parameters.
    """
    # SQL 源不需要重试也能成功，但必须证明重试层不会干扰 offset 翻页
    source = SqliteSource(chinook_connection(3), page_size=2, policies=_policies())
    return source, "chinook.tracks", {}


def _sql_ratelimit_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the SQL-plus-quota witness.

    :return: Source, dataset name and parameters.
    """
    # 配额层与翻页同时存在：两页就是两次取令牌
    source = SqliteSource(
        chinook_connection(3), page_size=2, policies=Policies(rate_limit=_bucket())
    )
    return source, "chinook.tracks", {}


def _memory_records_limit_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the memory-plus-quota witness.

    :return: Source, dataset name and parameters.
    """
    # 换传输、加配额、保留行式解码
    transport = MemoryTransport(pages=[page()])
    source = FakeSource(
        transport=transport,
        reader=RecordsReader(BARS_SCHEMA),
        policies=Policies(rate_limit=_bucket()),
    )
    return source, "equity.bars", {"symbol": "AAA"}


def _http_xml_auth_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the real-HTTP-plus-XML-plus-auth witness.

    :return: Source, dataset name and parameters.
    """
    # 真连接 + XML 解码 + 认证头，三条路径同时经过；显式绕过系统代理
    transport = HttpTransport("", proxies={})
    source = RssSource(
        f"{get_server().base_url}/feed.xml",
        transport=transport,
        policies=Policies(auth=AuthManager(Bearer(Secret("witness-token")))),
    )
    return source, "news.items", {}


def _memory_json_auth_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the memory-plus-JSON-plus-auth witness.

    :return: Source, dataset name and parameters.
    """
    # 认证与解码互不依赖：内存传输也能带上认证头
    transport = MemoryTransport(pages=[TransportResponse(payload=ISSUES_JSON_PAGE_1)])
    source = RestJsonSource(
        "https://api.example.invalid",
        datasets=(issues_spec(),),
        transport=transport,
        policies=Policies(auth=AuthManager(Bearer(Secret("witness-token")))),
    )
    return source, "fixture.issues", {}


def _memory_write_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the memory-plus-write witness.

    :return: Source, dataset name and parameters.
    """
    # 可写数据集 + JSON 编码器 + 内存传输：写入路径的最小完整组合
    transport = MemoryTransport(pages=[page()])
    source = WritableBarsSource(
        transport=transport,
        reader=RecordsReader(BARS_SCHEMA),
        encoder=JsonRows(),
        policies=Policies(retry=_fast_retry()),
    )
    return source, "equity.bars", {"symbol": "AAA"}


def _callable_write_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the callable-plus-write witness.

    :return: Source, dataset name and parameters.
    """

    # 换一个传输，写入路径不变：这是编码器与传输正交的第二份证据
    def handler(request: TransportRequest) -> TransportResponse:
        # 同一函数服务读写：有载荷就是写，没有就是读
        if request.body is not None:
            return TransportResponse(payload={"ok": True})
        return page()

    transport = CallableTransport(handler)
    source = WritableBarsSource(
        transport=transport,
        reader=RecordsReader(BARS_SCHEMA),
        encoder=JsonRows(),
    )
    return source, "equity.bars", {"symbol": "AAA"}


def _file_csv_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the read-only file-plus-CSV witness.

    :return: Source, dataset name and parameters.
    """
    # 只读文件传输与 CSV 解码组合，验证 FileTransport 独立可用
    root = _csv_root({"snapshot.csv": SNAPSHOT_CSV})
    readonly = DatasetSpec(
        name="file.snapshot",
        kind=Kind.SERIES,
        output=SNAPSHOT_SPEC.output,
        locator="snapshot.csv",
    )
    source = FakeSource(
        transport=FileTransport(root),
        reader=CsvReader(),
        datasets=(readonly,),
    )
    return source, "file.snapshot", {}


def _file_json_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the read-only file-plus-JSON witness.

    :return: Source, dataset name and parameters.
    """
    # 文件传输换 JSON 解码器，证明文件传输不与 CSV 绑定
    root = _csv_root({"issues.json": ISSUES_JSON_PAGE_1})
    source = FakeSource(
        transport=FileTransport(root),
        reader=JsonReader(),
        datasets=(issues_spec(locator="issues.json"),),
    )
    return source, "fixture.issues", {}


def _sdk_records_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the SDK-plus-records witness.

    :return: Source, dataset name and parameters.
    """
    # SDK 传输与行式解码组合，证明第三方客户端适配器接入同一条管道
    transport = SdkTransport(
        lambda request: list(PAGE_ROWS),
        capabilities=TransportCapabilities(),
    )
    source = FakeSource(transport=transport, reader=RecordsReader(BARS_SCHEMA))
    return source, "equity.bars", {"symbol": "AAA"}


def _sdk_json_retry_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the SDK-plus-JSON-plus-retry witness.

    :return: Source, dataset name and parameters.
    """
    # SDK 传输 + JSON 解码 + 重试策略三轴组合
    transport = SdkTransport(
        lambda request: ISSUES_JSON_PAGE_1,
        capabilities=TransportCapabilities(),
    )
    source = RestJsonSource(
        "https://api.example.invalid",
        datasets=(issues_spec(),),
        transport=transport,
        policies=Policies(retry=_fast_retry()),
    )
    return source, "fixture.issues", {}


def _graphql_http_json_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the GraphQL-over-HTTP-plus-JSON witness.

    :return: Source, dataset name and parameters.
    """
    # 真 POST 到本地 /graphql 路由，验证 GraphqlTransport 装饰 HttpTransport
    server = get_server()
    inner = HttpTransport(server.base_url, proxies={})
    transport = GraphqlTransport(
        inner,
        query="query Issues { issues { number title state created_at } }",
        endpoint="/graphql",
    )
    source = FakeSource(
        transport=transport,
        reader=JsonReader(records_path="$.data.issues"),
        datasets=(issues_spec(),),
    )
    return source, "fixture.issues", {}


def _graphql_memory_json_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the GraphQL-over-memory-plus-JSON-plus-auth witness.

    :return: Source, dataset name and parameters.
    """
    # 离线内存传输搭配 GraphQL 装饰器与认证头，证明 POST 读不误触写分支
    gql_body = json.dumps({"data": {"issues": json.loads(ISSUES_JSON_PAGE_1)}})
    inner = MemoryTransport(pages=[TransportResponse(payload=gql_body)])
    transport = GraphqlTransport(
        inner,
        query="query Issues { issues { number title state created_at } }",
    )
    source = FakeSource(
        transport=transport,
        reader=JsonReader(records_path="$.data.issues"),
        datasets=(issues_spec(),),
        policies=Policies(auth=AuthManager(Bearer(Secret("witness-token")))),
    )
    return source, "fixture.issues", {}


def _httpx_json_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the real-httpx-plus-JSON witness.

    :return: Source, dataset name and parameters.
    """
    # 真走 httpx 连接池，显式 trust_env=False 绕过本机系统代理
    server = get_server()
    transport = HttpxTransport(server.base_url, trust_env=False)
    _OPEN_TRANSPORTS.append(transport)
    source = RestJsonSource(
        server.base_url, datasets=(issues_spec(),), transport=transport
    )
    return source, "fixture.issues", {}


def _httpx_xml_auth_witness() -> tuple[Source, str, dict[str, Any]]:
    """
    Build the real-httpx-plus-XML-plus-auth witness.

    :return: Source, dataset name and parameters.
    """
    # httpx 连接池 + XML 解码 + 认证头三轴组合
    transport = HttpxTransport("", trust_env=False)
    _OPEN_TRANSPORTS.append(transport)
    source = RssSource(
        f"{get_server().base_url}/feed.xml",
        transport=transport,
        policies=Policies(auth=AuthManager(Bearer(Secret("witness-token")))),
    )
    return source, "news.items", {}


def _fast_retry() -> RetryPolicy:
    """
    Build a retry strategy that never really sleeps.

    :return: Three attempt strategy with a flat minimal delay.
    """
    # 见证跑得快比跑得真重要：等待行为已在单测里单独验证
    return RetryPolicy(
        max_attempts=3,
        backoff=Backoff(base=0.01, max_delay=0.01, jitter=0.0),
        sleep=lambda _: None,
    )


def _bucket() -> TokenBucket:
    """
    Build a quota gate wide enough to never block a witness.

    :return: Bucket allowing plenty of requests per second.
    """
    # 见证关心的是「装配得起来」，不是「真的限速」
    return TokenBucket(rate=1000.0, burst=1000)


def _policies() -> Policies:
    """
    Build a policy bundle with retry and quota but no credentials.

    :return: Policy bundle ready to assemble a source.
    """
    # 供 SQL 见证复用，避免每处重复拼装
    return Policies(retry=_fast_retry(), rate_limit=_bucket())


def witness_builders() -> dict[str, Callable[[], tuple[Source, str, dict[str, Any]]]]:
    """
    Map every witness name to the builder that exercises it.

    :return: Witness name to zero-argument builder.
    """
    # 登记表与实际可运行的构造器同源，登记表因此无法偏离现实
    return {
        "w_memory_records": _bars_witness,
        "w_callable_records": _callable_records_witness,
        "w_memory_columns": _memory_columns_witness,
        "w_callable_columns": _callable_columns_witness,
        "w_http_json": _http_json_witness,
        "w_http_xml": _http_xml_witness,
        "w_memory_json": _memory_json_witness,
        "w_callable_xml": _callable_xml_witness,
        "w_sql_offset": _sql_offset_witness,
        "w_sql_single": _sql_single_witness,
        "w_callable_records_retry": _callable_records_retry_witness,
        "w_sql_retry": _sql_retry_witness,
        "w_sql_ratelimit": _sql_ratelimit_witness,
        "w_memory_records_limit": _memory_records_limit_witness,
        "w_http_xml_auth": _http_xml_auth_witness,
        "w_memory_json_auth": _memory_json_auth_witness,
        "w_memory_write": _memory_write_witness,
        "w_callable_write": _callable_write_witness,
        "w_csv_bars": _csv_bars_witness,
        "w_csv_snapshot": _csv_snapshot_witness,
        "w_file_csv": _file_csv_witness,
        "w_file_json": _file_json_witness,
        "w_sdk_records": _sdk_records_witness,
        "w_sdk_json_retry": _sdk_json_retry_witness,
        "w_graphql_http_json": _graphql_http_json_witness,
        "w_graphql_memory_json": _graphql_memory_json_witness,
        "w_httpx_json": _httpx_json_witness,
        "w_httpx_xml_auth": _httpx_xml_auth_witness,
    }


################################################################################
# Module Classes
################################################################################
class _QuietHandler(WSGIRequestHandler):
    """
    Request handler that swallows access logs.
    """

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def log_message(self, format: str, *args: Any) -> None:
        """
        Drop the per-request log line.

        :param format: Format string supplied by the base class.
        :param args: Format arguments.
        """
        # 测试输出里不需要访问日志
        return


class LocalFeedServer:
    """
    Serve the fixture routes on loopback, in a background thread.

    Contract tests must not reach the public internet, but a witness for the
    HTTP transport has to perform real HTTP. A loopback server gives both: a
    genuine socket and a deterministic body.

    :param port: Port to bind, ``0`` asks the OS for a free one.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(self, port: int = 0) -> None:
        """
        Create the server without starting it.

        :param port: Port to bind, ``0`` asks the OS for a free one.
        """
        # 端口 0 让内核挑一个空闲端口，测试之间不会互相踩
        self._server = make_server(
            "127.0.0.1", port, serve_routes, handler_class=_QuietHandler
        )
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def start(self) -> LocalFeedServer:
        """
        Start serving in the background.

        :return: This server, for chaining.
        """
        # daemon 线程保证测试进程退出时不会挂住
        self._thread.start()
        return self

    def stop(self) -> None:
        """
        Stop serving and close the socket.
        """
        # shutdown 会阻塞到 serve_forever 返回，之后才能安全关闭
        self._server.shutdown()
        self._server.server_close()

    ############################################################################
    # Utility Methods
    ############################################################################
    @property
    def base_url(self) -> str:
        """
        Return the root URL of the server.

        :return: URL such as ``http://127.0.0.1:50001``.
        """
        # 端口在绑定时才确定，只能在启动后读取
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"


class WritableBarsSource(Source):
    """
    Source whose dataset accepts upserts, used to witness the write pipeline.

    Declares a key so the mode is idempotent: the witness then also proves a
    write composes with retries.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    spec = SourceSpec(id="writable", description="Writable source for tests.")
    datasets = (
        DatasetSpec(
            name="equity.bars",
            kind=Kind.SERIES,
            output=BARS_SCHEMA,
            params=(ParamSpec(name="symbol", type=FieldType.STRING, required=True),),
            description="Daily close price per symbol.",
            write=WriteSpec(
                mode=WriteMode.UPSERT, max_batch_rows=2, key_fields=("symbol",)
            ),
        ),
    )


class FakeSource(Source):
    """
    Minimal source used by the contract suite.

    It declares one dataset and overrides nothing: every behaviour under test
    comes from the kernel.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    spec = SourceSpec(id="fake", description="In-memory source for tests.")
    datasets = (BARS_SPEC,)


class PagedSource(Source):
    """
    Source whose plan spans three steps, to exercise the request loop.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    spec = SourceSpec(id="paged", description="Three step source for tests.")
    datasets = (BARS_SPEC,)

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def plan(self, query: Query, spec: DatasetSpec) -> Plan:
        """
        Return a fixed three-step plan.

        :param query: Validated query.
        :param spec: Declaration of the target dataset.
        :return: Plan with three steps and distinct cursors.
        """
        # 三步各带不同游标，用来验证游标确实被传给传输而不是凭空生成
        return Plan(
            steps=(
                Step(index=0, cursor=Cursor(token="t1")),
                Step(index=1, cursor=Cursor(token="t2")),
                Step(index=2, cursor=Cursor(token="t3")),
            )
        )
