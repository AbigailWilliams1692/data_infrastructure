################################################################################
# @Project: datainfra
# @File Path: tests/contract/fakes.py
# @Description: Class fixtures for the contract suite: a loopback WSGI
#               server and two minimal sources.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from typing import Any
from urllib.parse import urlparse
from wsgiref.simple_server import WSGIRequestHandler, make_server

# Local Modules
from datainfra import (
    Cursor,
    DatasetSpec,
    Plan,
    Query,
    Source,
    SourceSpec,
    Step,
)

################################################################################
# Module Constants
################################################################################
# 本地服务的路由表：路径 → 响应体，由 support.py 填充
ROUTES: dict[str, str] = {}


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


class PagedSource(Source):
    """
    Source whose plan spans three steps, to exercise the request loop.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    spec = SourceSpec(id="paged", description="Three step source for tests.")
    datasets: tuple[DatasetSpec, ...] = ()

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
