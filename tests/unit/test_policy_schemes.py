################################################################################
# @Project: datainfra
# @File Path: tests/unit/test_policy_schemes.py
# @Description: Unit tests for the protocol half of the policy layer: each
#               scheme must turn configuration into the exact credential
#               shape its provider expects.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-16
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import base64
from collections.abc import Mapping
from typing import Any

# Third-Party Libraries
import pytest

# Local Modules
from datainfra import AuthError, RequestView, Secret, SpecError
from datainfra.policy import (
    ApiKey,
    Basic,
    Bearer,
    HmacSignature,
    OAuth2ClientCredentials,
)

################################################################################
# Module Constants
################################################################################
# 固定时间戳让签名可复现：签名里含时间，取当前时间就无法断言具体值
FIXED_TIME: float = 1_700_000_000.0


################################################################################
# Module Functions
################################################################################
def test_api_key_travels_in_a_header_by_default() -> None:
    """
    Verify the default carrier is a request header.
    """
    # 默认放请求头：放进 URL 的 key 会进访问日志与代理缓存
    result = ApiKey(Secret("k")).authenticate()

    assert result.headers == {"X-API-Key": "k"}
    assert result.query == {}


def test_api_key_can_travel_in_the_query_string() -> None:
    """
    Verify a provider that only reads the URL is supported.
    """
    # 有些供应商只接受 ?api_key=，这条通道不提供就只能绕过策略层
    result = ApiKey(Secret("k"), query_param="api_key").authenticate()

    assert result.query == {"api_key": "k"}
    assert result.headers == {}


def test_api_key_rejects_an_empty_carrier() -> None:
    """
    Verify a scheme with nowhere to put the key is refused.
    """
    # 两个载体都空，请求会以匿名身份发出且毫无提示
    with pytest.raises(SpecError):
        ApiKey(Secret("k"), header="", query_param="")


def test_bearer_prefixes_the_token() -> None:
    """
    Verify the authorization header uses the RFC 6750 shape.
    """
    # 前缀与令牌之间必须恰好一个空格，多一个少一个都会被拒
    result = Bearer(Secret("abc")).authenticate()

    assert result.headers == {"Authorization": "Bearer abc"}


def test_basic_encodes_user_and_password() -> None:
    """
    Verify HTTP Basic sends a base64 pair.
    """
    # base64 是编码不是保护，但形状必须与 RFC 7617 一致
    result = Basic("alice", Secret("s3cr3t")).authenticate()
    encoded = result.headers["Authorization"].removeprefix("Basic ")

    assert base64.b64decode(encoded).decode("utf-8") == "alice:s3cr3t"


def test_hmac_signature_is_reproducible() -> None:
    """
    Verify the same request and clock yield the same signature.
    """
    # 签名不可复现会让重试被服务端判为篡改
    signer = HmacSignature(Secret("key"), key_id="kid", clock=lambda: FIXED_TIME)

    first = signer(_view())
    second = signer(_view())

    assert first == second
    assert first["X-Timestamp"] == "1700000000"
    assert first["Authorization"].startswith("HMAC-SHA256 key_id=kid, ts=1700000000")


def test_hmac_signature_covers_the_body() -> None:
    """
    Verify a different body produces a different signature.
    """
    # body 不参与签名，攻击者就能改载荷而不被察觉
    signer = HmacSignature(Secret("key"), key_id="kid", clock=lambda: FIXED_TIME)

    empty = signer(_view())
    filled = signer(_view(body=b"{}"))

    assert empty["Authorization"] != filled["Authorization"]


def test_hmac_signature_is_order_insensitive_on_query() -> None:
    """
    Verify query parameter order does not change the signature.
    """
    # 参数顺序是编码细节，不该影响签名，否则同一请求有两种签名
    signer = HmacSignature(Secret("key"), key_id="kid", clock=lambda: FIXED_TIME)

    first = signer(_view(url="https://api.example/p?b=2&a=1"))
    second = signer(_view(url="https://api.example/p?a=1&b=2"))

    assert first["Authorization"] == second["Authorization"]


def test_hmac_signature_distinguishes_encoded_ampersand_in_query() -> None:
    """
    Verify percent-encoded query separators cannot collide during canonicalization.
    """
    # 规范化必须重编码查询串，避免 ?a=1%26b=2 与 ?a=1&b=2 算出相同签名
    signer = HmacSignature(Secret("key"), key_id="kid", clock=lambda: FIXED_TIME)

    encoded = signer(_view(url="https://api.example/p?a=1%26b=2"))
    split = signer(_view(url="https://api.example/p?a=1&b=2"))

    assert encoded["Authorization"] != split["Authorization"]


def test_oauth2_posts_the_client_credentials_grant() -> None:
    """
    Verify the token request carries the fields RFC 6749 requires.
    """
    # 少了 grant_type 或 scope，供应商会直接拒绝或少给权限
    client = _RecordingClient()

    result = _oauth2(client).authenticate(client)

    assert client.form is not None
    assert client.form["grant_type"] == "client_credentials"
    assert client.form["client_id"] == "cid"
    assert client.form["client_secret"] == "csecret"  # noqa: S105 —— 断言字段值
    assert client.form["scope"] == "quotes.read"
    assert result.headers == {"Authorization": "Bearer issued"}


def test_oauth2_reports_the_lifetime_it_was_given() -> None:
    """
    Verify the scheme reports a relative lifetime, not a deadline.
    """
    # 相对寿命把「现在」留给引擎：方案自算绝对时间必然会与引擎的时钟打架
    client = _RecordingClient(expires_in=120.0)

    result = _oauth2(client).authenticate(client)

    assert result.expires_in == pytest.approx(120.0)


def test_oauth2_rejects_a_response_without_a_token() -> None:
    """
    Verify a malformed token response is an auth failure.
    """
    # 没有 access_token 却继续请求，只会得到一串 401
    client = _RecordingClient(payload={"expires_in": 60})

    with pytest.raises(AuthError):
        _oauth2(client).authenticate(client)


def test_oauth2_requires_a_token_client() -> None:
    """
    Verify the scheme refuses to run without a way to reach the endpoint.
    """
    # 缺客户端是装配错误，必须在发出任何请求之前暴露
    with pytest.raises(SpecError):
        _oauth2(_RecordingClient()).authenticate(None)


def test_oauth2_supports_client_secret_basic_and_rejects_invalid_expires_in() -> None:
    """
    Verify ``auth_method="basic"`` sends HTTP Basic and drops invalid lifetimes.
    """
    # client_secret_basic 通过 Authorization 头送凭据，表单不再携带 client_secret
    client = _RecordingClient(payload={"access_token": "tok", "expires_in": "nan"})
    scheme = OAuth2ClientCredentials(
        token_url="https://auth.example.invalid/token",
        client_id="cid",
        client_secret=Secret("csecret"),
        auth_method="basic",
    )

    result = scheme.authenticate(client)

    assert client.form == {"grant_type": "client_credentials"}
    assert client.headers is not None
    encoded = client.headers["Authorization"].removeprefix("Basic ")
    assert base64.b64decode(encoded).decode("utf-8") == "cid:csecret"
    assert result.expires_in is None

    with pytest.raises(SpecError, match="auth_method"):
        OAuth2ClientCredentials(
            token_url="https://auth.example.invalid/token",
            client_id="cid",
            client_secret=Secret("csecret"),
            auth_method="unknown",
        )


def _view(
    *, url: str = "https://api.example/p?a=1&b=2", body: bytes | None = None
) -> RequestView:
    """
    Build a rendered request for a signer.

    :param url: Absolute URL including the query string.
    :param body: Request body, ``None`` for a bodyless request.
    :return: Request view.
    """
    # 签名只看渲染后的请求，因此这里直接从渲染结果构造
    return RequestView(method="GET", url=url, headers={}, body=body)


def _oauth2(client: "_RecordingClient") -> OAuth2ClientCredentials:
    """
    Build an OAuth2 scheme bound to the recording client's clock.

    :param client: Unused; kept so call sites read symmetrically.
    :return: Configured scheme.
    """
    # 方案不持有时钟，寿命由供应商上报、由引擎换算
    return OAuth2ClientCredentials(
        token_url="https://auth.example.invalid/token",
        client_id="cid",
        client_secret=Secret("csecret"),
        scope="quotes.read",
    )


################################################################################
# Module Classes
################################################################################
class _RecordingClient:
    """
    Token client that records the form it was asked to post.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self,
        payload: Mapping[str, Any] | None = None,
        *,
        expires_in: float = 3600.0,
    ) -> None:
        """
        Store the payload to return and the fixed clock.

        :param payload: Response body, defaults to a valid token response.
        :param expires_in: Lifetime reported when ``payload`` is defaulted.
        """
        # 默认返回合法令牌，异常用例通过 payload 覆盖
        self.payload = (
            dict(payload)
            if payload is not None
            else {"access_token": "issued", "expires_in": expires_in}
        )
        self.form: Mapping[str, str] | None = None
        self.headers: Mapping[str, str] | None = None
        self.clock = lambda: FIXED_TIME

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
        Record the form and optional headers and return the scripted payload.

        :param url: Token endpoint URL, unused.
        :param form: Form fields sent by the scheme.
        :param headers: Optional extra headers sent by the scheme.
        :return: Scripted response body.
        """
        # 记录表单与头是断言 RFC 6749 字段与 Basic 认证的唯一途径
        self.form = dict(form)
        self.headers = dict(headers) if headers is not None else None
        return self.payload
