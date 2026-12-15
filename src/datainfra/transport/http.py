################################################################################
# @Project: datainfra
# @File Path: src/datainfra/transport/http.py
# @Description: HTTP transport on the standard library: path templates,
#               link-based pagination and a typed error mapping.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-16
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import json
import re
import string
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final, NamedTuple
from urllib.error import HTTPError, URLError
from urllib.parse import (
    SplitResult,
    parse_qsl,
    quote,
    urlencode,
    urljoin,
    urlsplit,
    urlunsplit,
)
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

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
from datainfra.contract.query import Cursor

################################################################################
# Module Constants
################################################################################
# 只允许 http/https，构造期校验，避免 file:// 之类的意外读取本地文件
ALLOWED_SCHEMES: Final[frozenset[str]] = frozenset({"http", "https"})

# Link 头里的下一页：<https://...>; rel="next"
_LINK_NEXT_PATTERN: Final[re.Pattern[str]] = re.compile(r'<([^>]+)>\s*;\s*rel="?next"?')

# 这些状态码重试有意义；429 单独映射成限流错误
RETRYABLE_STATUS: Final[frozenset[int]] = frozenset({500, 502, 503, 504})

# 未给出 charset 时按 UTF-8 解码，绝大多数 JSON API 如此
DEFAULT_CHARSET: Final[str] = "utf-8"

# 凭据可能出现在查询串里（ApiKey(query_param=...)），错误消息与日志只允许
# 出现 scheme/host/path；查询串与用户信息必须抹掉
_REDACTED: Final[str] = "?<redacted>"

# 头名里出现这些片段就按凭据对待：够宽，才不会漏掉 X-Acme-Key 这类自定义头
_CREDENTIAL_HINTS: Final[tuple[str, ...]] = (
    "authorization",
    "api-key",
    "apikey",
    "key",
    "token",
    "secret",
    "password",
)

# 明文 http 只在回环上放行：本地假服务器不涉密，公网明文不行
_LOOPBACK_HOSTS: Final[frozenset[str]] = frozenset({"localhost", "127.0.0.1", "::1"})

# 默认端口：比较同源时要把「没写端口」与「写了默认端口」视为同一个
_DEFAULT_PORTS: Final[dict[str, int]] = {"http": 80, "https": 443}

# 非 2xx 响应错误正文截断上限（字节）：够看清服务端原因，又不把整页 HTML 灌进日志
_ERROR_BODY_LIMIT: Final[int] = 256

# 声明式分页 JSON 点路径的根标记
_JSON_ROOT: Final[str] = "$"


################################################################################
# Type Aliases
################################################################################
# HTTP 传输支持的两种声明式分页配置（缺省 None 时沿用 Link 头分页）
type HttpPaging = OffsetPaging | TokenPaging


################################################################################
# Module Functions
################################################################################
def _as_seconds(value: str | None) -> float | None:
    """
    Parse a ``Retry-After`` header value into seconds.

    :param value: Raw header value, may be absent or non-numeric.
    :return: Seconds, or ``None`` when absent or unparsable.
    """
    # HTTP 允许秒数或 HTTP 日期；只认秒数，其余交给策略层自行决定退避
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _json_default(value: Any) -> str:
    """
    Serialize the types records carry but JSON does not.

    :param value: Value the encoder did not know how to handle.
    :return: ISO 8601 text for dates and datetimes.
    :raises TypeError: For every other type, so the failure names the type.
    """
    # 记录里最常见的是时间，统一按 ISO 8601 输出，服务端普遍接受
    if isinstance(value, datetime | date):
        return value.isoformat()
    raise TypeError(f"object of type {type(value).__name__} is not JSON serializable")


def _printable_url(url: str) -> str:
    """
    Render a URL without the parts that can carry a credential.

    :param url: URL as rendered for the wire.
    :return: ``scheme://host/path`` with the query string replaced.
    """
    # 查询串里的 api_key / token 与 URL 内的用户信息都不该进入日志
    parts = urlsplit(url)
    host = parts.hostname or ""
    base = f"{parts.scheme}://{host}{parts.path}"
    return f"{base}{_REDACTED}" if parts.query else base


def _same_host(first: str, second: str) -> bool:
    """
    Tell whether two URLs address the same host.

    :param first: URL that produced the redirect.
    :param second: Redirect target.
    :return: ``True`` when the host names match, case insensitively.
    """
    left = urlsplit(first)
    right = urlsplit(second)
    if (left.hostname or "").lower() != (right.hostname or "").lower():
        return False
    # 同主机换端口可能是同一台机器上的另一个服务，凭据不该跟过去；
    # 只有 http→https 的整体升级算同源（那是同一个人在加密）
    if _effective_port(left) == _effective_port(right):
        return True
    return left.scheme == "http" and right.scheme == "https"


def _effective_port(parts: SplitResult) -> int | None:
    """
    Return the port a URL actually connects to.

    :param parts: Parsed URL.
    :return: Explicit port, or the scheme default.
    """
    # 显式端口优先，否则按方案补默认值，否则 http 与 https 永远比不相等
    if parts.port is not None:
        return parts.port
    return _DEFAULT_PORTS.get(parts.scheme.lower())


def _merge_query(url: str, extra: Mapping[str, Any]) -> str:
    """
    Append or replace query parameters without producing duplicate question marks.

    :param url: Base URL that may already carry a query string.
    :param extra: Additional query parameters to merge in.
    :return: URL with the combined query string.
    """
    # 既有查询串（如 Link 分页的 ?page=2）与策略层参数必须用 urlsplit 合并，
    # 否则直接 f"{url}?..." 会拼出双问号，破坏下一页认证
    if not extra:
        return url
    parts = urlsplit(url)
    existing = parse_qsl(parts.query, keep_blank_values=True)
    # 保留未被覆盖的既有参数顺序，再追加新参数
    kept = [(key, value) for key, value in existing if key not in extra]
    added = urlencode(extra, doseq=True)
    combined = urlencode(kept)
    query = f"{combined}&{added}" if combined and added else (combined or added)
    return urlunsplit(parts._replace(query=query))


def _is_credential_header(name: str) -> bool:
    """
    Tell whether a header name suggests a credential.

    :param name: Header name.
    :return: ``True`` when the name matches a credential hint.
    """
    # 按片段匹配而不是精确名单：自定义鉴权头（X-Acme-Key）同样要拦住
    lowered = name.lower()
    return any(hint in lowered for hint in _CREDENTIAL_HINTS)


def _parse_json_path(path: str, *, require_segment: bool = False) -> tuple[str, ...]:
    """
    Validate and split a ``$``-rooted JSON dot path for declarative paging.

    :param path: Dot path such as ``$`` or ``$.response.data``.
    :param require_segment: Whether at least one field segment is required.
    :return: Path segments to walk from the root JSON value.
    :raises SpecError: If the path syntax is invalid.
    """
    # 声明式分页路径在构造期校验，避免拼错路径到运行期静默停止翻页
    if path == _JSON_ROOT:
        if require_segment:
            raise SpecError(f"paging path must name a field beneath {_JSON_ROOT!r}")
        return ()
    if not path.startswith(f"{_JSON_ROOT}."):
        raise SpecError(
            f"paging path must be {_JSON_ROOT!r} or start with '{_JSON_ROOT}.', "
            f"got {path!r}"
        )
    segments = tuple(path[len(_JSON_ROOT) + 1 :].split("."))
    if any(not segment for segment in segments):
        raise SpecError(f"paging path contains an empty segment: {path!r}")
    return segments


def _walk_json(document: Any, segments: tuple[str, ...]) -> Any:
    """
    Walk dot-path segments inside a decoded JSON document.

    :param document: Decoded JSON value.
    :param segments: Field names to traverse.
    :return: Extracted value, or ``None`` when any segment is absent.
    """
    # 分页探针缺失某个字段只意味着没有下一页，不在这里抛 DecodeError
    node = document
    for segment in segments:
        if not isinstance(node, Mapping) or segment not in node:
            return None
        node = node[segment]
    return node


def _error_snippet(error: HTTPError) -> str:
    """
    Read a bounded, single-line snippet of an HTTP error response body.

    :param error: Error raised by ``urlopen``.
    :return: Compact text snippet, or empty string when unreadable.
    """
    # 只读前 256 字节并折成单行：排障时能看到服务端拒绝原因，又不撑爆日志
    try:
        raw = error.read(_ERROR_BODY_LIMIT)
    except Exception:
        return ""
    if not raw:
        return ""
    text = raw.decode(DEFAULT_CHARSET, errors="replace")
    return " ".join(text.split())


################################################################################
# Module Classes
################################################################################
class _SameHostRedirectHandler(HTTPRedirectHandler):
    """
    Follow redirects only while they stay on the same host.

    urllib copies every non-content header onto a redirect, including
    ``Authorization`` and ``X-API-Key``. A vendor with an open redirect, or a
    response altered in transit, would therefore hand the caller's credential
    to a third party. Refusing the hop is cheaper than teaching every caller to
    audit the redirect chain, and JSON APIs rarely redirect across hosts.

    A downgrade from https to http is refused for the same reason: the
    credential would keep travelling, just in clear text.
    """

    def redirect_request(
        self,
        req: Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Request | None:
        """
        Decide whether one redirect hop is allowed.

        :param req: Request that received the redirect.
        :param fp: Response file object supplied by urllib.
        :param code: HTTP status of the redirect.
        :param msg: HTTP reason phrase.
        :param headers: Response headers.
        :param newurl: Redirect target.
        :return: The followed request, or ``None`` to stop.
        :raises TransportError: If the target leaves the origin host.
        """
        target = urlsplit(newurl)
        if target.scheme.lower() not in ALLOWED_SCHEMES:
            message = f"refusing redirect to a {target.scheme!r} URL"
            raise TransportError(message, retryable=False)
        if not _same_host(req.full_url, newurl):
            original = urlsplit(req.full_url).hostname or ""
            message = (
                f"refusing cross-host redirect from {original!r} to "
                f"{target.hostname or ''!r}: credentials would travel with it"
            )
            raise TransportError(message, retryable=False)
        if urlsplit(req.full_url).scheme == "https" and target.scheme != "https":
            raise TransportError(
                "refusing https-to-http redirect: the request would go out in "
                "clear text",
                retryable=False,
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class PreparedHttpRequest(NamedTuple):
    """
    Everything a signer needs to canonicalize one request.

    Kept public so a signing scheme (SigV4 and friends) can be built without
    reaching into the transport. See ``tests/shadow`` for the width check.

    :param method: Upper case HTTP method.
    :param url: Absolute URL including the query string.
    :param headers: Headers that will be sent, excluding host.
    :param body: Request body, ``None`` for bodyless requests.
    """

    method: str
    url: str
    headers: Mapping[str, str]
    body: bytes | None


@dataclass(frozen=True, slots=True)
class OffsetPaging:
    """
    Declarative offset/limit pagination over HTTP query parameters.

    Covers providers such as EIA and FRED that paginate with numeric offsets
    and a page size parameter instead of ``Link`` headers (tech-debt #42).

    :param offset_param: Query parameter carrying the zero-based row offset.
    :param limit_param: Query parameter carrying the requested page size.
    :param page_size: Rows requested per page; fewer rows stops pagination.
    :param records_path: Dot path to the record array inside the JSON response,
        e.g. ``$`` or ``$.response.data``.
    :param start_offset: Offset used for the first page when not overridden.
    :raises SpecError: If parameter names, page size, offset or path is invalid.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    offset_param: str = "offset"
    limit_param: str = "limit"
    page_size: int = 100
    records_path: str = _JSON_ROOT
    start_offset: int = 0

    def __post_init__(self) -> None:
        """
        Reject paging parameters that cannot advance cleanly.

        :raises SpecError: If names are empty, sizes are non-positive or path is
            malformed.
        """
        # 构造期拦截无效声明，避免取数时静默死循环或停在第一页
        if not self.offset_param or not self.limit_param:
            raise SpecError("offset_param and limit_param must be non-empty")
        if self.page_size < 1:
            raise SpecError(f"page_size must be >= 1, got {self.page_size}")
        if self.start_offset < 0:
            raise SpecError(f"start_offset must be >= 0, got {self.start_offset}")
        _parse_json_path(self.records_path)

    ############################################################################
    # Utility Methods
    ############################################################################
    @property
    def segments(self) -> tuple[str, ...]:
        """
        Return the parsed dot-path segments for the record array.

        :return: Tuple of field names from the root document.
        """
        return _parse_json_path(self.records_path)


@dataclass(frozen=True, slots=True)
class TokenPaging:
    """
    Declarative body-token pagination over HTTP query parameters.

    Covers providers such as Notion, Stripe and Polygon that return an opaque
    cursor token inside the JSON response body and expect it back as a query
    parameter on the next request (tech-debt #38).

    :param token_param: Query parameter sent on page 2 and beyond.
    :param token_path: Dot path to the next-page token inside the JSON body,
        e.g. ``$.next_cursor``.
    :raises SpecError: If the parameter name is empty or the path is malformed.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    token_param: str = "cursor"  # noqa: S105 —— 游标查询参数名，不是口令
    token_path: str = "$.next_cursor"  # noqa: S105 —— 游标字段路径，不是口令

    def __post_init__(self) -> None:
        """
        Reject empty parameter names or malformed token paths.

        :raises SpecError: If ``token_param`` is empty or ``token_path`` is
            invalid.
        """
        # 令牌路径必须指向 JSON 正文里的具体字段，不能是根 "$"
        if not self.token_param:
            raise SpecError("token_param must be non-empty")
        _parse_json_path(self.token_path, require_segment=True)

    ############################################################################
    # Utility Methods
    ############################################################################
    @property
    def segments(self) -> tuple[str, ...]:
        """
        Return the parsed dot-path segments for the cursor token.

        :return: Tuple of field names from the root document.
        """
        return _parse_json_path(self.token_path, require_segment=True)


class HttpTransport:
    """
    Perform HTTP requests over ``urllib``.

    Stateless between calls, so one instance may be shared. Retries, timeouts
    and authentication are deliberately absent: they belong to the policy layer
    (ADR-0008), and duplicating them here is the failure mode ADR-0005 exists to
    prevent. Headers and query parameters decided by that layer arrive on the
    request; a signing scheme arrives as an injected callable, so this module
    never imports the policy package.

    :param base_url: Prefix for relative locators, e.g. ``https://api.example``.
    :param timeout: Per-request timeout in seconds.
    :param headers: Headers merged into every request.
    :param method: HTTP method used for reads.
    :param signer: Callable signing a fully rendered request, or ``None``.
    :param proxies: Explicit proxy mapping passed to ``ProxyHandler``, or
        ``None`` to follow standard library environment rules. Pass ``{}`` to
        bypass system proxies.
    :param paging: Optional declarative paging configuration
        (:class:`OffsetPaging` or :class:`TokenPaging`); ``None`` uses ``Link``
        headers only.
    :raises SpecError: If ``base_url`` is not an http(s) URL or ``timeout`` is
        not positive.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    capabilities = TransportCapabilities()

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
        proxies: Mapping[str, str] | None = None,
        paging: HttpPaging | None = None,
    ) -> None:
        """
        Validate the prefix and store the defaults.

        :param base_url: Prefix for relative locators.
        :param timeout: Per-request timeout in seconds.
        :param headers: Headers merged into every request.
        :param method: HTTP method used for reads.
        :param signer: Callable signing a fully rendered request.
        :param proxies: Explicit proxy mapping, ``{}`` to disable proxies, or
            ``None`` to inherit environment settings.
        :param paging: Optional declarative offset or token paging config.
        :raises SpecError: If ``base_url`` is not an http(s) URL or ``timeout``
            is not positive.
        """
        # 方案与超时校验放在构造期：运行时才发现是 file:// 或 0 秒超时就太晚了。
        # 空 base_url 表示所有 locator 都是绝对 URL，由调用方自行负责。
        if base_url:
            scheme = base_url.split(":", 1)[0].lower()
            if scheme not in ALLOWED_SCHEMES:
                raise SpecError(f"base_url must use http or https, got {base_url!r}")
        if timeout <= 0:
            raise SpecError(f"timeout must be positive, got {timeout}")

        # 只保存配置，不建连接池、不发请求
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._headers = dict(headers or {})
        self._method = method.upper()
        self._signer = signer
        self._paging = paging
        # 显式传入 proxies（含 {} 绕过系统代理）时接管代理处理器，否则沿用默认行为
        handlers: list[Any] = [_SameHostRedirectHandler()]
        if proxies is not None:
            handlers.append(ProxyHandler(dict(proxies)))
        self._opener = build_opener(*handlers)

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def prepare(self, request: TransportRequest) -> PreparedHttpRequest:
        """
        Turn a transport-agnostic request into a concrete HTTP request.

        Locator placeholders (``{owner}``) consume the matching parameters; the
        remaining parameters travel as the query string. A cursor carrying
        ``next_url`` wins over both, because link-based APIs hand back a fully
        formed URL. Headers and query parameters contributed by the policy
        layer are merged in last, then the optional signer sees the final form.

        :param request: Request to prepare.
        :return: Prepared request.
        """
        # 游标里的完整 URL 优先级最高，模板与参数在这一步都不再参与。
        # 但它来自服务端响应头，必须先过一遍边界检查才能当请求目标。
        cursor = request.cursor
        if (
            cursor is not None
            and cursor.token is not None
            and not isinstance(self._paging, TokenPaging)
        ):
            # 未配置 TokenPaging 时拒绝猜测参数名，避免静默重复第一页
            message = (
                f"{request.dataset!r} carries a token cursor, which this "
                "transport does not consume; pass paging=TokenPaging(...) "
                "or wrap the transport to translate it"
            )
            raise SpecError(message)
        if (
            cursor is not None
            and cursor.offset is not None
            and not isinstance(self._paging, OffsetPaging)
        ):
            # 未配置 OffsetPaging 时拒绝猜测参数名，避免反复取第一页
            message = (
                f"{request.dataset!r} carries an offset cursor, which this "
                "transport does not consume; pass paging=OffsetPaging(...), "
                "emit Step.params, or wrap the transport to translate it"
            )
            raise SpecError(message)
        if cursor is not None and cursor.next_url is not None:
            self._check_next_url(cursor.next_url, request)
            return self._finish(
                url=cursor.next_url, request=request, query={}, body=request.body
            )

        # 其余参数在模板之外的部分走 query string，None 不发送
        path, remaining = self._render_locator(request.locator, request.params)
        query = {key: value for key, value in remaining.items() if value is not None}
        # 声明式分页参数仅在读路径注入，不影响写请求
        if request.body is None:
            self._apply_paging(query, cursor)
        # 空 base_url 时 locator 必须自带完整 URL；否则拼到前缀上
        url = (
            urljoin(f"{self._base_url}/", path.lstrip("/")) if self._base_url else path
        )
        return self._finish(url=url, request=request, query=query, body=request.body)

    def send(self, request: TransportRequest) -> TransportResponse:
        """
        Perform one HTTP request and return the decoded text body.

        :param request: Request to perform.
        :return: Response with text payload, status, headers and next cursor.
        :raises AuthError: If the server rejects the credentials.
        :raises RateLimitError: If the server refuses the request for quota.
        :raises TransportError: If the network fails or the status is unusable.
        """
        # 先准备好请求，序列化的载荷、完整 URL 与签名结果都在这里确定
        prepared = self.prepare(request)
        # noqa: S310 —— URL 由 prepare() 产出，方案已在构造期限定为 http/https
        http_request = Request(  # noqa: S310
            prepared.url,
            data=prepared.body,
            headers=dict(prepared.headers),
            method=prepared.method,
        )

        # 网络层失败一律收敛成 TransportError，保留原因链
        try:
            # 重定向由 _SameHostRedirectHandler 把关，跨主机一律拒绝
            with self._opener.open(http_request, timeout=self._timeout) as response:
                raw = response.read()
                charset = response.headers.get_content_charset() or DEFAULT_CHARSET
                headers = {
                    key.lower(): value for key, value in response.headers.items()
                }
                status = response.status
        except HTTPError as error:
            self._raise_for_status(error, request)
            raise
        except (URLError, TimeoutError, OSError) as error:
            message = f"http request failed for {request.dataset!r}: {error}"
            raise TransportError(message, dataset=request.dataset) from error

        # 文本在传输层解码一次，解码器只处理结构，不处理编码
        try:
            text = raw.decode(charset)
        except (LookupError, UnicodeDecodeError) as error:
            message = f"cannot decode body of {request.dataset!r} as {charset}"
            raise DecodeError(message, dataset=request.dataset) from error

        return TransportResponse(
            payload=text,
            cursor=self._next_cursor(headers, text=text, request=request),
            status=status,
            headers=headers,
        )

    def close(self) -> None:
        """
        Release nothing: every call opens and closes its own connection.
        """
        # 保留方法以满足端口：无状态的传输没有需要释放的资源
        return

    ############################################################################
    # Helper Methods
    ############################################################################
    def _finish(
        self,
        *,
        url: str,
        request: TransportRequest,
        query: Mapping[str, Any],
        body: Any,
    ) -> PreparedHttpRequest:
        """
        Merge policy contributions into a rendered URL, serialize and sign it.

        Serialization runs before signing on purpose: a signature must cover the
        exact wire bytes, the final query string and ``Content-Type``.

        :param url: Rendered URL that may already carry a query string.
        :param request: Request carrying the policy contributions.
        :param query: Query parameters produced by the locator rendering.
        :param body: Raw or pre-serialized request body, ``None`` for reads.
        :return: Ready to send request.
        """
        # 策略层带来的查询参数（如放在 URL 里的 API key）与模板余量合并，避免双问号
        merged = dict(query)
        merged.update(request.extra_query)
        url = _merge_query(url, merged)

        # 写请求可以覆盖方法：读默认 GET，写通常是 POST/PUT/PATCH
        method = (request.method or self._method).upper()

        # 请求级 headers 覆盖传输默认值，并先完成载荷序列化再进入签名
        headers = dict(self._headers)
        headers.update(request.headers)
        wire_body, headers = self._serialize_body(url, body, headers)
        if self._signer is not None:
            view = RequestView(method=method, url=url, headers=headers, body=wire_body)
            headers.update(self._signer(view))

        # 凭据不允许走明文：合并最终查询串一起查，覆盖既有查询串与新增参数
        final_query = dict(parse_qsl(urlsplit(url).query, keep_blank_values=True))
        self._check_cleartext(url, headers, final_query)
        return PreparedHttpRequest(
            method=method, url=url, headers=headers, body=wire_body
        )

    def _serialize_body(
        self, url: str, body: Any, headers: dict[str, str]
    ) -> tuple[bytes | None, dict[str, str]]:
        """
        Turn the body into bytes the wire can carry.

        A body that is already ``bytes`` or ``str`` is sent untouched, so a
        caller that pre-serialized a vendor specific format is not second
        guessed. Everything else becomes JSON, which is what write APIs accept.

        :param url: Final request URL, used only for sanitized error messages.
        :param body: Raw or pre-serialized payload.
        :param headers: Header mapping to copy and enrich with ``Content-Type``.
        :return: Body bytes and the updated header mapping.
        :raises DecodeError: If a structured body cannot be serialized.
        """
        # 头部复制一份：序列化可能要补 Content-Type，不能改动调用方的映射
        updated = dict(headers)
        if body is None:
            return None, updated
        if isinstance(body, str):
            return body.encode(DEFAULT_CHARSET), updated
        if isinstance(body, bytes):
            return body, updated

        try:
            encoded = json.dumps(body, ensure_ascii=False, default=_json_default)
        except (TypeError, ValueError) as error:
            message = f"cannot serialize body for {_printable_url(url)}: {error}"
            raise DecodeError(message) from error

        # 只有我们序列化时才补 Content-Type，调用方显式给的不覆盖
        updated.setdefault("Content-Type", "application/json; charset=utf-8")
        return encoded.encode(DEFAULT_CHARSET), updated

    def _render_locator(
        self, locator: str, params: Mapping[str, Any]
    ) -> tuple[str, dict[str, Any]]:
        """
        Fill a path template and return the leftover parameters.

        :param locator: Path template such as ``/repos/{owner}/{repo}/issues``.
        :param params: Validated parameters.
        :return: Rendered path and parameters not consumed by the template.
        """
        # 未声明 locator 时退回数据集名，避免静默请求到根路径
        template = locator or ""
        used: set[str] = set()
        for _, field, _, _ in string.Formatter().parse(template):
            if field:
                used.add(field)

        # 缺占位符的值属于声明错误，报出参数名而不是拼出半截 URL
        missing = sorted(name for name in used if name not in params)
        if missing:
            raise SpecError(
                f"locator {template!r} needs parameters {missing}, "
                f"declared: {sorted(params)}"
            )

        # 路径段参数必须做百分号编码，防止 / ? # .. 等字符篡改路径或注入查询串
        values = {name: quote(str(params[name]), safe="") for name in used}
        rendered = template.format(**values)
        remaining = {key: value for key, value in params.items() if key not in used}
        return rendered, remaining

    def _check_next_url(self, url: str, request: TransportRequest) -> None:
        """
        Validate a server supplied next-page URL before using it.

        The cursor comes from the response, so a hostile or compromised server
        chooses the next request target. Without this check it can point the
        client at ``file:///…`` (the body then carries local file contents into
        the dataset) or at another host, where the credential headers would
        travel along.

        :param url: Next page URL taken from the ``Link`` header.
        :param request: Request that produced it, used for error context.
        :raises TransportError: If the scheme or host is not acceptable.
        """
        parts = urlsplit(url)
        if parts.scheme.lower() not in ALLOWED_SCHEMES:
            message = (
                f"refusing next page URL with scheme {parts.scheme!r} "
                f"for {request.dataset!r}"
            )
            raise TransportError(message, dataset=request.dataset, retryable=False)

        # URL 内的用户信息会把凭据塞进日志与代理，直接拒绝
        if parts.username is not None or parts.password is not None:
            message = f"refusing next page URL with userinfo for {request.dataset!r}"
            raise TransportError(message, dataset=request.dataset, retryable=False)

        # 分页跨主机或跨端口意味着凭据跟着换主人；https 降级成 http 会让凭据走明文。
        # base_url 为空时（locator 自带完整 URL）从 locator 推出源地址。
        origin_url = self._base_url or request.locator
        origin = urlsplit(origin_url)
        if origin.hostname is not None:
            if not _same_host(origin_url, url):
                message = (
                    f"refusing next page URL on host {parts.hostname or ''!r} "
                    f"for {request.dataset!r}: base host is {origin.hostname!r}"
                )
                raise TransportError(message, dataset=request.dataset, retryable=False)
            if origin.scheme == "https" and parts.scheme != "https":
                message = (
                    f"refusing https-to-http next page URL for {request.dataset!r}: "
                    "the request would go out in clear text"
                )
                raise TransportError(message, dataset=request.dataset, retryable=False)

    def _check_cleartext(
        self, url: str, headers: Mapping[str, str], query: Mapping[str, Any]
    ) -> None:
        """
        Refuse to put credentials on a plain-text connection.

        Credentials travel in two places: a header (``Authorization``) or the
        query string (``ApiKey(query_param="api_key")``). Checking only the
        header would wave the second spelling straight through.

        :param url: Final request URL.
        :param headers: Final header set, including policy contributions.
        :param query: Final query parameters, including policy contributions.
        :raises SpecError: If a credential would travel over plain http to a
            non-loopback host.
        """
        # 没有凭据就没有可窃取的东西，明文 http 的公开端点照常可用
        carries = any(_is_credential_header(name) for name in headers) or any(
            _is_credential_header(name) for name in query
        )
        if not carries:
            return
        parts = urlsplit(url)
        if parts.scheme == "https":
            return
        host = (parts.hostname or "").lower()
        if host in _LOOPBACK_HOSTS or host.endswith(".localhost"):
            return
        raise SpecError(
            f"refusing to send credentials to {host or 'this host'!r} over plain "
            "http; use https or point the source at a loopback address"
        )

    def _apply_paging(self, query: dict[str, Any], cursor: Cursor | None) -> None:
        """
        Inject declarative paging query parameters for one read request.

        :param query: Mutable query mapping produced from locator rendering.
        :param cursor: Active paging cursor, ``None`` on the first page.
        """
        # 根据声明式分页类型注入对应参数，不触碰未配置分页的请求
        if isinstance(self._paging, TokenPaging):
            if cursor is not None and cursor.token is not None:
                query[self._paging.token_param] = cursor.token
            return
        if isinstance(self._paging, OffsetPaging):
            if cursor is not None and cursor.offset is not None:
                query[self._paging.offset_param] = cursor.offset
            else:
                query.setdefault(self._paging.offset_param, self._paging.start_offset)
            query.setdefault(self._paging.limit_param, self._paging.page_size)

    def _next_cursor(
        self,
        headers: Mapping[str, str],
        *,
        text: str = "",
        request: TransportRequest | None = None,
    ) -> Cursor | None:
        """
        Determine the next page position from declarative paging or ``Link``.

        :param headers: Response headers with lower case keys.
        :param text: Decoded response body, used by body-based paging modes.
        :param request: Request that produced this response, used to compute
            the next numeric offset.
        :return: Cursor pointing at the next page, or ``None``.
        """
        # 写请求没有翻页语义，直接返回 None
        if request is not None and request.body is not None:
            return None

        if isinstance(self._paging, TokenPaging):
            return self._token_cursor(text, self._paging)
        if isinstance(self._paging, OffsetPaging):
            return self._offset_cursor(text, self._paging, request)

        # 未配置声明式分页时，沿用 Link 头分页
        link = headers.get("link")
        if not link:
            return None
        match = _LINK_NEXT_PATTERN.search(link)
        if match is None:
            return None
        return Cursor(next_url=match.group(1))

    def _token_cursor(self, text: str, paging: TokenPaging) -> Cursor | None:
        """
        Extract the next token cursor from a JSON response body.

        :param text: Decoded JSON response text.
        :param paging: Token paging declaration.
        :return: Token cursor, or ``None`` when exhausted or unparsable.
        """
        # 解析失败不抛错：解码层会给出结构化 DecodeError，这里只负责翻页探针
        try:
            document = json.loads(text)
        except ValueError:
            return None
        value = _walk_json(document, paging.segments)
        if isinstance(value, str) and value:
            return Cursor(token=value)
        return None

    def _offset_cursor(
        self,
        text: str,
        paging: OffsetPaging,
        request: TransportRequest | None,
    ) -> Cursor | None:
        """
        Compute the next numeric offset cursor from a JSON response body.

        :param text: Decoded JSON response text.
        :param paging: Offset paging declaration.
        :param request: Request carrying the offset used for this page.
        :return: Next offset cursor when the page was full, otherwise ``None``.
        """
        try:
            document = json.loads(text)
        except ValueError:
            return None
        node = _walk_json(document, paging.segments)
        if isinstance(node, (str, bytes)) or not isinstance(node, Sequence):
            return None
        count = len(node)
        if count < paging.page_size:
            return None

        current_offset = paging.start_offset
        if request is not None:
            if request.cursor is not None and request.cursor.offset is not None:
                current_offset = request.cursor.offset
            else:
                raw = request.params.get(paging.offset_param)
                if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0:
                    current_offset = raw
        return Cursor(offset=current_offset + count)

    def _raise_for_status(self, error: HTTPError, request: TransportRequest) -> None:
        """
        Translate an HTTP error into the library error tree.

        :param error: Error raised by ``urlopen``.
        :param request: Request that failed.
        :raises AuthError: For 401 and 403.
        :raises RateLimitError: For 429.
        :raises TransportError: For every other status.
        """
        # 状态码决定错误类别；附带截断后的响应正文片段便于快速定位 400/422 原因
        status = error.code
        snippet = _error_snippet(error)
        suffix = f": {snippet}" if snippet else ""
        message = (
            f"http {status} for {request.dataset!r} at {request.locator!r}{suffix}"
        )
        if status in (401, 403):
            raise AuthError(message, dataset=request.dataset) from error
        if status == 429:
            retry_after = error.headers.get("Retry-After") if error.headers else None
            raise RateLimitError(
                message,
                retry_after=_as_seconds(retry_after),
                dataset=request.dataset,
            ) from error
        raise TransportError(
            message,
            dataset=request.dataset,
            retryable=status in RETRYABLE_STATUS,
        ) from error
