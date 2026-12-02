################################################################################
# @Project: datainfra
# @File Path: src/datainfra/policy/schemes/basic.py
# @Description: HTTP Basic scheme: base64 of user and password.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import base64
from dataclasses import dataclass
from typing import Final

# Local Modules
from datainfra.contract.errors import SpecError
from datainfra.contract.secret import Secret
from datainfra.policy.schemes.base import AuthResult, TokenClient

################################################################################
# Module Constants
################################################################################
# RFC 7617 固定写法
SCHEME_PREFIX: Final[str] = "Basic"


################################################################################
# Module Classes
################################################################################
@dataclass(frozen=True, slots=True)
class Basic:
    """
    Encode a user and password pair the way HTTP Basic expects.

    Base64 is encoding, not protection: it is only acceptable over TLS, which
    is why this scheme refuses to be configured for plain HTTP by the transport
    rather than here.

    :param user: User name, not secret.
    :param password: Password, wrapped so it never prints in clear text.
    """

    ############################################################################
    # Class Attributes
    ############################################################################

    ############################################################################
    # Constructor Method
    ############################################################################
    user: str
    password: Secret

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

        :param client: Unused; basic credentials never expire.
        :return: Credential carrying the encoded pair.
        :raises SpecError: If the user name is empty.
        """
        # 空用户名几乎总是配置错误，静默发出去只会得到一个 401
        if not self.user:
            raise SpecError("basic scheme needs a user name")

        # 用 utf-8 编码后 base64：RFC 7617 允许服务端声明其它字符集
        raw = f"{self.user}:{self.password.reveal()}".encode()
        encoded = base64.b64encode(raw).decode("ascii")
        return AuthResult(headers={"Authorization": f"{SCHEME_PREFIX} {encoded}"})
