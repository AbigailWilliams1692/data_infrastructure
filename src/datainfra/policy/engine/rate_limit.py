################################################################################
# @Project: datainfra
# @File Path: src/datainfra/policy/engine/rate_limit.py
# @Description: Quota gate: a token bucket that blocks until a request is
#               allowed, and reports how long it blocked.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

# Local Modules
from datainfra.contract.errors import SpecError

################################################################################
# Module Constants
################################################################################
# 一秒钟的秒数：速率以「每秒令牌数」表达，构造便利方法负责换算
_SECONDS_PER_MINUTE = 60.0


################################################################################
# Module Classes
################################################################################
@dataclass(slots=True)
class TokenBucket:
    """
    Allow ``rate`` requests per second, with a bounded burst.

    A limiter blocks rather than refuses: refusing would push the scheduling
    decision back to every caller, which is the duplication the kernel exists to
    remove. Callers are serialised by an internal lock, so one bucket shared by
    several threads still honours the configured rate.

    :param rate: Sustained requests per second, must be positive.
    :param burst: Tokens the bucket can hold, must be at least 1.
    :param clock: Monotonic clock, injectable for deterministic tests.
    :param sleep: Sleep function, injectable for deterministic tests.
    :raises SpecError: If ``rate`` or ``burst`` is outside its range.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    rate: float
    burst: int = 1
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    _tokens: float = field(default=0.0, init=False, repr=False)
    _updated_at: float = field(default=0.0, init=False, repr=False)
    _lock: threading.Lock = field(
        default_factory=threading.Lock, init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        """
        Validate the rate and start with a full bucket.

        :raises SpecError: If ``rate`` or ``burst`` is outside its range.
        """
        # 速率为 0 会让每次取令牌都等无穷久
        if self.rate <= 0:
            raise SpecError(f"rate must be positive, got {self.rate}")
        # 桶容量小于 1 连一次请求都放不下
        if self.burst < 1:
            raise SpecError(f"burst must be >= 1, got {self.burst}")

        # 从满桶开始：冷启动不该先付一次等待
        self._tokens = float(self.burst)
        self._updated_at = self.clock()

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def acquire(self, cost: float = 1.0) -> float:
        """
        Block until ``cost`` tokens are available, then consume them.

        :param cost: Tokens this request consumes, usually ``1``.
        :return: Seconds spent waiting, ``0.0`` when the bucket had room.
        :raises SpecError: If ``cost`` is not positive.
        """
        # 成本非正会让桶永不减少，等于绕过了限流
        if cost <= 0:
            raise SpecError(f"cost must be positive, got {cost}")

        # 整个「判断 + 等待 + 扣减」在一把锁内完成，否则并发下会超发
        with self._lock:
            self._refill()
            if self._tokens >= cost:
                self._tokens -= cost
                return 0.0

            # 欠多少令牌就等多久，等待期间桶按速率补满
            wait = (cost - self._tokens) / self.rate
            self.sleep(wait)
            self._refill()
            self._tokens = max(0.0, self._tokens - cost)
            return wait

    ############################################################################
    # Utility Methods
    ############################################################################
    @classmethod
    def per_minute(cls, requests: int, *, burst: int | None = None) -> "TokenBucket":
        """
        Build a bucket expressed in requests per minute.

        :param requests: Allowed requests per minute, must be positive.
        :param burst: Bucket size, defaults to the per-minute allowance.
        :return: Configured bucket.
        :raises SpecError: If ``requests`` is not positive.
        """
        # 按分钟声明是供应商文档的写法，换算放在这里而不是调用方
        if requests < 1:
            raise SpecError(f"requests must be >= 1, got {requests}")
        return cls(
            rate=requests / _SECONDS_PER_MINUTE,
            burst=burst if burst is not None else requests,
        )

    ############################################################################
    # Helper Methods
    ############################################################################
    def _refill(self) -> None:
        """
        Add the tokens that accrued since the last update.
        """
        # 补满到上限即可，多出来的时间不累积成未来的突发额度
        now = self.clock()
        elapsed = max(0.0, now - self._updated_at)
        self._tokens = min(float(self.burst), self._tokens + elapsed * self.rate)
        self._updated_at = now
