################################################################################
# @Project: datainfra
# @File Path: src/datainfra/policy/engine/token_client.py
# @Description: Default token client: posts a form over urllib so OAuth2
#               works out of the box, while staying replaceable.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-16
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import json
from collections.abc import Mapping
from typing import Any, Final
from urllib.error import HTTPError, URLError
from urllib.parse import SplitResult, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

# Local Modules
from datainfra.contract.errors import AuthError, DecodeError, RateLimitError, SpecError
from datainfra.contract.ports import RateLimiter

################################################################################
# Module Constants
################################################################################
# 令牌端点接受表单编码，这是 RFC 6749 规定的形态
_CONTENT_TYPE: Final[str] = "application/x-www-form-urlencoded"

# 未给出 charset 时按 UTF-8 解码
DEFAULT_CHARSET: Final[str] = "utf-8"


# 令牌端点只允许 http/https，绝不允许 file:// 等非 HTTP 协议
_ALLOWED_SCHEMES: Final[frozenset[str]] = frozenset({"http", "https"})

# 默认端口，用于同源重定向端口比对
_DEFAULT_PORTS: Final[dict[str, int]] = {"http": 80, "https": 443}


################################################################################
# Module Functions
################################################################################
def _as_seconds(value: str | None) -> float | None:
    """
    Parse a numeric ``Retry-After`` header value into seconds.

    :param value: Raw header value, may be absent or non-numeric.
    :return: Seconds, or ``None`` when absent or unparsable.
    """
    # 与 HttpTransport 保持同一口径：只认秒数，非数字留给策略层退避
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _effective_port(parts: SplitResult) -> int | None:
    """
    Return the port a token URL actually connects to.

    :param parts: Parsed URL.
    :return: Explicit port or scheme default.
    """
    # 显式端口优先，缺省时按方案补齐
    if parts.port is not None:
        return parts.port
    return _DEFAULT_PORTS.get(parts.scheme.lower())


def _same_origin(first: str, second: str) -> bool:
    """
    Tell whether a redirect stays on the same host and port.

    :param first: Original token endpoint URL.
    :param second: Redirect target URL.
    :return: ``True`` when host and effective port match.
    """
    # 令牌请求携带长期密钥，跨主机或跨端口重定向一律视为不可信
    left = urlsplit(first)
    right = urlsplit(second)
    if (left.hostname or "").lower() != (right.hostname or "").lower():
        return False
    if _effective_port(left) == _effective_port(right):
        return True
    return left.scheme == "http" and right.scheme == "https"


def _check_token_url(token_url: str) -> None:
    """
    Refuse to exchange a client secret over an unsafe scheme or plain text.

    A token endpoint is where the long-lived secret is handed over. Rejecting
    non-HTTP schemes stops ``file://localhost/...`` from slipping past the
    loopback rule, and rejecting non-loopback ``http`` prevents cleartext
    disclosure.

    :param token_url: Token endpoint from the scheme.
    :raises AuthError: If the scheme is not http(s), or is plain http outside
        loopback.
    """
    # 先卡协议族，再谈回环放行，避免 file://localhost 绕过检查
    parts = urlsplit(token_url)
    scheme = parts.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise AuthError(
            f"refusing token request with unsupported scheme {parts.scheme!r}; "
            "use an https token endpoint",
            source=None,
        )
    if scheme == "https":
        return
    host = (parts.hostname or "").lower()
    # 回环上的测试服务器没有可窃听的链路，其余一律要求 https
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".localhost"):
        return
    raise AuthError(
        f"refusing to send a token request to {host or 'this host'!r} over "
        "plain http; use an https token endpoint",
        source=None,
    )


################################################################################
# Module Classes
################################################################################
class _SameOriginRedirectHandler(HTTPRedirectHandler):
    """
    Refuse cross-host, non-HTTP or downgrade redirects for token requests.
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
        Decide whether a token endpoint redirect is safe to follow.

        :param req: Request that received the redirect.
        :param fp: Response file object supplied by urllib.
        :param code: HTTP status of the redirect.
        :param msg: HTTP reason phrase.
        :param headers: Response headers.
        :param newurl: Redirect target URL.
        :return: The followed request, or ``None`` to stop.
        :raises AuthError: If the redirect leaves the origin or downgrades TLS.
        """
        # 令牌端点绝不该把 client_secret 转交第三方或降级到明文
        target = urlsplit(newurl)
        if target.scheme.lower() not in _ALLOWED_SCHEMES:
            raise AuthError(f"refusing token redirect to a {target.scheme!r} URL")
        if not _same_origin(req.full_url, newurl):
            raise AuthError(
                f"refusing cross-host token redirect to {target.hostname or ''!r}"
            )
        if urlsplit(req.full_url).scheme == "https" and target.scheme != "https":
            raise AuthError("refusing https-to-http token redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class UrllibTokenClient:
    """
    Post a form to a token endpoint and decode the JSON answer.

    Provided so OAuth2 works without extra wiring, and injectable so a caller
    can route token requests through their own client. Supplying ``limiter``
    makes token requests consume the same quota as data requests, which is the
    whole point of keeping token I/O outside the scheme (ADR-0008).

    :param timeout: Per-request timeout in seconds.
    :param limiter: Quota gate consulted before each token request.
    :param proxies: Explicit proxy mapping, ``{}`` to disable proxies, or
        ``None`` to follow environment settings.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self,
        *,
        timeout: float = 30.0,
        limiter: RateLimiter | None = None,
        proxies: Mapping[str, str] | None = None,
    ) -> None:
        """
        Store the timeout and the optional quota gate.

        :param timeout: Per-request timeout in seconds.
        :param limiter: Quota gate consulted before each token request.
        :param proxies: Explicit proxy mapping, ``{}`` to disable proxies, or
            ``None`` to inherit environment settings.
        :raises SpecError: If ``timeout`` is not positive.
        """
        # 构造期拦截非正超时，避免运行时才发现配置错误
        if timeout <= 0:
            raise SpecError(f"timeout must be positive, got {timeout}")

        # 只保存配置，构造期不发请求：令牌要到第一次取数时才需要
        self._timeout = timeout
        self._limiter = limiter
        handlers: list[Any] = [_SameOriginRedirectHandler()]
        if proxies is not None:
            handlers.append(ProxyHandler(dict(proxies)))
        self._opener = build_opener(*handlers)

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def post_form(
        self,
        url: str,
        form: Mapping[str, str],
        *,
        headers: Mapping[str, str] | None = None,
    ) -> Mapping[str, Any]:
        """
        Post a form and return the decoded body.

        :param url: Absolute token endpoint URL.
        :param form: Form fields to send.
        :param headers: Optional extra headers, e.g. HTTP Basic auth for
            ``client_secret_basic`` token endpoints.
        :return: Decoded JSON object.
        :raises AuthError: If the endpoint refuses or answers with a non-object.
        :raises RateLimitError: If the endpoint reports quota exhaustion.
        :raises DecodeError: If the body is not valid JSON.
        """
        # 密钥在这一次请求里交出，链路不安全就先拒绝，别等到发出去才发现
        _check_token_url(url)

        # 令牌请求与数据请求共用配额，避免「总请求数没超却被封」
        if self._limiter is not None:
            self._limiter.acquire()

        payload = urlencode(dict(form)).encode("utf-8")
        request_headers = {"Content-Type": _CONTENT_TYPE}
        if headers:
            request_headers.update(headers)
        request = Request(  # noqa: S310 —— URL 来自方案配置，方案由调用方声明
            url,
            data=payload,
            headers=request_headers,
            method="POST",
        )
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                raw = response.read()
                charset = response.headers.get_content_charset() or DEFAULT_CHARSET
        except HTTPError as error:
            # 令牌端点的 429 与 401 含义不同，分开映射并保留 Retry-After
            if error.code == 429:
                retry_after = (
                    error.headers.get("Retry-After") if error.headers else None
                )
                raise RateLimitError(
                    f"token endpoint rate limited: {error.code}",
                    retry_after=_as_seconds(retry_after),
                ) from error
            raise AuthError(f"token endpoint rejected: http {error.code}") from error
        except (URLError, TimeoutError, OSError) as error:
            raise AuthError(f"token endpoint unreachable: {error}") from error

        try:
            decoded = json.loads(raw.decode(charset))
        except (LookupError, UnicodeDecodeError, ValueError) as error:
            raise DecodeError("token endpoint returned a non-JSON body") from error

        # 只接受对象：数组或标量说明端点行为变了，继续猜只会出错
        if not isinstance(decoded, dict):
            raise AuthError("token endpoint returned a non-object body")
        return decoded
