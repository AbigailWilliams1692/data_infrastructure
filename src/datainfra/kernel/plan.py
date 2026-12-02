################################################################################
# @Project: datainfra
# @File Path: src/datainfra/kernel/plan.py
# @Description: Execution plan: the ordered steps one fetch turns into.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-01
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

# Local Modules
from datainfra.contract.errors import SpecError
from datainfra.contract.query import Cursor


################################################################################
# Module Classes
################################################################################
@dataclass(frozen=True, slots=True)
class Step:
    """
    One physical request the kernel is going to perform.

    :param index: Zero-based position in the plan, used for tracing and by
        scripted test transports.
    :param cursor: Position to continue from, ``None`` for the first step.
    :param params: Parameters overriding the query for this step alone. This is
        how a time window plan sends a different range per request without the
        caller ever seeing the split.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    index: int
    cursor: Cursor | None = None
    params: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Plan:
    """
    Ordered steps produced from one query.

    Sources only ever produce a plan, never a loop: the loop, the retries and
    the accounting live in the kernel (ADR-0005). A plan is either fully known
    up front, or static with ``follow_cursor`` set so the kernel keeps going as
    long as the transport hands back a cursor — link-based APIs can only reveal
    the next page after the previous response (ADR-0013).

    :param steps: Steps known before the first request.
    :param follow_cursor: Whether to keep requesting while responses carry a
        cursor instead of stopping after the declared steps.
    :param max_steps: Hard ceiling on requests, so a looping cursor fails loudly
        instead of running forever.
    :raises SpecError: If the plan is empty, indexes are not sequential, or the
        ceiling is not positive.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    steps: tuple[Step, ...]
    follow_cursor: bool = False
    max_steps: int = 100

    def __post_init__(self) -> None:
        """
        Reject plans the kernel cannot execute predictably.

        :raises SpecError: If the plan is empty, indexes are not sequential, or
            the ceiling is not positive.
        """
        # 空计划会让一次取数发出零个请求却返回空结果，属于沉默的错误
        if not self.steps:
            raise SpecError("plan must contain at least one step")

        # 序号必须是 0..n-1，否则观测里的 step 标签会出现空洞或重复
        expected = tuple(range(len(self.steps)))
        actual = tuple(step.index for step in self.steps)
        if actual != expected:
            raise SpecError(f"plan step indexes must be {expected}, got {actual}")

        # 追游标必须有上限：远端游标环回时，无上限等于挂死
        if self.max_steps < 1:
            raise SpecError(f"max_steps must be >= 1, got {self.max_steps}")

    ############################################################################
    # Default Methods
    ############################################################################
    def __iter__(self) -> Iterator[Step]:
        """
        Iterate over the steps in order.

        :return: Iterator of steps.
        """
        # 内核对计划的唯一消费方式就是顺序遍历
        return iter(self.steps)

    def __len__(self) -> int:
        """
        Return the number of steps.

        :return: Step count.
        """
        # 计划长度即物理请求数的下界，重试之外不应再增加
        return len(self.steps)

    ############################################################################
    # Utility Methods
    ############################################################################
    @classmethod
    def single(cls, *, follow_cursor: bool = False, max_steps: int = 100) -> Plan:
        """
        Build the default one-request plan.

        :param follow_cursor: Whether the kernel should keep requesting while
            responses carry a cursor.
        :param max_steps: Hard ceiling on requests when following a cursor.
        :return: Plan with a single step and no cursor.
        """
        # 大多数源一次请求就能取完；链接式分页只需要多开一个开关
        return cls(
            steps=(Step(index=0),),
            follow_cursor=follow_cursor,
            max_steps=max_steps,
        )
