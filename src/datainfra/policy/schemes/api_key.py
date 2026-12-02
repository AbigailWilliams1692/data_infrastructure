################################################################################
# @Project: datainfra
# @File Path: src/datainfra/policy/schemes/api_key.py
# @Description: API key scheme: a static key sent as a header or a query
#               parameter, depending on what the provider demands.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from dataclasses import dataclass

# Local Modules
from datainfra.contract.errors import SpecError
from datainfra.contract.secret import Secret
from datainfra.policy.schemes.base import AuthResult, TokenClient

################################################################################
# Module Constants
################################################################################
# 默认用请求头传 key：放进 URL 的 key 会进访问日志与代理缓存
DEFAULT_HEADER: str = "X-API-Key"


################################################################################
# Module Classes
################################################################################
@dataclass(frozen=True, slots=True)
class ApiKey:
    """
    Send a static key with every request.

    Some providers only accept the key as a query parameter. That spelling is
    supported because pretending otherwise means every such source would have
    to bypass the policy layer.

    :param key: The key itself, wrapped so it never prints in clear text.
    :param header: Header name used when the key travels in a header.
    :param query_param: When set, the key travels in the query string instead
        and ``header`` is ignored.
    :raises SpecError: If both carriers are empty.
    """

    ############################################################################
    # Class Attributes
    ############################################################################

    ############################################################################
    # Constructor Method
    ############################################################################
    key: Secret
    header: str = DEFAULT_HEADER
    query_param: str = ""

    def __post_init__(self) -> None:
        """
        Reject a scheme with nowhere to put the key.

        :raises SpecError: If the header name and query name are both empty.
        """
        # 两个载体都空会让凭据悄悄消失，请求以匿名身份发出
        if not self.header and not self.query_param:
            raise SpecError("api key needs either a header name or a query name")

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
        Return the key in whichever carrier the provider expects.

        :param client: Unused; static keys need no network call.
        :return: Credential carrying the key.
        """
        # 查询串优先：显式声明了 query_param 就说明供应商不接受请求头
        value = self.key.reveal()
        if self.query_param:
            return AuthResult(query={self.query_param: value})
        return AuthResult(headers={self.header: value})
