################################################################################
# @Project: datainfra
# @File Path: scripts/check_composition.py
# @Description: Verify the witness registry: every mechanism must be
#               proven composable with at least two others.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-01
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Final, NamedTuple

################################################################################
# Module Constants
################################################################################
# 每个机制至少要出现在两个见证组合里，少于两个就无法证明它与其余轴正交
MIN_WITNESSES_PER_MECHANISM: Final[int] = 2

# 一个见证组合至少跨两根轴，否则它只测了一个部件，不等于组合
MIN_PARTS_PER_WITNESS: Final[int] = 2

# 与 check_imports.py 一致的退出码约定
EXIT_OK: Final[int] = 0
EXIT_VIOLATIONS: Final[int] = 1

DEFAULT_REGISTRY: Final[str] = "tests/contract/mechanisms.json"


################################################################################
# Module Functions
################################################################################
def parse_registry(payload: object) -> Registry:
    """
    Parse the witness registry payload into a typed structure.

    :param payload: Decoded JSON value.
    :return: Parsed registry.
    :raises ValueError: If the payload does not match the expected shape.
    """
    # 手工校验而不用 pydantic：本脚本属于 core 之外的资产，也不该引入依赖
    if not isinstance(payload, dict):
        raise ValueError("registry root must be an object")

    raw_mechanisms = payload.get("mechanisms", [])
    if not isinstance(raw_mechanisms, list):
        raise ValueError("'mechanisms' must be a list")
    mechanisms = tuple(str(item) for item in raw_mechanisms)

    raw_witnesses = payload.get("witnesses", [])
    if not isinstance(raw_witnesses, list):
        raise ValueError("'witnesses' must be a list")
    witnesses = tuple(_parse_witness(item) for item in raw_witnesses)
    return Registry(mechanisms, witnesses)


def validate(registry: Registry) -> list[str]:
    """
    Check that every declared mechanism is covered by enough witnesses.

    :param registry: Parsed registry.
    :return: Violation messages, empty when the registry is compliant.
    """
    # 三类问题分别报：未声明却被引用、声明了但从没被组合、组合本身不成组合
    problems: list[str] = []
    declared = set(registry.mechanisms)
    covered: dict[str, int] = dict.fromkeys(registry.mechanisms, 0)

    for witness in registry.witnesses:
        if len(witness.parts) < MIN_PARTS_PER_WITNESS:
            problems.append(
                f"witness '{witness.name}' composes "
                f"{len(witness.parts)} part(s), need at least "
                f"{MIN_PARTS_PER_WITNESS}"
            )
        for axis, mechanism in witness.parts.items():
            if mechanism not in declared:
                problems.append(
                    f"witness '{witness.name}' references undeclared "
                    f"mechanism '{mechanism}' on axis '{axis}'"
                )
                continue
            covered[mechanism] += 1

    for mechanism, count in sorted(covered.items()):
        if count < MIN_WITNESSES_PER_MECHANISM:
            problems.append(
                f"mechanism '{mechanism}' has {count} witness(es), "
                f"need at least {MIN_WITNESSES_PER_MECHANISM}"
            )
    return problems


def build_parser() -> argparse.ArgumentParser:
    """
    Build the command line parser.

    :return: Configured parser.
    """
    # 默认从仓库根解析，允许 CI 显式指定以便对故意违规的 fixture 跑反例
    parser = argparse.ArgumentParser(
        description="Validate the datainfra witness registry."
    )
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--registry", default=DEFAULT_REGISTRY)
    return parser


def main(argv: list[str] | None = None) -> int:
    """
    Validate the registry and return the process exit code.

    :param argv: Arguments to parse, defaults to ``sys.argv[1:]``.
    :return: ``0`` clean, ``1`` violations or unreadable registry.
    """
    # 读不到文件与形状错误都按违规处理，门禁不能因为缺文件而假绿
    args = build_parser().parse_args(argv)
    path = args.root / args.registry
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        registry = parse_registry(payload)
    except (OSError, ValueError) as error:
        print(f"ERROR {path}: {error}")
        return EXIT_VIOLATIONS

    problems = validate(registry)
    for problem in problems:
        print(f"ERROR {problem}")
    print(
        f"checked {len(registry.mechanisms)} mechanisms, "
        f"{len(registry.witnesses)} witnesses, {len(problems)} violations"
    )
    return EXIT_VIOLATIONS if problems else EXIT_OK


def _parse_witness(payload: object) -> Witness:
    """
    Parse one witness entry.

    :param payload: Decoded JSON value for a single witness.
    :return: Parsed witness.
    :raises ValueError: If the entry does not match the expected shape.
    """
    # 见证必须是「轴 → 机制」的映射，轴名不合法的组合没有证明力
    if not isinstance(payload, dict):
        raise ValueError("each witness must be an object")
    name = payload.get("name")
    if not isinstance(name, str) or not name:
        raise ValueError("witness requires a non-empty 'name'")
    raw_parts = payload.get("parts")
    if not isinstance(raw_parts, dict):
        raise ValueError(f"witness '{name}' requires a 'parts' object")
    parts = {str(axis): str(mechanism) for axis, mechanism in raw_parts.items()}
    return Witness(name, parts)


################################################################################
# Module Classes
################################################################################
class Witness(NamedTuple):
    """
    One recorded composition that exercises several axes at once.

    :param name: Stable witness name, referenced by failure messages.
    :param parts: Axis name to mechanism name.
    """

    name: str
    parts: dict[str, str]


class Registry(NamedTuple):
    """
    Declared mechanisms and the witnesses that cover them.

    :param mechanisms: Every mechanism expected to be composable.
    :param witnesses: Recorded compositions, each spanning at least two axes.
    """

    mechanisms: tuple[str, ...]
    witnesses: tuple[Witness, ...]


################################################################################
# Script Entry Point
################################################################################
if __name__ == "__main__":
    # 退出码供 CI 判定，禁止在此处吞掉结果
    sys.exit(main())
