################################################################################
# @Project: datainfra
# @File Path: src/datainfra/policy/schemes/oauth2_client_credentials.py
# @Description: OAuth2 client-credentials scheme: exchange a client id and
#               secret for an access token, and let the engine cache it.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from collections.abc import Mapping
from dataclasses import dataclass, field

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
    :raises SpecError: If the URL, id or secret is empty.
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

    def __post_init__(self) -> None:
        """
        Reject a configuration that cannot produce a token.

        :raises SpecError: If the URL, client id or secret is empty.
        """
        # 三项任一为空都会让令牌请求必然失败，构造期就拒绝比运行时返工便宜
        if not self.token_url:
            raise SpecError("oauth2 scheme needs a token_url")
        if not self.client_id:
            raise SpecError("oauth2 scheme needs a client_id")
        if not self.client_secret:
            raise SpecError("oauth2 scheme needs a client_secret")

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
        # grant_type 与凭据是必填项，scope 仅在声明时发送
        form = {
            "grant_type": GRANT_TYPE,
            "client_id": self.client_id,
            "client_secret": self.client_secret.reveal(),
        }
        if self.scope:
            form["scope"] = self.scope
        form.update(self.extra_form)
        return form

    def _expires_in(self, response: Mapping[str, object]) -> float | None:
        """
        Read the lifetime the provider reported.

        :param response: Decoded token response.
        :return: Seconds of validity, or ``None`` when the provider omits it.
        """
        # 供应商可能给字符串或数字，能转成浮点即可；转不了就当作不限期
        raw = response.get(EXPIRES_IN_FIELD)
        try:
            return float(raw)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None
