################################################################################
# @Project: datainfra
# @File Path: src/datainfra/contract/query.py
# @Description: Typed query and paging cursor carried through the pipeline.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-01
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

# Local Modules
from datainfra.contract.errors import SpecError


################################################################################
# Module Classes
################################################################################
@dataclass(frozen=True, slots=True)
class Cursor:
    """
    Position of the next page.

    Exactly one field is set per cursor: the pipeline never needs to know which
    remote paging style is in use, only how to hand the value back.

    :param token: Opaque server token, used by cursor based APIs.
    :param offset: Row offset, used by offset based APIs.
    :param next_url: Absolute URL of the next page, used by link based APIs.
    :raises SpecError: If zero or more than one field is set.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    token: str | None = None
    offset: int | None = None
    next_url: str | None = None

    def __post_init__(self) -> None:
        """
        Enforce that exactly one paging position is set.

        :raises SpecError: If the cursor is ambiguous or empty.
        """
        # 全空的游标与「没有下一页」无法区分，多个值则说明调用方拼错了游标
        set_fields = [
            name
            for name, value in (
                ("token", self.token),
                ("offset", self.offset),
                ("next_url", self.next_url),
            )
            if value is not None
        ]
        if len(set_fields) != 1:
            raise SpecError(
                f"cursor must set exactly one position, got {set_fields or 'none'}"
            )
        if self.offset is not None and self.offset < 0:
            raise SpecError(f"cursor offset must be >= 0, got {self.offset}")


@dataclass(frozen=True, slots=True)
class Query:
    """
    Validated request passed from the facade into the kernel.

    Parameters are already coerced against the dataset declaration, so nothing
    downstream needs to re-check them. The mapping is read-only by convention
    and the object is intentionally not hashable.

    :param dataset: Dataset name that was resolved.
    :param params: Validated parameters, keyed by declared name.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    dataset: str
    params: Mapping[str, Any] = field(default_factory=dict)

    ############################################################################
    # Utility Methods
    ############################################################################
    def get(self, name: str, default: Any = None) -> Any:
        """
        Read one parameter.

        :param name: Declared parameter name.
        :param default: Value returned when the parameter is absent.
        :return: Parameter value or ``default``.
        """
        # 提供与 dict 一致的读取方式，避免调用方再拿到底层映射
        return self.params.get(name, default)
