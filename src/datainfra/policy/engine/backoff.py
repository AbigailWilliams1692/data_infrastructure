################################################################################
# @Project: datainfra
# @File Path: src/datainfra/policy/engine/backoff.py
# @Description: Delay curve used between attempts: exponential, capped and
#               optionally jittered.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import random
from dataclasses import dataclass

# Local Modules
from datainfra.contract.errors import SpecError


################################################################################
# Module Classes
################################################################################
@dataclass(frozen=True, slots=True)
class Backoff:
    """
    Compute how long to wait before the next attempt.

    Exponential with a hard ceiling, because a retry budget that grows without
    bound is indistinguishable from a hang. Jitter is a fraction of the
    computed delay and exists to stop many clients retrying in lockstep after
    one upstream outage.

    :param base: Delay in seconds before the second attempt.
    :param factor: Multiplier applied per additional attempt.
    :param max_delay: Ceiling in seconds, jitter included.
    :param jitter: Fraction of the delay randomised, ``0`` disables it.
    :raises SpecError: If a parameter is outside its meaningful range.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    base: float = 0.5
    factor: float = 2.0
    max_delay: float = 30.0
    jitter: float = 0.25

    def __post_init__(self) -> None:
        """
        Reject curves that cannot produce a sane delay.

        :raises SpecError: If a parameter is outside its meaningful range.
        """
        # base 或 max_delay 非正会让「等待」变成无意义甚至负数
        if self.base <= 0 or self.max_delay <= 0:
            raise SpecError(
                f"base and max_delay must be positive, "
                f"got {self.base}, {self.max_delay}"
            )
        # factor < 1 会让重试越来越急，与退避的意图相反
        if self.factor < 1:
            raise SpecError(f"factor must be >= 1, got {self.factor}")
        # jitter 是延迟的比例，超出 [0, 1] 会得到负延迟
        if not 0.0 <= self.jitter <= 1.0:
            raise SpecError(f"jitter must be within [0, 1], got {self.jitter}")

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def delay(self, attempt: int) -> float:
        """
        Return the wait before attempt ``attempt + 1``.

        :param attempt: One-based number of the attempt that just failed.
        :return: Seconds to wait, never above ``max_delay``.
        :raises SpecError: If ``attempt`` is lower than 1.
        """
        # 第 0 次尝试不存在，传进来说明调用方算错了，尽早暴露
        if attempt < 1:
            raise SpecError(f"attempt must be >= 1, got {attempt}")

        # 指数增长后立刻封顶，避免大 attempt 触发浮点溢出
        raw = self.base * (self.factor ** (attempt - 1))
        capped = min(raw, self.max_delay)
        if self.jitter == 0.0:
            return capped

        # 抖动只在下界以上随机，不产生负数也不突破上限
        spread = capped * self.jitter
        # 抖动不用于安全用途，普通伪随机即可
        jittered = capped + random.uniform(-spread, spread)  # noqa: S311
        return max(0.0, min(self.max_delay, jittered))
