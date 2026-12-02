################################################################################
# @Project: datainfra
# @File Path: src/datainfra/policy/engine/retry.py
# @Description: Retry strategy: decides whether to repeat a failed attempt,
#               how long to wait and how to count what happened.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TypeVar

# Local Modules
from datainfra.contract.errors import DataInfraError, RateLimitError, SpecError
from datainfra.contract.ports import AttemptStats
from datainfra.policy.engine.backoff import Backoff

################################################################################
# Type Aliases
################################################################################
# 策略对结果类型完全透明：它只负责重复调用，不解释返回值
T = TypeVar("T")


################################################################################
# Module Classes
################################################################################
@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """
    Repeat a call while the failure says retrying can help.

    The retry decision is read from the error, never from the exception type:
    a transport that classifies a 400 as non-retryable is obeyed, and a source
    that marks a failure ``retryable=False`` is never repeated. That keeps the
    knowledge where it belongs — in the component that saw the failure.

    :param max_attempts: Total attempts allowed, including the first one.
    :param backoff: Delay curve between attempts.
    :param sleep: Sleep function, injectable so tests need no real waiting.
    :raises SpecError: If ``max_attempts`` is lower than 1.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    max_attempts: int = 3
    backoff: Backoff = field(default_factory=Backoff)
    sleep: Callable[[float], None] = time.sleep

    def __post_init__(self) -> None:
        """
        Reject a budget that allows no attempt at all.

        :raises SpecError: If ``max_attempts`` is lower than 1.
        """
        # 0 次尝试意味着调用必然失败却不发出任何请求
        if self.max_attempts < 1:
            raise SpecError(f"max_attempts must be >= 1, got {self.max_attempts}")

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def run(self, call: Callable[[], T]) -> tuple[T, AttemptStats]:
        """
        Invoke ``call`` until it succeeds or the budget is exhausted.

        :param call: Zero-argument callable performing one physical attempt.
        :return: Result of the successful attempt and the attempt statistics.
        :raises DataInfraError: The last failure, with ``attempt`` set to the
            number of attempts actually made.
        """
        attempt = 1
        while True:
            try:
                result = call()
            except DataInfraError as error:
                # 不可重试的错误立刻上抛，重试只会浪费配额
                if not error.retryable or attempt >= self.max_attempts:
                    error.attempt = attempt
                    raise

                # 服务端给了 Retry-After 就服从它，但不少于本地退避
                wait = max(self._delay(attempt, error), self._hint(error))
                self.sleep(wait)
                attempt += 1
                continue

            return result, AttemptStats(attempts=attempt, retries=attempt - 1)

    ############################################################################
    # Helper Methods
    ############################################################################
    def _delay(self, attempt: int, error: DataInfraError) -> float:
        """
        Return the local backoff for the next attempt.

        :param attempt: One-based number of the attempt that just failed.
        :param error: Failure that triggered the retry.
        :return: Seconds to wait.
        """
        # 曲线本身与错误无关；服务端提示在 _hint 里单独取最大值
        return self.backoff.delay(attempt)

    def _hint(self, error: DataInfraError) -> float:
        """
        Return the server supplied wait, or zero when absent.

        :param error: Failure that triggered the retry.
        :return: Seconds the remote side asked to wait, ``0.0`` when unknown.
        """
        # 只有限流错误携带 Retry-After，其余错误没有服务端提示可用
        if isinstance(error, RateLimitError) and error.retry_after is not None:
            return error.retry_after
        return 0.0
