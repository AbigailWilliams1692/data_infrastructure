################################################################################
# @Project: datainfra
# @File Path: src/datainfra/transport/http.py
# @Description: HTTP transport on the standard library: path templates,
#               link-based pagination and a typed error mapping.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import json
import re
import string
from collections.abc import Callable, Mapping
from datetime import date, datetime
from typing import Any, Final, NamedTuple
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen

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


################################################################################
# Module Classes
################################################################################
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
    :raises SpecError: If ``base_url`` is not an http(s) URL.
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
    ) -> None:
        """
        Validate the prefix and store the defaults.

        :param base_url: Prefix for relative locators.
        :param timeout: Per-request timeout in seconds.
        :param headers: Headers merged into every request.
        :param method: HTTP method used for reads.
        :param signer: Callable signing a fully rendered request.
        :raises SpecError: If ``base_url`` is not an http(s) URL.
        """
        # 方案校验放在构造期：运行时才发现是 file:// 就太晚了。
        # 空 base_url 表示所有 locator 都是绝对 URL，由调用方自行负责。
        if base_url:
            scheme = base_url.split(":", 1)[0].lower()
            if scheme not in ALLOWED_SCHEMES:
                raise SpecError(f"base_url must use http or https, got {base_url!r}")

        # 只保存配置，不建连接池、不发请求
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._headers = dict(headers or {})
        self._method = method.upper()
        self._signer = signer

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
        # 游标里的完整 URL 优先级最高，模板与参数在这一步都不再参与
        cursor = request.cursor
        if cursor is not None and cursor.next_url is not None:
            return self._finish(
                url=cursor.next_url, request=request, query={}, body=request.body
            )

        # 其余参数在模板之外的部分走 query string，None 不发送
        path, remaining = self._render_locator(request.locator, request.params)
        query = {key: value for key, value in remaining.items() if value is not None}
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
        # 先准备好请求，版本与签名所依赖的最终 URL 都在这里确定
        prepared = self.prepare(request)
        # 写请求的载荷在传输层序列化一次：编码器只决定结构，不决定字节
        body, headers = self._serialize(prepared)
        # noqa: S310 —— URL 由 prepare() 产出，方案已在构造期限定为 http/https
        http_request = Request(  # noqa: S310
            prepared.url,
            data=body,
            headers=headers,
            method=prepared.method,
        )

        # 网络层失败一律收敛成 TransportError，保留原因链
        try:
            # noqa: S310 —— 方案已在构造期限定为 http/https，此处不再接受 file://
            with urlopen(http_request, timeout=self._timeout) as response:  # noqa: S310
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
            cursor=self._next_cursor(headers),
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
        body: bytes | None,
    ) -> PreparedHttpRequest:
        """
        Merge policy contributions into a rendered URL and sign it.

        The signing step runs last on purpose: a signature must cover the final
        query string and the final header set, which only exist here.

        :param url: Rendered URL without the query string.
        :param request: Request carrying the policy contributions.
        :param query: Query parameters produced by the locator rendering.
        :param body: Request body, ``None`` for bodyless requests.
        :return: Ready to send request.
        """
        # 策略层带来的查询参数（如放在 URL 里的 API key）与模板余量合并
        merged = dict(query)
        merged.update(request.extra_query)
        if merged:
            url = f"{url}?{urlencode(merged, doseq=True)}"

        # 写请求可以覆盖方法：读默认 GET，写通常是 POST/PUT/PATCH
        method = (request.method or self._method).upper()

        # 请求级 headers 覆盖传输默认值，签名的内容因此与服务端看到的一致
        headers = dict(self._headers)
        headers.update(request.headers)
        if self._signer is not None:
            view = RequestView(method=method, url=url, headers=headers, body=body)
            headers.update(self._signer(view))

        return PreparedHttpRequest(method=method, url=url, headers=headers, body=body)

    def _serialize(
        self, prepared: PreparedHttpRequest
    ) -> tuple[bytes | None, dict[str, str]]:
        """
        Turn the prepared body into bytes the wire can carry.

        A body that is already ``bytes`` or ``str`` is sent untouched, so a
        caller that pre-serialized a vendor specific format is not second
        guessed. Everything else becomes JSON, which is what write APIs accept.

        :param prepared: Prepared request.
        :return: Body bytes and the header mapping to send.
        :raises DecodeError: If a structured body cannot be serialized.
        """
        # 头部复制一份：序列化可能要补 Content-Type，不能改动调用方的映射
        headers = dict(prepared.headers)
        body = prepared.body
        if body is None:
            return None, headers
        if isinstance(body, str):
            return body.encode(DEFAULT_CHARSET), headers
        if isinstance(body, bytes):
            return body, headers

        try:
            encoded = json.dumps(body, ensure_ascii=False, default=_json_default)
        except (TypeError, ValueError) as error:
            message = f"cannot serialize body for {prepared.url}: {error}"
            raise DecodeError(message) from error

        # 只有我们序列化时才补 Content-Type，调用方显式给的不覆盖
        headers.setdefault("Content-Type", "application/json; charset=utf-8")
        return encoded.encode(DEFAULT_CHARSET), headers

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

        values = {name: params[name] for name in used}
        rendered = template.format(**values)
        remaining = {key: value for key, value in params.items() if key not in used}
        return rendered, remaining

    def _next_cursor(self, headers: Mapping[str, str]) -> Cursor | None:
        """
        Read the next page position out of a ``Link`` header.

        :param headers: Response headers with lower case keys.
        :return: Cursor pointing at the next page, or ``None``.
        """
        # 只有 Link 头能给出下一页；其余分页范式由各自的传输负责
        link = headers.get("link")
        if not link:
            return None
        match = _LINK_NEXT_PATTERN.search(link)
        if match is None:
            return None
        return Cursor(next_url=match.group(1))

    def _raise_for_status(self, error: HTTPError, request: TransportRequest) -> None:
        """
        Translate an HTTP error into the library error tree.

        :param error: Error raised by ``urlopen``.
        :param request: Request that failed.
        :raises AuthError: For 401 and 403.
        :raises RateLimitError: For 429.
        :raises TransportError: For every other status.
        """
        # 状态码决定错误类别：认证、限流、可重试与不可重试必须分开
        status = error.code
        message = f"http {status} for {request.dataset!r} at {request.locator!r}"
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
