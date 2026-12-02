################################################################################
# @Project: datainfra
# @File Path: tests/contract/test_public_surface.py
# @Description: Contract checks that hold for every release: the
#               exported surface stays a single error root with
#               machine-readable fields.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-01
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from typing import Final

# Local Modules
import datainfra
from datainfra import DataInfraError, ErrorStage

################################################################################
# Module Constants
################################################################################
# 结构化错误的字段集合是与下游的契约，增删都属破坏性变更
ERROR_FIELDS: Final[frozenset[str]] = frozenset(
    {"type", "message", "stage", "source", "dataset", "retryable", "attempt"}
)


################################################################################
# Module Functions
################################################################################
def test_every_exported_error_shares_one_root() -> None:
    """
    Verify callers can always catch a single root exception.
    """
    # 只写一个 except DataInfraError 是这套错误树的核心承诺
    for name in datainfra.__all__:
        exported = getattr(datainfra, name)
        if not isinstance(exported, type):
            continue
        if not issubclass(exported, Exception):
            continue
        assert issubclass(exported, DataInfraError), name


def test_stage_values_are_snake_case() -> None:
    """
    Verify stage values stay machine friendly for agents and logs.
    """
    # 阶段值会进入 JSON 与 tool 描述，不允许出现空格或大写
    for stage in ErrorStage:
        assert stage.value == stage.value.lower()
        assert " " not in stage.value


def test_error_dict_has_stable_fields() -> None:
    """
    Verify every error serializes to the documented field set.
    """
    # 字段集合稳定是 MCP 与日志管道的前提
    payload = DataInfraError("boom").to_dict()

    assert set(payload) == ERROR_FIELDS


def test_private_names_are_not_exported() -> None:
    """
    Verify ``__all__`` exposes no private implementation names.
    """
    # 唯一例外是版本号，它对使用者是必要信息
    exported = {name for name in datainfra.__all__ if name.startswith("_")}

    assert exported == {"__version__"}
