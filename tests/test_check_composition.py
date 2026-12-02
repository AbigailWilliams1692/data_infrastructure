################################################################################
# @Project: datainfra
# @File Path: tests/test_check_composition.py
# @Description: Tests for the witness gate, including synthetic
#               registries that must fail.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-01
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries

# Local Modules
import check_composition


################################################################################
# Module Functions
################################################################################
def test_empty_registry_is_valid() -> None:
    """
    Verify an empty registry is accepted, so P0 can ship before any mechanism.
    """
    # 空登记表是 P0 的合法状态，门禁不能在无机制时误报
    registry = check_composition.Registry(mechanisms=(), witnesses=())

    assert check_composition.validate(registry) == []


def test_mechanism_needs_two_witnesses() -> None:
    """
    Verify a mechanism covered by a single witness is reported.
    """
    # 一个见证证明不了正交，只证明它和自己能拼
    registry = check_composition.Registry(
        mechanisms=("http", "json"),
        witnesses=(
            check_composition.Witness("w1", {"transport": "http", "reader": "json"}),
        ),
    )

    problems = check_composition.validate(registry)

    assert len(problems) == 2
    assert all("need at least 2" in problem for problem in problems)


def test_undeclared_mechanism_is_reported() -> None:
    """
    Verify a witness referencing an unknown mechanism is reported.
    """
    # 引用了没声明的机制说明登记表没跟上实现
    registry = check_composition.Registry(
        mechanisms=("http",),
        witnesses=(
            check_composition.Witness("w1", {"transport": "http", "reader": "json"}),
            check_composition.Witness("w2", {"transport": "http", "reader": "xml"}),
        ),
    )

    problems = check_composition.validate(registry)

    assert any("undeclared" in problem for problem in problems)


def test_single_part_witness_is_reported() -> None:
    """
    Verify a witness spanning one axis is reported.
    """
    # 只写一根轴的不是组合，是单元测试
    registry = check_composition.Registry(
        mechanisms=("http",),
        witnesses=(
            check_composition.Witness("w1", {"transport": "http"}),
            check_composition.Witness("w2", {"transport": "http"}),
        ),
    )

    problems = check_composition.validate(registry)

    assert any(
        "need at least 2" in problem and "parts" not in problem for problem in problems
    )


def test_compliant_registry_passes() -> None:
    """
    Verify a properly covered registry reports nothing.
    """
    # 每个机制出现在两个跨轴组合里，这才是 P1 之后的常态
    registry = check_composition.Registry(
        mechanisms=("http", "json"),
        witnesses=(
            check_composition.Witness("w1", {"transport": "http", "reader": "json"}),
            check_composition.Witness(
                "w2", {"transport": "http", "reader": "json", "auth": "json"}
            ),
        ),
    )

    assert check_composition.validate(registry) == []


def test_parse_rejects_malformed_payload() -> None:
    """
    Verify malformed registries raise instead of being silently ignored.
    """
    # 形状错误必须炸，否则一份空文件就能让门禁永远绿
    for payload in (
        [],
        {"mechanisms": "http"},
        {"witnesses": [{"name": "w1"}]},
    ):
        try:
            check_composition.parse_registry(payload)
        except ValueError:
            continue
        raise AssertionError(f"payload should be rejected: {payload!r}")


def test_repository_registry_is_valid() -> None:
    """
    Verify the registry shipped in the repository passes the gate.
    """
    # 仓库自带的登记表必须始终可用，否则 CI 第一步就红
    assert check_composition.main([]) == 0
