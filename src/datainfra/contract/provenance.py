################################################################################
# @Project: datainfra
# @File Path: src/datainfra/contract/provenance.py
# @Description: Where a batch came from and what it cost to obtain.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-01
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

# Local Modules
from datainfra.contract.errors import SpecError


################################################################################
# Module Classes
################################################################################
@dataclass(frozen=True, slots=True)
class Provenance:
    """
    Traceability record attached to every batch.

    Without it a caller cannot tell a cached batch from a fresh one, or a
    single request from twenty. Every field is filled by the kernel, never by
    a source implementation.

    :param source: Identifier of the source that produced the batch.
    :param dataset: Dataset name that was fetched.
    :param requested_at: Timezone-aware moment the fetch started.
    :param duration_ms: Wall clock duration in milliseconds.
    :param physical_requests: Requests actually sent, retries included.
    :param retries: Retries performed for this fetch.
    :param rate_limit_wait_ms: Milliseconds spent waiting for quota tokens.
    :param retry_owner: Layer responsible for retrying, not a count: ``kernel``
        when the retry policy is active, ``transport`` when the client SDK owns
        retrying, ``none`` when nothing would retry at all. ``kernel`` together
        with ``retries=0`` therefore means "retries were possible but unused",
        and ``none`` means "a zero here carries no information".
    :param cache_hit: Whether the batch was served from a cache.
    :param params: Validated parameters used for the fetch.
    :raises SpecError: If ``requested_at`` carries no timezone or counters are
        negative.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    source: str
    dataset: str
    requested_at: datetime
    duration_ms: float
    physical_requests: int
    retries: int = 0
    rate_limit_wait_ms: float = 0.0
    retry_owner: str = "kernel"
    cache_hit: bool = False
    params: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """
        Reject records that would make timeline reconstruction impossible.

        :raises SpecError: If the timestamp is naive or a counter is negative.
        """
        # 无时区的时间戳在跨机器日志里无法排序，必须在构造期拒绝
        if self.requested_at.tzinfo is None:
            raise SpecError("requested_at must be timezone-aware")
        if self.physical_requests < 0:
            raise SpecError(
                f"physical_requests must be >= 0, got {self.physical_requests}"
            )
        if self.retries < 0:
            raise SpecError(f"retries must be >= 0, got {self.retries}")
        if self.rate_limit_wait_ms < 0:
            raise SpecError(
                f"rate_limit_wait_ms must be >= 0, got {self.rate_limit_wait_ms}"
            )
        if self.duration_ms < 0:
            raise SpecError(f"duration_ms must be >= 0, got {self.duration_ms}")

    ############################################################################
    # Utility Methods
    ############################################################################
    def as_dict(self) -> dict[str, Any]:
        """
        Serialize the provenance for logs and export.

        :return: JSON-serializable mapping with a stable key set.
        """
        # 时间统一输出 ISO 8601，日志与 MCP 响应都能直接消费
        return {
            "source": self.source,
            "dataset": self.dataset,
            "requested_at": self.requested_at.isoformat(),
            "duration_ms": self.duration_ms,
            "physical_requests": self.physical_requests,
            "retries": self.retries,
            "rate_limit_wait_ms": self.rate_limit_wait_ms,
            "retry_owner": self.retry_owner,
            "cache_hit": self.cache_hit,
            "params": dict(self.params),
        }
