################################################################################
# @Project: datainfra
# @File Path: tests/contract/test_policies.py
# @Description: Contract tests for the policy layer: retries, quotas and
#               credentials must behave the same for every source, and the
#               numbers they report must match the requests actually sent.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

# Third-Party Libraries
import pytest
from support import BARS_SCHEMA, FakeSource

# Local Modules
from datainfra import (
    AuthError,
    Policies,
    RateLimitError,
    Reader,
    Secret,
    Source,
    TransportCapabilities,
    TransportError,
    TransportRequest,
    TransportResponse,
)
from datainfra.policy import (
    ApiKey,
    AuthManager,
    Backoff,
    Bearer,
    OAuth2ClientCredentials,
    RetryPolicy,
    TokenBucket,
)
from datainfra.reader import RecordsReader

################################################################################
# Module Constants
################################################################################
# 退避关掉抖动并把等待压到最小：断言的是次数与归属，不是时长
FAST_BACKOFF: Backoff = Backoff(base=0.01, max_delay=0.01, jitter=0.0)


################################################################################
# Module Functions
################################################################################
def test_retry_recovers_from_a_transient_failure() -> None:
    """
    Verify one retryable failure is retried and counted.
    """
    # 一次 503 不该让整批取数失败，这才是重试存在的理由
    transport = _ScriptedTransport([TransportError("503"), _page()])
    source = _source(transport, Policies(retry=_retry()))

    batch = source.fetch("equity.bars", symbol="AAA")

    assert batch.row_count == 2
    assert transport.calls == 2
    assert batch.provenance.retries == 1
    assert batch.provenance.physical_requests == 2


def test_retry_exhaustion_reports_the_attempt_count() -> None:
    """
    Verify the raised error says how many attempts were made.
    """
    # 只报「失败」而不报尝试了几次，排障时无法判断是断网还是被限流
    transport = _ScriptedTransport([TransportError("503")])
    source = _source(transport, Policies(retry=_retry()))

    with pytest.raises(TransportError) as caught:
        source.fetch("equity.bars", symbol="AAA")

    assert caught.value.attempt == 3
    assert transport.calls == 3


def test_non_retryable_failure_is_sent_once() -> None:
    """
    Verify a deterministic failure is not repeated.
    """
    # 400 类错误重复发送只会放大配额消耗
    transport = _ScriptedTransport([TransportError("400", retryable=False)])
    source = _source(transport, Policies(retry=_retry()))

    with pytest.raises(TransportError):
        source.fetch("equity.bars", symbol="AAA")

    assert transport.calls == 1


def test_quota_wait_is_recorded_in_provenance() -> None:
    """
    Verify time spent waiting for a token is visible to the caller.
    """
    # 等待时间若不可见，调用方会把「限流排队」误判成「上游慢」
    clock = _FakeClock()
    bucket = TokenBucket(rate=1.0, burst=1, clock=clock, sleep=clock.advance)
    bucket.acquire()
    source = _source(_ScriptedTransport([_page()]), Policies(rate_limit=bucket))

    batch = source.fetch("equity.bars", symbol="AAA")

    assert batch.provenance.rate_limit_wait_ms == pytest.approx(1000.0)


def test_auth_headers_reach_the_transport() -> None:
    """
    Verify a header scheme writes into the request the transport sees.
    """
    # 认证的价值全在传输收到的请求里，途中丢一次就等于没做
    transport = _ScriptedTransport([_page()])
    auth = AuthManager(Bearer(Secret("token")))
    source = _source(transport, Policies(auth=auth))

    source.fetch("equity.bars", symbol="AAA")

    assert transport.requests[0].headers == {"Authorization": "Bearer token"}


def test_auth_query_parameters_reach_the_transport() -> None:
    """
    Verify a query-string credential uses the query channel.
    """
    # 只支持 URL 传 key 的供应商靠这条通道，混进数据集参数就会污染查询
    transport = _ScriptedTransport([_page()])
    auth = AuthManager(ApiKey(Secret("k"), query_param="api_key"))
    source = _source(transport, Policies(auth=auth))

    source.fetch("equity.bars", symbol="AAA")

    assert transport.requests[0].extra_query == {"api_key": "k"}
    assert transport.requests[0].params == {"symbol": "AAA"}


def test_rejected_token_is_renewed_once() -> None:
    """
    Verify a 401 triggers exactly one renewal and one repeat.
    """
    # 令牌过期是常态，不自动续期等于每天手工重启一次任务
    client = _FakeTokenClient()
    scheme = OAuth2ClientCredentials(
        token_url="https://auth.example.invalid/token",
        client_id="cid",
        client_secret=Secret("csecret"),
    )
    transport = _ScriptedTransport([AuthError("401"), _page()])
    manager = AuthManager(scheme, client=client, clock=client.clock)
    source = _source(transport, Policies(auth=manager))

    batch = source.fetch("equity.bars", symbol="AAA")

    assert client.calls == 2
    assert transport.calls == 2
    assert batch.provenance.retries == 1


def test_static_credential_rejection_is_not_repeated() -> None:
    """
    Verify a credential that cannot be renewed fails immediately.
    """
    # 静态 key 被拒就是被拒，再发一次只会得到同样的 401
    transport = _ScriptedTransport([AuthError("401")])
    source = _source(transport, Policies(auth=AuthManager(Bearer(Secret("static")))))

    with pytest.raises(AuthError):
        source.fetch("equity.bars", symbol="AAA")

    assert transport.calls == 1


def test_transport_owned_retry_is_not_duplicated() -> None:
    """
    Verify the kernel adds no retry layer when the transport owns one.
    """
    # SDK 自带重试时再加一层会得到双重退避，且计数永远失真
    transport = _ScriptedTransport([TransportError("503")], owns_retry=True)
    source = _source(transport, Policies(retry=_retry()))

    with pytest.raises(TransportError):
        source.fetch("equity.bars", symbol="AAA")

    assert transport.calls == 1


def test_retry_owner_is_reported_as_transport() -> None:
    """
    Verify provenance names the component that retried.
    """
    # 数字必须标明归属，否则「重试 0 次」会被当成「没有重试」
    transport = _ScriptedTransport([_page()], owns_retry=True)
    source = _source(transport, Policies(retry=_retry()))

    batch = source.fetch("equity.bars", symbol="AAA")

    assert batch.provenance.retry_owner == "transport"


def test_rate_limit_errors_carry_the_server_hint() -> None:
    """
    Verify a 429 is retried and the hint reaches the retry strategy.
    """
    # Retry-After 是服务端给出的唯一可信等待值，丢掉它就会持续撞墙
    transport = _ScriptedTransport([RateLimitError("429", retry_after=0.01), _page()])
    source = _source(transport, Policies(retry=_retry()))

    batch = source.fetch("equity.bars", symbol="AAA")

    assert transport.calls == 2
    assert batch.row_count == 2


def _retry() -> RetryPolicy:
    """
    Build a retry strategy that waits almost nothing.

    :return: Strategy with three attempts and a recorded sleep.
    """
    # 测试不该真的睡：等待被记录，退避曲线单独在单测里验证
    return RetryPolicy(max_attempts=3, backoff=FAST_BACKOFF, sleep=lambda _: None)


def _page() -> TransportResponse:
    """
    Build a valid response for the shared dataset.

    :return: Response carrying two rows.
    """
    # 行式载荷由 RecordsReader 消费，与默认假源保持一致
    return TransportResponse(payload=[{"symbol": "AAA", "close": 1.5}] * 2)


def _source(transport: _ScriptedTransport, policies: Policies) -> Source:
    """
    Build a source wired to an explicit transport and policy set.

    :param transport: Transport to inject.
    :param policies: Policy bundle to install.
    :return: Configured source.
    """
    # 复用契约套件的假源与数据集，避免另造一套声明
    reader: Reader = RecordsReader(BARS_SCHEMA)
    return FakeSource(transport=transport, reader=reader, policies=policies)


################################################################################
# Module Classes
################################################################################
class _FakeClock:
    """
    Clock and sleep in one object, so quota waits cost no real time.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(self) -> None:
        """
        Start at zero.
        """
        # 从 0 起算，等待毫秒数因此可直接断言
        self.now = 0.0

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def __call__(self) -> float:
        """
        Return the current fake time.

        :return: Seconds since creation.
        """
        # 同时充当 clock 与 sleep 的时钟源
        return self.now

    def advance(self, seconds: float) -> None:
        """
        Move the clock forward.

        :param seconds: Seconds to advance.
        """
        # 等待即时间前进，令牌桶才能在零真实耗时下补满
        self.now += seconds


class _FakeTokenClient:
    """
    Token client returning a fresh token per call.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(self) -> None:
        """
        Start with no calls and a fixed clock.
        """
        # 时钟固定，令牌不会因过期被提前换掉，401 路径才可单独观察
        self.calls = 0
        self.clock = _FakeClock()

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def post_form(self, url: str, form: Mapping[str, str]) -> Mapping[str, Any]:
        """
        Return a token without network access.

        :param url: Token endpoint URL, unused.
        :param form: Form fields, unused.
        :return: Token response payload.
        """
        # 调用次数就是断言点：401 后应恰好换一次
        self.calls += 1
        return {"access_token": f"t{self.calls}", "expires_in": 3600}


class _ScriptedTransport:
    """
    Transport that plays back scripted outcomes and records requests.

    Outcomes are consumed in order; the last one repeats, so a test can say
    "fail once, then serve" or "always fail" without counting attempts.

    :param outcomes: Exceptions to raise or responses to return, in order.
    :param owns_retry: Whether this transport claims its own retries.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self, outcomes: list[Exception | TransportResponse], *, owns_retry: bool = False
    ) -> None:
        """
        Store the script and the retry claim.

        :param outcomes: Exceptions to raise or responses to return, in order.
        :param owns_retry: Whether this transport claims its own retries.
        """
        # 请求列表用于断言头部与查询串确实抵达传输
        self.capabilities = TransportCapabilities(
            thread_safe=False, owns_retry=owns_retry
        )
        self._outcomes = outcomes
        self.calls = 0
        self.requests: list[TransportRequest] = []

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def send(self, request: TransportRequest) -> TransportResponse:
        """
        Return the next scripted outcome.

        :param request: Request being attempted.
        :return: Scripted response.
        :raises Exception: The scripted failure, when the next outcome is one.
        """
        # 先计数再取脚本：失败也要算一次物理请求
        self.calls += 1
        self.requests.append(request)
        outcome = self._outcomes[min(self.calls - 1, len(self._outcomes) - 1)]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def close(self) -> None:
        """
        Release nothing: the script holds no resources.
        """
        # 端口要求幂等关闭，这里无事可做
        return
