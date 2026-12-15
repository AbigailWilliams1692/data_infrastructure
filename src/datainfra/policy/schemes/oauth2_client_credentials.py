################################################################################
# @Project: datainfra
# @File Path: src/datainfra/policy/schemes/oauth2_client_credentials.py
# @Description: OAuth2 client-credentials scheme: exchange a client id and
#               secret for an access token, and let the engine cache it.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-16
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import base64
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

# Local Modules
from datainfra.contract.errors import AuthError, SpecError
from datainfra.contract.secret import Secret
from datainfra.policy.schemes.base import AuthResult, TokenClient

################################################################################
# Module Constants
################################################################################
# RFC 6749 定义的授权类型：机器对机器没有用户参与
GRANT_TYPE: str = "client_credentials"

# 令牌响应的字段名
ACCESS_TOKEN_FIELD: str = "access_token"  # noqa: S105 —— 字段名，不是口令
EXPIRES_IN_FIELD: str = "expires_in"

# RFC 6749 §2.3 允许的两种客户端认证方式：表单正文或 HTTP Basic 头
AUTH_METHODS: Final[frozenset[str]] = frozenset({"body", "basic"})


################################################################################
# Module Classes
################################################################################
@dataclass(frozen=True, slots=True)
class OAuth2ClientCredentials:
    """
    Obtain an access token from a client id and secret.

    The scheme only knows how to *ask*: caching, early refresh and the single
    retry after a rejection belong to the engine. That split is what keeps this
    class at forty lines and lets the same engine serve any OAuth2 variant.

    :param token_url: Absolute token endpoint URL.
    :param client_id: Client identifier, not secret.
    :param client_secret: Client secret, wrapped so it never prints.
    :param scope: Space separated scopes, empty when the provider needs none.
    :param extra_form: Additional form fields demanded by the provider.
    :param auth_method: How ``client_id`` and ``client_secret`` travel to the
        token endpoint: ``"body"`` (default, ``client_secret_post``) or
        ``"basic"`` (``client_secret_basic`` via ``Authorization: Basic``).
    :raises SpecError: If the URL, id, secret or auth method is invalid.
    """

    ############################################################################
    # Class Attributes
    ############################################################################

    ############################################################################
    # Constructor Method
    ############################################################################
    token_url: str
    client_id: str
    client_secret: Secret
    scope: str = ""
    extra_form: Mapping[str, str] = field(default_factory=dict)
    auth_method: str = "body"

    def __post_init__(self) -> None:
        """
        Reject a configuration that cannot produce a token.

        :raises SpecError: If the URL, client id, secret or auth method is
            invalid.
        """
        # 三项任一为空都会让令牌请求必然失败，构造期就拒绝比运行时返工便宜
        if not self.token_url:
            raise SpecError("oauth2 scheme needs a token_url")
        if not self.client_id:
            raise SpecError("oauth2 scheme needs a client_id")
        if not self.client_secret:
            raise SpecError("oauth2 scheme needs a client_secret")
        if self.auth_method not in AUTH_METHODS:
            raise SpecError(
                f"oauth2 auth_method must be one of {sorted(AUTH_METHODS)}, "
                f"got {self.auth_method!r}"
            )

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def can_renew(self) -> bool:
        """
        Report whether a rejected credential can be replaced.

        :return: ``True`` when renewal is possible.
        """
        return True

    def authenticate(self, client: TokenClient | None = None) -> AuthResult:
        """
        Exchange the client credentials for an access token.

        :param client: Token client used to reach the endpoint.
        :return: Credential carrying the bearer header and its expiry.
        :raises SpecError: If no token client was supplied.
        :raises AuthError: If the response carries no usable token.
        """
        # 没有客户端就发不出请求：这是装配错误，不是供应商错误
        if client is None:
            raise SpecError("oauth2 scheme requires a token client")

        # basic 模式通过 HTTP Basic 头送凭据，body 模式沿用零额外参数调用兼容旧客户端
        if self.auth_method == "basic":
            response = client.post_form(
                self.token_url, self._form(), headers=self._basic_headers()
            )
        else:
            response = client.post_form(self.token_url, self._form())
        token = response.get(ACCESS_TOKEN_FIELD)
        if not isinstance(token, str) or not token:
            # 只报字段名与收到的键，不回显响应体：令牌端点也可能回传敏感信息
            raise AuthError(
                f"token endpoint returned no {ACCESS_TOKEN_FIELD}; "
                f"keys: {sorted(response)}"
            )

        return AuthResult(
            headers={"Authorization": f"Bearer {token}"},
            expires_in=self._expires_in(response),
        )

    ############################################################################
    # Helper Methods
    ############################################################################
    def _form(self) -> dict[str, str]:
        """
        Build the form body of the token request.

        :return: Form fields in the shape RFC 6749 expects.
        """
        # grant_type 是必填项；仅 body 模式把凭据放表单，basic 模式改走请求头
        form = {"grant_type": GRANT_TYPE}
        if self.auth_method == "body":
            form["client_id"] = self.client_id
            form["client_secret"] = self.client_secret.reveal()
        if self.scope:
            form["scope"] = self.scope
        form.update(self.extra_form)
        return form

    def _basic_headers(self) -> dict[str, str]:
        """
        Build the HTTP Basic header for ``client_secret_basic``.

        :return: Mapping carrying ``Authorization: Basic ...``.
        """
        # RFC 6749 §2.3.1：Basic 认证将 client_id:client_secret 做 UTF-8 Base64 编码
        pair = f"{self.client_id}:{self.client_secret.reveal()}".encode()
        encoded = base64.b64encode(pair).decode("ascii")
        return {"Authorization": f"Basic {encoded}"}

    def _expires_in(self, response: Mapping[str, object]) -> float | None:
        """
        Read the lifetime the provider reported.

        :param response: Decoded token response.
        :return: Positive finite seconds of validity, or ``None`` when absent
            or invalid.
        """
        # 供应商可能给字符串或数字；拒绝 bool / NaN / inf / 非正数，避免构造失败
        raw = response.get(EXPIRES_IN_FIELD)
        if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
            return None
        try:
            parsed = float(raw)
        except ValueError:
            return None
        if not math.isfinite(parsed) or parsed <= 0:
            return None
        return parsed
