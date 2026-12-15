################################################################################
# @Project: datainfra
# @File Path: src/datainfra/policy/engine/auth.py
# @Description: Credential engine: caches what a scheme produced, refreshes
#               it before it expires, and reports whether renewal is
#               possible after a rejection.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-16
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

# Local Modules
from datainfra.contract.errors import DataInfraError, SpecError
from datainfra.contract.ports import RateLimiter
from datainfra.policy.engine.token_client import UrllibTokenClient
from datainfra.policy.schemes.base import AuthResult, AuthScheme, TokenClient
from datainfra.policy.schemes.oauth2_client_credentials import (
    OAuth2ClientCredentials,
)

################################################################################
# Module Constants
################################################################################
# 提前刷新的默认窗口：令牌临期时才刷新，太早刷会浪费配额
DEFAULT_SKEW_SECONDS: float = 60.0


################################################################################
# Module Classes
################################################################################
@dataclass(slots=True)
class AuthManager:
    """
    Hold one credential and keep it valid.

    The scheme decides what the credential looks like; this class decides when
    to ask for another one. Three behaviours live here because they are
    scheduling, not protocol: cache, early refresh, and knowing whether a
    rejection can be recovered at all.

    :param scheme: Scheme producing the credential.
    :param client: Token client handed to schemes that need the network.
    :param source: Source identifier used to tag errors.
    :param clock: Monotonic clock, injectable so expiry is testable and immune
        to wall-clock jumps.
    :param skew: Seconds before expiry at which a refresh is triggered.
    :raises SpecError: If ``skew`` is negative.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    scheme: AuthScheme
    client: TokenClient | None = None
    source: str = ""
    clock: Callable[[], float] = time.monotonic
    skew: float = DEFAULT_SKEW_SECONDS
    _result: AuthResult | None = field(default=None, init=False, repr=False)
    _expires_at: float | None = field(default=None, init=False, repr=False)
    _lock: threading.Lock = field(
        default_factory=threading.Lock, init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        """
        Reject a negative refresh window.

        :raises SpecError: If ``skew`` is negative.
        """
        # 负窗口会让每个令牌一拿到就被判定为过期，形成刷新风暴
        if self.skew < 0:
            raise SpecError(f"skew must be >= 0, got {self.skew}")

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def headers(self) -> Mapping[str, str]:
        """
        Return the headers for the next request.

        :return: Header mapping, empty when the scheme contributes none.
        :raises DataInfraError: Whatever the scheme raised, tagged with source.
        """
        # 读取与刷新互斥：并发取数只会有一个线程真的去换令牌
        with self._lock:
            return dict(self._current().headers)

    def query(self) -> Mapping[str, str]:
        """
        Return the query parameters for the next request.

        :return: Query mapping, empty for header based schemes.
        :raises DataInfraError: Whatever the scheme raised, tagged with source.
        """
        # 与 headers 共用同一份缓存，因此不会出现头新查询串旧的情况
        with self._lock:
            return dict(self._current().query)

    def refresh(self) -> bool:
        """
        Drop the cached credential and obtain a new one.

        :return: ``False`` when the scheme cannot renew; ``True`` otherwise.
        :raises DataInfraError: If renewal was possible but failed.
        """
        # 静态方案没有可换的凭据，告诉内核「别再试了」
        if not self.scheme.can_renew():
            return False

        with self._lock:
            self._result = None
            self._expires_at = None
            self._current()
            return True

    ############################################################################
    # Helper Methods
    ############################################################################
    def _current(self) -> AuthResult:
        """
        Return a valid credential, obtaining one when needed.

        :return: Cached or freshly obtained credential.
        :raises DataInfraError: Whatever the scheme raised, tagged with source.
        """
        # 没有缓存或已临期才回到方案层，命中缓存时不产生任何 IO
        if self._result is not None and not self._expired(self._result):
            return self._result

        try:
            self._result = self.scheme.authenticate(self.client)
        except DataInfraError as error:
            # 方案不知道自己的源 id，在这里补齐，错误才带得上上下文
            if error.source is None:
                error.source = self.source
            raise

        # 相对寿命在这里换成截止时刻：全局只有本类持有「现在」，不存在双时钟
        self._expires_at = (
            None
            if self._result.expires_in is None
            else self.clock() + self._result.expires_in
        )
        return self._result

    def _expired(self, result: AuthResult) -> bool:
        """
        Tell whether a credential is inside the refresh window.

        :param result: Cached credential.
        :return: ``True`` when it should be renewed now.
        """
        # 不限期凭据永不过期，静态 key 与 bearer 都走这条分支
        if self._expires_at is None:
            return False
        return self._expires_at - self.skew <= self.clock()


def oauth2_manager(
    scheme: OAuth2ClientCredentials,
    *,
    source: str = "",
    limiter: RateLimiter | None = None,
    timeout: float = 30.0,
    skew: float = DEFAULT_SKEW_SECONDS,
) -> AuthManager:
    """
    Assemble a token backed manager with the default token client.

    Written as a function instead of a constructor flag so the choice is
    explicit at the call site: a caller that passes its own client is not
    silently overridden, and a caller that does not gets a documented default.

    :param scheme: OAuth2 scheme to drive.
    :param source: Source identifier used to tag errors.
    :param limiter: Quota gate shared with data requests.
    :param timeout: Token request timeout in seconds.
    :param skew: Seconds before expiry at which a refresh is triggered.
    :return: Manager wired with a urllib token client.
    """
    # 令牌请求与数据请求共用配额，默认客户端因此接受同一个限流器
    client = UrllibTokenClient(timeout=timeout, limiter=limiter)
    return AuthManager(scheme, client=client, source=source, skew=skew)
