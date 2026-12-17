################################################################################
# @Project: datainfra
# @File Path: src/datainfra/transport/httpx.py
# @Description: Optional HTTP transport backed by httpx: connection pooling,
#               persistent cookie jar, optional HTTP/2 and security parity
#               with HttpTransport via lazy third-party import.
# @Creation Date: 2026-12-17
# @Last Update: 2026-12-17
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import threading
from collections.abc import Callable, Mapping
from typing import Any, Final
from urllib.parse import urljoin, urlsplit

# Local Modules
from datainfra.contract.errors import (
    AuthError,
    DecodeError,
    RateLimitError,
    SpecError,
    TransportError,
)
from datainfra.contract.ports import (
    RequestView,
    TransportCapabilities,
    TransportRequest,
    TransportResponse,
)
from datainfra.transport.http import (
    ALLOWED_SCHEMES,
    DEFAULT_CHARSET,
    RETRYABLE_STATUS,
    HttpPaging,
    HttpTransport,
    PreparedHttpRequest,
    _as_seconds,
    _same_host,
)

################################################################################
# Module Constants
################################################################################
# 支持的 HTTP 重定向状态码：显式手工跟随，确保跨主机与降级拦截与 urllib 版一致
_REDIRECT_STATUSES: Final[frozenset[int]] = frozenset({301, 302, 303, 307, 308})

# 默认最多跟随的重定向跳数，防止远端循环重定向挂死调用方
_DEFAULT_MAX_REDIRECTS: Final[int] = 10

# 非 2xx 响应错误正文截断上限（字节），与 HttpTransport 保持一致
_ERROR_BODY_LIMIT: Final[int] = 256

# 303 或 POST 遇 301/302 转 GET 时必须剥离的载荷相关头
_BODY_HEADERS: Final[frozenset[str]] = frozenset({"content-length", "content-type"})


################################################################################
# Module Functions
################################################################################
def _import_httpx() -> Any:
    """
    Import ``httpx`` lazily or explain which extra installs it.

    :return: The imported ``httpx`` module.
    :raises TransportError: If ``httpx`` is not installed.
    """
    # 延迟导入保证核心零第三方依赖（ADR-0001）；缺包时给出明确 extra 名
    try:
        import httpx
    except ImportError as error:
        raise TransportError(
            "httpx is required for HttpxTransport; install datainfra[httpx]",
            retryable=False,
        ) from error
    return httpx


def _error_snippet(raw: bytes) -> str:
    """
    Build a bounded single-line snippet from a raw HTTP error body.

    :param raw: Raw response bytes.
    :return: Compact UTF-8 snippet, or empty string when empty.
    """
    # 只截取前 256 字节并折成单行，排障可见原因又不污染日志
    if not raw:
        return ""
    text = raw[:_ERROR_BODY_LIMIT].decode(DEFAULT_CHARSET, errors="replace")
    return " ".join(text.split())


def _check_redirect(current_url: str, target_url: str, dataset: str) -> None:
    """
    Refuse cross-host, non-HTTP(S), or https-to-http redirects.

    :param current_url: URL that produced the redirect response.
    :param target_url: Resolved absolute target URL.
    :param dataset: Dataset name for error context.
    :raises TransportError: If the redirect violates same-host or TLS rules.
    """
    # 复用与 HttpTransport._SameHostRedirectHandler 相同的安全边界，防止凭据外泄
    origin = urlsplit(current_url)
    target = urlsplit(target_url)
    if target.scheme.lower() not in ALLOWED_SCHEMES:
        message = f"refusing redirect to a {target.scheme!r} URL"
        raise TransportError(message, dataset=dataset, retryable=False)
    if origin.scheme == "https" and target.scheme != "https":
        raise TransportError(
            "refusing https-to-http redirect: the request would go out in clear text",
            dataset=dataset,
            retryable=False,
        )
    if not _same_host(current_url, target_url):
        original = origin.hostname or ""
        message = (
            f"refusing cross-host redirect from {original!r} to "
            f"{target.hostname or ''!r}: credentials would travel with it"
        )
        raise TransportError(message, dataset=dataset, retryable=False)


################################################################################
# Module Classes
################################################################################
class HttpxTransport:
    """
    Perform HTTP requests over an optional ``httpx.Client`` connection pool.

    Provides Keep-Alive connection pooling, a persistent cookie jar across
    pages, and optional HTTP/2 while preserving exact preparation, declarative
    paging (:class:`OffsetPaging` / :class:`TokenPaging` / ``Link``), and
    security boundaries (same-host redirect enforcement, cleartext credential
    refusal, ``next_url`` validation) with :class:`HttpTransport`.

    Constructing this transport performs no I/O and does not import ``httpx``
    until the first :meth:`send` call.

    :param base_url: Prefix for relative locators, e.g. ``https://api.example``.
    :param timeout: Per-request timeout in seconds.
    :param headers: Headers merged into every request.
    :param method: HTTP method used for reads.
    :param signer: Callable signing a fully rendered request, or ``None``.
    :param paging: Optional declarative HTTP paging configuration.
    :param proxy: Optional proxy URL passed to ``httpx.Client(proxy=...)``.
    :param trust_env: Whether the owned ``httpx.Client`` reads proxy and TLS
        settings from environment variables. Pass ``False`` to bypass system
        proxies.
    :param http2: Whether to enable HTTP/2 on the owned ``httpx.Client``
        (requires the ``h2`` package).
    :param max_redirects: Maximum same-host redirects followed per request.
    :param client: Pre-built ``httpx.Client`` owned by the caller. When
        supplied, :meth:`close` does not close it.
    :raises SpecError: If ``base_url``, ``timeout``, or ``max_redirects`` is
        invalid.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    capabilities = TransportCapabilities(thread_safe=True)

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 30.0,
        headers: Mapping[str, str] | None = None,
        method: str = "GET",
        signer: Callable[[RequestView], Mapping[str, str]] | None = None,
        paging: HttpPaging | None = None,
        proxy: str | None = None,
        trust_env: bool = True,
        http2: bool = False,
        max_redirects: int = _DEFAULT_MAX_REDIRECTS,
        client: Any = None,
    ) -> None:
        """
        Validate configuration and prepare lazy client ownership.

        :param base_url: Prefix for relative locators.
        :param timeout: Per-request timeout in seconds.
        :param headers: Headers merged into every request.
        :param method: HTTP method used for reads.
        :param signer: Callable signing a fully rendered request.
        :param paging: Optional declarative offset or token paging config.
        :param proxy: Optional proxy URL for the owned ``httpx.Client``.
        :param trust_env: Whether the owned client honors environment proxies.
        :param http2: Whether to enable HTTP/2 on the owned client.
        :param max_redirects: Maximum same-host redirects followed per request.
        :param client: Optional caller-owned ``httpx.Client``.
        :raises SpecError: If ``base_url``, ``timeout``, or ``max_redirects``
            is invalid.
        """
        # 复用 HttpTransport 承担 URL 渲染、签名、明文检查与分页，杜绝两套实现漂移
        if max_redirects < 0:
            raise SpecError(f"max_redirects must be >= 0, got {max_redirects}")
        self._helper = HttpTransport(
            base_url,
            timeout=timeout,
            headers=headers,
            method=method,
            signer=signer,
            paging=paging,
        )
        self._timeout = timeout
        self._proxy = proxy
        self._trust_env = trust_env
        self._http2 = http2
        self._max_redirects = max_redirects
        self._client: Any = client
        self._owns_client = client is None
        self._lock = threading.Lock()

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def prepare(self, request: TransportRequest) -> PreparedHttpRequest:
        """
        Render, serialize, sign, and validate one HTTP request.

        :param request: Request to prepare.
        :return: Prepared HTTP request identical to :class:`HttpTransport`.
        """
        # 完整委托给 HttpTransport，确保两侧安全与分页语义始终一致
        return self._helper.prepare(request)

    def send(self, request: TransportRequest) -> TransportResponse:
        """
        Perform one HTTP request through ``httpx`` and return decoded text.

        :param request: Request to perform.
        :return: Response with text payload, status, headers and next cursor.
        :raises AuthError: If the server returns 401 or 403.
        :raises RateLimitError: If the server returns 429.
        :raises TransportError: If ``httpx`` is missing, the network fails,
            a redirect violates policy, or the status is unusable.
        :raises DecodeError: If the response body cannot be decoded.
        """
        # 先准备并校验请求（含明文凭据与 next_url 守卫），再触达连接池
        prepared = self.prepare(request)
        client, httpx_mod = self._ensure_client()
        response = self._send_with_redirects(client, httpx_mod, prepared, request)

        headers = {key.lower(): value for key, value in response.headers.items()}
        status = int(response.status_code)
        if status >= 400:
            self._raise_for_status(status, response.content, headers, request)

        charset = response.charset_encoding or DEFAULT_CHARSET
        try:
            text = response.content.decode(charset)
        except (LookupError, UnicodeDecodeError) as error:
            message = f"cannot decode body of {request.dataset!r} as {charset}"
            raise DecodeError(message, dataset=request.dataset) from error

        return TransportResponse(
            payload=text,
            cursor=self._helper._next_cursor(headers, text=text, request=request),
            status=status,
            headers=headers,
        )

    def close(self) -> None:
        """
        Close the owned ``httpx.Client`` connection pool.

        Idempotent. A caller-supplied ``client`` is never closed here.
        """
        # 遵循所有权契约：只关自己建的连接池，重复调用安全
        with self._lock:
            if not self._owns_client or self._client is None:
                return
            client = self._client
            self._client = None
        client.close()

    ############################################################################
    # Helper Methods
    ############################################################################
    def _ensure_client(self) -> tuple[Any, Any]:
        """
        Return the active ``httpx.Client`` and the ``httpx`` module.

        :return: Pair ``(client, httpx_module)``.
        :raises TransportError: If ``httpx`` is not installed.
        """
        # 延迟建池并加锁，既满足构造零 I/O 又保证多线程并发安全
        httpx_mod = _import_httpx()
        with self._lock:
            if self._client is None:
                self._client = httpx_mod.Client(
                    timeout=self._timeout,
                    proxy=self._proxy,
                    trust_env=self._trust_env,
                    http2=self._http2,
                    follow_redirects=False,
                )
            return self._client, httpx_mod

    def _send_with_redirects(
        self,
        client: Any,
        httpx_mod: Any,
        prepared: PreparedHttpRequest,
        request: TransportRequest,
    ) -> Any:
        """
        Send a request and follow bounded same-host redirects manually.

        :param client: Active ``httpx.Client``.
        :param httpx_mod: Imported ``httpx`` module for error classification.
        :param prepared: Prepared HTTP request.
        :param request: Original transport request for error context.
        :return: Final ``httpx.Response``.
        :raises TransportError: On network failure, forbidden redirect, or
            redirect loop exhaustion.
        """
        # 强制关闭 httpx 自动重定向，每跳重定向都经过同源与防降级检查
        method = prepared.method
        url = prepared.url
        headers = dict(prepared.headers)
        body = prepared.body

        for _ in range(self._max_redirects + 1):
            try:
                response = client.request(
                    method,
                    url,
                    content=body,
                    headers=headers,
                    follow_redirects=False,
                )
            except (httpx_mod.HTTPError, TimeoutError, OSError) as error:
                message = f"http request failed for {request.dataset!r}: {error}"
                raise TransportError(message, dataset=request.dataset) from error

            location = response.headers.get("location")
            if response.status_code not in _REDIRECT_STATUSES or not location:
                return response

            target_url = urljoin(url, location)
            _check_redirect(url, target_url, request.dataset)
            # 303 或 POST 遇 301/302 按 HTTP 语义转为无载荷 GET
            if response.status_code == 303 or (
                response.status_code in (301, 302) and method == "POST"
            ):
                method = "GET"
                body = None
                headers = {
                    key: value
                    for key, value in headers.items()
                    if key.lower() not in _BODY_HEADERS
                }
            url = target_url

        message = f"too many redirects for {request.dataset!r}"
        raise TransportError(message, dataset=request.dataset, retryable=False)

    def _raise_for_status(
        self,
        status: int,
        raw_body: bytes,
        headers: Mapping[str, str],
        request: TransportRequest,
    ) -> None:
        """
        Translate an HTTP error status into the library error hierarchy.

        :param status: HTTP status code ``>= 400``.
        :param raw_body: Raw error response bytes.
        :param headers: Lower-case response header mapping.
        :param request: Request that failed.
        :raises AuthError: For 401 and 403.
        :raises RateLimitError: For 429.
        :raises TransportError: For every other status.
        """
        # 与 HttpTransport._raise_for_status 保持完全一致的异常映射与错误摘要格式
        snippet = _error_snippet(raw_body)
        suffix = f": {snippet}" if snippet else ""
        message = (
            f"http {status} for {request.dataset!r} at {request.locator!r}{suffix}"
        )
        if status in (401, 403):
            raise AuthError(message, dataset=request.dataset)
        if status == 429:
            raise RateLimitError(
                message,
                retry_after=_as_seconds(headers.get("retry-after")),
                dataset=request.dataset,
            )
        raise TransportError(
            message,
            dataset=request.dataset,
            retryable=status in RETRYABLE_STATUS,
        )
