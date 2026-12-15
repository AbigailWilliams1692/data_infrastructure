################################################################################
# @Project: datainfra
# @File Path: tests/unit/test_policy_engine.py
# @Description: Unit tests for the scheduling half of the policy layer:
#               backoff, retry, quota, credential resolution and the
#               credential engine.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-16
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import time
from collections.abc import Mapping
from email.message import Message
from typing import Any
from urllib.request import Request

# Third-Party Libraries
import pytest

# Local Modules
from datainfra import AuthError, RateLimitError, Secret, SpecError, TransportError
from datainfra.policy import (
    AuthManager,
    Backoff,
    Bearer,
    OAuth2ClientCredentials,
    RetryPolicy,
    TokenBucket,
    UrllibTokenClient,
    resolve_credential,
)
from datainfra.policy.engine.token_client import _SameOriginRedirectHandler
from datainfra.policy.schemes.base import AuthResult, TokenClient


################################################################################
# Module Functions
################################################################################
def test_backoff_grows_exponentially() -> None:
    """
    Verify each attempt waits longer than the previous one.
    """
    # 抖动关掉才能断言确切数值
    backoff = Backoff(base=0.1, factor=2.0, max_delay=10.0, jitter=0.0)

    assert [backoff.delay(attempt) for attempt in (1, 2, 3)] == [0.1, 0.2, 0.4]


def test_backoff_caps_at_maximum() -> None:
    """
    Verify the delay never exceeds the ceiling.
    """
    # 没有上限的指数退避等同于挂死
    backoff = Backoff(base=1.0, factor=10.0, max_delay=5.0, jitter=0.0)

    assert backoff.delay(9) == 5.0


def test_backoff_rejects_impossible_attempt() -> None:
    """
    Verify attempt numbers below one are rejected.
    """
    # 第 0 次尝试不存在，静默返回负数会让调用方睡一个负时长
    with pytest.raises(SpecError):
        Backoff(jitter=0.0).delay(0)


def test_retry_succeeds_after_one_retryable_failure() -> None:
    """
    Verify a retryable failure is repeated and the second result returned.
    """
    # 第一次失败、第二次成功，统计必须如实记一次重试
    waits: list[float] = []
    policy = RetryPolicy(backoff=Backoff(base=0.1, jitter=0.0), sleep=waits.append)
    calls: list[int] = []

    def call() -> str:
        calls.append(1)
        if len(calls) == 1:
            raise TransportError("reset")
        return "ok"

    result, stats = policy.run(call)

    assert (result, len(calls)) == ("ok", 2)
    assert (stats.attempts, stats.retries) == (2, 1)
    assert waits == [0.1]


def test_retry_stops_on_non_retryable_failure() -> None:
    """
    Verify a failure marked non-retryable is never repeated.
    """
    # 400 类错误重试只会浪费配额，必须一次就停
    policy = RetryPolicy(backoff=Backoff(jitter=0.0), sleep=lambda _: None)
    calls: list[int] = []

    def call() -> None:
        calls.append(1)
        raise TransportError("bad request", retryable=False)

    with pytest.raises(TransportError) as caught:
        policy.run(call)

    assert caught.value.attempt == 1
    assert len(calls) == 1


def test_retry_exhausts_the_budget() -> None:
    """
    Verify the final error reports how many attempts were made.
    """
    # 耗尽预算时 attempt 必须是真实尝试数，否则观测会低估故障持续时间
    policy = RetryPolicy(
        max_attempts=3, backoff=Backoff(base=0.01, jitter=0.0), sleep=lambda _: None
    )
    calls: list[int] = []

    def call() -> None:
        calls.append(1)
        raise TransportError("still down")

    with pytest.raises(TransportError) as caught:
        policy.run(call)

    assert len(calls) == 3
    assert caught.value.attempt == 3


def test_retry_honours_server_retry_after() -> None:
    """
    Verify a server supplied wait wins over the local backoff.
    """
    # 服务端说等 5 秒，本地退避 0.1 秒是不够的，取最大值才不冒犯配额
    waits: list[float] = []
    policy = RetryPolicy(
        max_attempts=2, backoff=Backoff(base=0.1, jitter=0.0), sleep=waits.append
    )

    def call() -> None:
        raise RateLimitError("429", retry_after=5.0)

    with pytest.raises(RateLimitError):
        policy.run(call)

    assert waits == [5.0]


def test_bucket_allows_a_full_burst_without_waiting() -> None:
    """
    Verify a fresh bucket serves its capacity immediately.
    """
    # 冷启动不该先付一次等待，否则第一个请求总是慢的
    clock = _FakeClock()

    bucket = TokenBucket(rate=1.0, burst=2, clock=clock, sleep=clock.advance)

    assert [bucket.acquire(), bucket.acquire()] == [0.0, 0.0]


def test_bucket_blocks_when_exhausted() -> None:
    """
    Verify the next request waits one token's worth of time.
    """
    # 速率为每秒 1 个令牌时，超出容量的一次请求必须等满 1 秒
    clock = _FakeClock()
    bucket = TokenBucket(rate=1.0, burst=1, clock=clock, sleep=clock.advance)

    bucket.acquire()
    waited = bucket.acquire()

    assert waited == pytest.approx(1.0)
    assert clock.now == pytest.approx(1.0)


def test_bucket_rejects_non_positive_cost() -> None:
    """
    Verify a zero cost cannot bypass the gate.
    """
    # 成本为 0 会让桶永不减少，等于把限流关掉
    with pytest.raises(SpecError):
        TokenBucket(rate=1.0).acquire(0)


def test_bucket_converts_per_minute_declaration() -> None:
    """
    Verify the per-minute helper keeps the declared rate.
    """
    # 供应商文档按分钟写，换算错误会让实际速率差 60 倍
    bucket = TokenBucket.per_minute(120)

    assert bucket.rate == pytest.approx(2.0)
    assert bucket.burst == 120


def test_secret_masks_every_representation() -> None:
    """
    Verify a secret never prints its value.
    """
    # 日志里出现一次明文就等于泄漏，repr 与 str 都必须是掩码
    secret = Secret("s3cr3t", name="TOKEN")

    assert secret.reveal() == "s3cr3t"
    assert "s3cr3t" not in repr(secret)
    assert "s3cr3t" not in str(secret)
    assert secret.name == "TOKEN"


def test_credential_prefers_the_explicit_value() -> None:
    """
    Verify an explicitly supplied credential wins over the environment.
    """
    # 显式优先是文档承诺的第一步，环境变量只是兜底
    resolved = resolve_credential(
        source="fake",
        name="token",
        value="explicit",
        environ={"DATAINFRA_FAKE_TOKEN": "from-env"},
    )

    assert resolved.reveal() == "explicit"


def test_credential_falls_back_to_the_environment() -> None:
    """
    Verify the conventional variable name is read when no value is given.
    """
    # 变量名规则一旦漂移，容器里的部署会集体失效
    resolved = resolve_credential(
        source="vendor-x",
        name="client_secret",
        environ={"DATAINFRA_VENDOR_X_CLIENT_SECRET": "v"},
    )

    assert resolved.reveal() == "v"
    assert resolved.name == "DATAINFRA_VENDOR_X_CLIENT_SECRET"


def test_credential_failure_names_the_variable_only() -> None:
    """
    Verify the missing-credential error carries no value.
    """
    # 错误对象会进日志，消息里只能出现变量名
    with pytest.raises(AuthError) as caught:
        resolve_credential(source="fake", name="token", environ={})

    assert "DATAINFRA_FAKE_TOKEN" in str(caught.value)
    assert caught.value.source == "fake"


def test_auth_manager_caches_the_token() -> None:
    """
    Verify two header reads produce one token request.
    """
    # 每次取数都换令牌会让配额瞬间耗尽
    client = _FakeTokenClient(expires_in=3600)
    manager = AuthManager(_oauth2(), client=client, clock=client.clock)

    manager.headers()
    headers = manager.headers()

    assert client.calls == 1
    assert headers["Authorization"] == "Bearer t1"


def test_auth_manager_refreshes_before_expiry() -> None:
    """
    Verify a token inside the refresh window is replaced.
    """
    # 临期才刷新，太早刷浪费配额；窗口内必须刷新，否则请求会带着死令牌
    client = _FakeTokenClient(expires_in=120)
    scheme = _oauth2()
    manager = AuthManager(scheme, client=client, clock=client.clock, skew=60.0)

    manager.headers()
    client.clock.now = 70.0
    headers = manager.headers()

    assert client.calls == 2
    assert headers["Authorization"] == "Bearer t2"


def test_auth_manager_refuses_to_renew_static_schemes() -> None:
    """
    Verify a static credential reports that renewal is impossible.
    """
    # 换不出新凭据时告诉内核「别再试」，避免把 401 放大成多次请求
    manager = AuthManager(Bearer(Secret("static")))

    assert manager.refresh() is False


def test_auth_manager_tags_errors_with_the_source() -> None:
    """
    Verify a scheme failure gains the source identifier.
    """
    # 方案不知道自己的源 id，缺了它错误在日志里无法定位
    manager = AuthManager(_BrokenScheme(), source="fake")

    with pytest.raises(AuthError) as caught:
        manager.headers()

    assert caught.value.source == "fake"


def _oauth2() -> OAuth2ClientCredentials:
    """
    Build an OAuth2 scheme.

    :return: Configured scheme.
    """
    # 方案不持有时钟：寿命是相对的，绝对时间由引擎算，双时钟问题因此不存在
    return OAuth2ClientCredentials(
        token_url="https://auth.example.invalid/token",
        client_id="cid",
        client_secret=Secret("csecret"),
    )


################################################################################
# Module Classes
################################################################################
class _FakeClock:
    """
    Clock and sleep in one object, so waiting costs no real time.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(self) -> None:
        """
        Start at epoch zero.
        """
        # 从 0 开始便于断言「等了多少秒」
        self.now = 0.0

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def __call__(self) -> float:
        """
        Return the current fake time.

        :return: Seconds since the clock was created.
        """
        # 既当 clock 又当 sleep，是为了让等待真的推进时间
        return self.now

    def advance(self, seconds: float) -> None:
        """
        Move the clock forward as if the process slept.

        :param seconds: Seconds to advance.
        """
        # 睡眠即时间前进：令牌桶因此能在零真实耗时下正确补令牌
        self.now += seconds


class _FakeTokenClient:
    """
    Token client that counts calls and returns an incrementing token.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(self, expires_in: float = 3600.0) -> None:
        """
        Store the lifetime reported to the scheme.

        :param expires_in: Seconds the returned token stays valid.
        """
        # 每次调用发出一个新令牌，便于断言到底换了几次
        self.calls = 0
        self.expires_in = expires_in
        self.clock = _FakeClock()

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
        Return a token without touching the network.

        :param url: Token endpoint URL, unused.
        :param form: Form fields, unused.
        :param headers: Optional extra headers, unused.
        :return: Token response payload.
        """
        # 计数是唯一断言点：换了几次令牌决定配额消耗
        self.calls += 1
        return {"access_token": f"t{self.calls}", "expires_in": self.expires_in}


class _BrokenScheme:
    """
    Scheme that always fails, to check error tagging.
    """

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def can_renew(self) -> bool:
        """
        Report that nothing can be renewed.

        :return: Always ``False``.
        """
        # 这个桩只用于失败路径，是否可续期不影响断言
        return False

    def authenticate(self, client: TokenClient | None = None) -> AuthResult:
        """
        Fail the way a rejected credential would.

        :param client: Unused.
        :return: Never returns; the annotation only satisfies the protocol.
        :raises AuthError: Always.
        """
        # 故意不带 source，验证引擎会补上
        raise AuthError("rejected")


def test_token_endpoint_must_be_https() -> None:
    """
    Verify the client secret is not posted over plain http.
    """
    # 令牌端点交出的是长期密钥，走明文等于一次性泄漏
    with pytest.raises(AuthError, match="plain http"):
        UrllibTokenClient().post_form("http://api.example.com/token", {})


def test_token_endpoint_on_https_is_allowed_by_the_guard() -> None:
    """
    Verify the guard lets an https endpoint through to the network layer.
    """
    # 这里只断言「没有在守卫处被拦」，真正的网络错误由下一层抛出
    with pytest.raises((AuthError, RateLimitError)) as caught:
        UrllibTokenClient(timeout=0.001, proxies={}).post_form(
            "https://127.0.0.1:9/token", {}
        )

    assert "plain http" not in str(caught.value)


def test_token_endpoint_refuses_file_scheme_even_on_localhost() -> None:
    """
    Verify ``file://localhost/...`` cannot slip past the loopback allowance.
    """
    # 先校验协议族再谈回环放行，否则 file://localhost 会直接读本地文件
    with pytest.raises(AuthError, match="unsupported scheme"):
        UrllibTokenClient().post_form("file://localhost/etc/passwd", {})


def test_token_redirect_refuses_cross_host_and_downgrade() -> None:
    """
    Verify token requests never follow cross-host or https-to-http redirects.
    """
    # 令牌请求携带长期密钥，跨主机或降级重定向都必须直接拦截
    handler = _SameOriginRedirectHandler()
    request = Request("https://auth.example.com:8443/token")

    with pytest.raises(AuthError, match="cross-host"):
        handler.redirect_request(
            request,
            None,
            302,
            "Found",
            Message(),
            "https://evil.example.net:8443/token",
        )
    with pytest.raises(AuthError, match="https-to-http"):
        handler.redirect_request(
            request,
            None,
            302,
            "Found",
            Message(),
            "http://auth.example.com:8443/token",
        )


def test_auth_manager_defaults_to_monotonic_clock() -> None:
    """
    Verify token expiry uses a monotonic clock by default.
    """
    # 单调时钟不受 NTP 校时回拨影响，避免缓存令牌误判过期或永不过期
    manager = AuthManager(Bearer(Secret("static")))

    assert manager.clock is time.monotonic


def test_token_client_rejects_non_positive_timeout() -> None:
    """
    Verify invalid timeouts are rejected at construction time.
    """
    with pytest.raises(SpecError, match="timeout"):
        UrllibTokenClient(timeout=0)
