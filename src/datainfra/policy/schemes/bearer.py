################################################################################
# @Project: datainfra
# @File Path: src/datainfra/policy/schemes/bearer.py
# @Description: Bearer token scheme: the shape most REST APIs use for
#               personal access tokens and for OAuth2 access tokens.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from dataclasses import dataclass
from typing import Final

# Local Modules
from datainfra.contract.errors import SpecError
from datainfra.contract.secret import Secret
from datainfra.policy.schemes.base import AuthResult, TokenClient

################################################################################
# Module Constants
################################################################################
# RFC 6750 固定写法：前缀与令牌之间恰好一个空格
SCHEME_PREFIX: Final[str] = "Bearer"


################################################################################
# Module Classes
################################################################################
@dataclass(frozen=True, slots=True)
class Bearer:
    """
    Send a pre-issued token in the ``Authorization`` header.

    The token is supplied from outside — a personal access token, or one an
    OAuth2 flow obtained earlier. This scheme never fetches anything, which is
    why it is the right choice for API keys that look like tokens.

    :param token: Token value, wrapped so it never prints in clear text.
    :param header: Header carrying the token.
    :raises SpecError: If the header name is empty.
    """

    ############################################################################
    # Class Attributes
    ############################################################################

    ############################################################################
    # Constructor Method
    ############################################################################
    token: Secret
    header: str = "Authorization"

    def __post_init__(self) -> None:
        """
        Reject a scheme with no header to write into.

        :raises SpecError: If the header name is empty.
        """
        # 空头名会让令牌既发不出去也不报错，属于最坏的静默失败
        if not self.header:
            raise SpecError("bearer scheme needs a header name")

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def can_renew(self) -> bool:
        """
        Report whether a rejected credential can be replaced.

        :return: ``True`` when renewal is possible.
        """
        return False

    def authenticate(self, client: TokenClient | None = None) -> AuthResult:
        """
        Return the authorization header.

        :param client: Unused; a bearer token is already issued.
        :return: Credential carrying the header.
        """
        # 令牌可能很长，但拼装只发生一次，不在热路径上做额外拷贝
        return AuthResult(
            headers={self.header: f"{SCHEME_PREFIX} {self.token.reveal()}"}
        )
