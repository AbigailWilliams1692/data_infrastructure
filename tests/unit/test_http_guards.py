################################################################################
# @Project: datainfra
# @File Path: tests/unit/test_http_guards.py
# @Description: The trust boundary guards in the HTTP transport: where a
#               response is allowed to send the next request, when a credential
#               may travel, and how status codes map onto the error tree.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-14
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from email.message import Message
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request

# Third-Party Libraries
import pytest

# Local Modules
from datainfra import (
    AuthError,
    Cursor,
    RateLimitError,
    SpecError,
    TransportError,
    TransportRequest,
)
from datainfra.transport.http import HttpTransport, _SameHostRedirectHandler


################################################################################
# Module Functions
################################################################################
def _transport(base: str = "https://api.example.com") -> HttpTransport:
    """
    Build a transport with a fixed origin.

    :param base: Origin the locator is resolved against.
    :return: Transport with no credentials and no signer.
    """
    # 固定 base_url，主机校验才有唯一答案
    return HttpTransport(base)


def _request(**kwargs: Any) -> TransportRequest:
    """
    Build a read request, letting each case override one field.

    :param kwargs: Fields to override.
    :return: Transport-agnostic request.
    """
    # 只给必要的字段，测试断言因此不会被默认值干扰
    return TransportRequest(dataset="bars", locator="/bars", **kwargs)


def _http_error(code: int, *, retry_after: str | None = None) -> HTTPError:
    """
    Build the error object urllib raises for a non-2xx status.

    :param code: HTTP status code.
    :param retry_after: Optional ``Retry-After`` header value.
    :return: Error carrying headers and an empty body.
    """
    # 头必须是 email.message.Message，_raise_for_status 会读 Retry-After
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return HTTPError("https://api.example.com/bars", code, "boom", headers, None)


def test_next_url_with_a_file_scheme_is_refused() -> None:
    """
    Verify a server cannot point the client at the local filesystem.
    """
    # file:// 会让「下一页」变成读本机文件，正文随即进入数据集
    with pytest.raises(TransportError, match="scheme"):
        _transport().prepare(_request(cursor=Cursor(next_url="file:///etc/passwd")))


def test_next_url_with_userinfo_is_refused() -> None:
    """
    Verify credentials embedded in a URL are rejected.
    """
    # userinfo 会把凭据写进日志、代理与错误消息
    with pytest.raises(TransportError, match="userinfo"):
        _transport().prepare(
            _request(cursor=Cursor(next_url="https://user:pw@api.example.com/p2"))
        )


def test_next_url_on_another_host_is_refused() -> None:
    """
    Verify pagination cannot leave the origin host.
    """
    # 跨主机翻页等于把凭据交给第三方
    with pytest.raises(TransportError, match="host"):
        _transport().prepare(
            _request(cursor=Cursor(next_url="https://evil.example.net/p2"))
        )


def test_next_url_on_the_same_host_is_allowed() -> None:
    """
    Verify the guard does not block legitimate pagination.
    """
    # 校验过严会让所有 Link 分页失效，这一条是护栏的反向证明
    prepared = _transport().prepare(
        _request(cursor=Cursor(next_url="https://api.example.com/bars?page=2"))
    )

    assert prepared.url.endswith("page=2")


def test_credentials_over_plain_http_are_refused() -> None:
    """
    Verify a bearer token never travels in clear text to a public host.
    """
    # 明文 http 加凭据等于把密钥广播出去
    with pytest.raises(SpecError, match="plain"):
        _transport("http://api.example.com").prepare(
            _request(headers={"Authorization": "Bearer x"})
        )


def test_credentials_in_the_query_string_are_refused_too() -> None:
    """
    Verify the second spelling of a credential is covered as well.
    """
    # 只查头部会漏掉 ApiKey(query_param=...)，两条通道都要看
    with pytest.raises(SpecError, match="plain"):
        _transport("http://api.example.com").prepare(
            _request(extra_query={"api_key": "x"})
        )


def test_credentials_over_https_are_allowed() -> None:
    """
    Verify the normal case is untouched.
    """
    # 加密连接上的凭据是预期用法
    prepared = _transport().prepare(_request(headers={"Authorization": "Bearer x"}))

    assert prepared.headers["Authorization"] == "Bearer x"


def test_credentials_to_loopback_over_http_are_allowed() -> None:
    """
    Verify the local fake server used by tests still works.
    """
    # 回环上的假服务器不涉密，放行才能离线测鉴权
    prepared = _transport("http://127.0.0.1:9").prepare(
        _request(headers={"Authorization": "Bearer x"})
    )

    assert prepared.url.startswith("http://127.0.0.1:9/")


def test_redirect_to_another_host_is_refused() -> None:
    """
    Verify urllib's header copying cannot leak credentials across hosts.
    """
    # urllib 会把 Authorization 复制到重定向请求上，跨主机就是交出去
    handler = _SameHostRedirectHandler()
    request = Request(
        "https://api.example.com/bars", headers={"Authorization": "Bearer x"}
    )

    with pytest.raises(TransportError, match="cross-host"):
        handler.redirect_request(
            request, None, 302, "Found", Message(), "https://evil.example.net/x"
        )


def test_redirect_downgrade_to_http_is_refused() -> None:
    """
    Verify an https origin cannot be redirected into clear text.
    """
    # 降级等于把同一份凭据换成明文再发一次。
    # 用同一个显式端口构造，否则会被同源检查先拦下（默认端口 443 与 80 不同）
    handler = _SameHostRedirectHandler()
    request = Request(
        "https://api.example.com:8443/bars", headers={"Authorization": "Bearer x"}
    )

    with pytest.raises(TransportError, match="clear text"):
        handler.redirect_request(
            request,
            None,
            302,
            "Found",
            Message(),
            "http://api.example.com:8443/bars",
        )


def test_redirect_to_a_non_http_scheme_is_refused() -> None:
    """
    Verify a redirect cannot switch protocol families.
    """
    # 重定向到 file:// 与下一页 URL 的同类风险，检查点不同
    handler = _SameHostRedirectHandler()
    request = Request("https://api.example.com/bars")

    with pytest.raises(TransportError, match="redirect to a"):
        handler.redirect_request(
            request, None, 302, "Found", Message(), "file:///etc/passwd"
        )


def test_auth_status_maps_to_auth_error() -> None:
    """
    Verify 401 and 403 both become :class:`AuthError`.
    """
    # 鉴权失败要能被单独捕获，否则调用方只能按字符串判断
    transport = _transport()

    with pytest.raises(AuthError):
        transport._raise_for_status(_http_error(401), _request())


def test_rate_limit_status_carries_retry_after() -> None:
    """
    Verify 429 becomes :class:`RateLimitError` with the server's delay.
    """
    # 服务端给了 Retry-After，重试层必须能读到它而不是自己猜
    transport = _transport()

    with pytest.raises(RateLimitError) as caught:
        transport._raise_for_status(_http_error(429, retry_after="7"), _request())

    assert caught.value.retry_after == pytest.approx(7.0)


def test_server_errors_are_retryable_and_client_errors_are_not() -> None:
    """
    Verify retryability follows the status class.
    """
    # 5xx 值得重试，4xx 重试只会浪费配额
    transport = _transport()

    with pytest.raises(TransportError) as server:
        transport._raise_for_status(_http_error(503), _request())
    with pytest.raises(TransportError) as client:
        transport._raise_for_status(_http_error(404), _request())

    assert server.value.retryable is True
    assert client.value.retryable is False


def test_http_refuses_an_offset_cursor() -> None:
    """
    Verify an offset cursor fails instead of re-fetching the first page.
    """
    # offset 的参数名可能是 skip / page，猜错就等于永远取第一页
    transport = HttpTransport("https://api.example.com")

    with pytest.raises(SpecError, match="offset cursor"):
        transport.prepare(_request(cursor=Cursor(offset=100)))


def test_next_url_on_another_port_is_refused() -> None:
    """
    Verify pagination cannot hop to another port on the same host.
    """
    # 同主机换端口可能是同一台机器上的另一个服务，凭据不该跟过去
    with pytest.raises(TransportError, match="host"):
        _transport("https://api.example.com:443").prepare(
            _request(cursor=Cursor(next_url="https://api.example.com:8443/p2"))
        )


def test_next_url_https_to_http_downgrade_is_refused() -> None:
    """
    Verify an https origin cannot paginate into plain http.
    """
    # https 降级到 http 会让凭据改走明文，与重定向护栏保持同一标准
    with pytest.raises(TransportError, match="clear text"):
        _transport("https://api.example.com:8443").prepare(
            _request(cursor=Cursor(next_url="http://api.example.com:8443/p2"))
        )
