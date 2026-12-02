################################################################################
# @Project: datainfra
# @File Path: scripts/check_imports.py
# @Description: Governance gate: zero third-party imports in core,
#               one-way layer dependencies, and change-shape
#               classification of a git diff.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-01
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from __future__ import annotations

import argparse
import ast
import enum
import subprocess
import sys
from pathlib import Path
from typing import Final, NamedTuple

################################################################################
# Module Constants
################################################################################
PACKAGE: Final[str] = "datainfra"

# 层与允许的依赖目标：只写「可以直接 import」的层，同层引用默认合法。
# 与 docs/notes/design-v1.md 第 3 节的调用矩阵一一对应，改这里必须同步改文档。
ALLOWED_TARGETS: Final[dict[str, frozenset[str]]] = {
    "contract": frozenset(),
    "kernel": frozenset({"contract"}),
    "transport": frozenset({"contract"}),
    "reader": frozenset({"contract"}),
    "encoder": frozenset({"contract"}),
    "policy": frozenset({"contract"}),
    "sources": frozenset(
        {"contract", "encoder", "kernel", "policy", "reader", "transport"}
    ),
    "catalogs": frozenset(
        {"contract", "encoder", "kernel", "policy", "reader", "sources", "transport"}
    ),
    # export 是终端出口：可以读取契约类型、门面的目录与已注册的源，但没人反向依赖它
    "export": frozenset({"catalogs", "contract", "kernel", "sources"}),
}

# contract 与 kernel 是纯内核：一行第三方 import 都不许有
STDLIB_ONLY_LAYERS: Final[frozenset[str]] = frozenset({"contract", "kernel"})

# 这三层允许用驱动库，但必须延迟导入，否则 import 本库即触发依赖
LAZY_THIRD_PARTY_LAYERS: Final[frozenset[str]] = frozenset(
    {"encoder", "transport", "reader", "policy"}
)

# ADR-0009 的插槽上限：超过任一条即按加轴处理，需要 ADR
SLOT_MAX_LINES: Final[int] = 50
SLOT_MAX_FILES: Final[int] = 1

# 退出码与 CI 约定绑定，改动需同步 .github/workflows/ci.yaml
EXIT_OK: Final[int] = 0
EXIT_VIOLATIONS: Final[int] = 1
EXIT_AXIS_WITHOUT_ADR: Final[int] = 3

KERNEL_PREFIX: Final[str] = f"src/{PACKAGE}/kernel/"
EXECUTE_MARKER: Final[str] = "_execute"


################################################################################
# Module Functions
################################################################################
def collect_imports(node: ast.AST, *, in_function: bool = False) -> list[ImportRef]:
    """
    Collect absolute imports of a module together with their nesting context.

    Relative imports are skipped: they cannot leave the package, and the layer
    direction check only cares about absolute ``datainfra.<layer>`` targets.

    :param node: AST node to walk, usually the module body.
    :param in_function: Whether ``node`` already sits inside a function body.
    :return: Imported modules in source order.
    """
    # 函数体内的导入视为延迟导入，是 transport / reader / policy 的合法形态
    found: list[ImportRef] = []
    for child in ast.iter_child_nodes(node):
        nested = in_function or isinstance(
            child, (ast.FunctionDef, ast.AsyncFunctionDef)
        )
        if isinstance(child, ast.Import):
            for alias in child.names:
                found.append(ImportRef(alias.name, child.lineno, nested))
            continue
        if isinstance(child, ast.ImportFrom):
            if child.level == 0 and child.module is not None:
                found.append(ImportRef(child.module, child.lineno, nested))
            continue
        found.extend(collect_imports(child, in_function=nested))
    return found


def layer_of(path: Path, source_root: Path) -> str | None:
    """
    Derive the layer name from a file path inside the package.

    :param path: Absolute path of a Python file under ``source_root``.
    :param source_root: Directory of the package, ``src/datainfra``.
    :return: Layer directory name, or ``None`` for the package root.
    """
    # 包根 __init__.py 是唯一出口，可以聚合所有层，不参与方向校验
    parts = path.relative_to(source_root).parts
    if len(parts) == 1:
        return None
    return parts[0]


def iter_python_files(source_root: Path) -> list[Path]:
    """
    List every Python file of the package in a stable order.

    :param source_root: Directory of the package, ``src/datainfra``.
    :return: Sorted absolute paths.
    """
    # 排序保证同一份代码在任何平台上输出同样的违规顺序
    return sorted(source_root.rglob("*.py"))


def check_layers(source_root: Path) -> list[Violation]:
    """
    Check import direction and third-party policy for every module.

    :param source_root: Directory of the package, ``src/datainfra``.
    :return: Violations found, empty when the tree is compliant.
    """
    # 解析失败也要转成违规而不是抛出，门禁必须总能给出结论
    violations: list[Violation] = []
    for path in iter_python_files(source_root):
        layer = layer_of(path, source_root)
        if layer is None:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError as error:
            violations.append(
                Violation(str(path), error.lineno or 0, "SYNTAX", str(error))
            )
            continue
        violations.extend(_check_file(path, layer, tree))
    return violations


def format_violation(violation: Violation) -> str:
    """
    Render a violation the way CI logs expect it.

    :param violation: Violation to render.
    :return: One-line message.
    """
    # 统一格式便于 grep 与编辑器跳转
    line = f"ERROR {violation.path}:{violation.line} "
    return f"{line}{violation.code} {violation.message}"


def run_git(root: Path, args: list[str]) -> str | None:
    """
    Run a read-only git command and return its standard output.

    :param root: Repository root.
    :param args: Arguments passed to ``git``.
    :return: Standard output, or ``None`` when the command fails.
    """
    # 只用只读子命令；参数来自脚本常量与 CLI，不接受外部拼接的字符串
    try:
        completed = subprocess.run(  # noqa: S603
            ["git", *args],  # noqa: S607
            cwd=root,
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError:
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout


def classify_change(root: Path, base: str) -> Classification | None:
    """
    Classify a diff as mechanism, slot or axis per ADR-0009.

    :param root: Repository root.
    :param base: Git revision to diff against.
    :return: Classification, or ``None`` when the diff cannot be read.
    """
    # 拿不到 diff（新仓库无提交、base 不存在）时返回 None，由调用方提示后跳过
    numstat = run_git(root, ["diff", "--numstat", base, "--", "src"])
    if numstat is None:
        return None

    changed = _parse_numstat(numstat)
    kernel = [item for item in changed if item[0].startswith(KERNEL_PREFIX)]
    names = tuple(name for name, _ in changed)
    if not kernel:
        return Classification(ChangeTier.MECHANISM, ("no kernel file touched",), names)

    added = run_git(root, ["diff", "--name-only", "--diff-filter=A", base, "--", "src"])
    added_kernel = [
        name for name in (added or "").splitlines() if name.startswith(KERNEL_PREFIX)
    ]

    reasons = _axis_reasons(kernel, added_kernel)
    if reasons:
        return Classification(ChangeTier.AXIS, tuple(reasons), names)
    return Classification(ChangeTier.SLOT, ("within slot limits",), names)


def build_parser() -> argparse.ArgumentParser:
    """
    Build the command line parser.

    :return: Configured parser.
    """
    # 参数刻意保持少：门禁脚本越简单越不容易被绕过
    parser = argparse.ArgumentParser(
        description="Check import policy and classify a diff for datainfra."
    )
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument(
        "--diff-base",
        default=None,
        help="classify the diff against this git revision",
    )
    parser.add_argument(
        "--allow-axis",
        action="store_true",
        help="accept an axis-level change (an ADR must be referenced in review)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """
    Run both checks and return the process exit code.

    :param argv: Arguments to parse, defaults to ``sys.argv[1:]``.
    :return: ``0`` clean, ``1`` violations, ``3`` axis change without approval.
    """
    # 先做静态检查：不需要 git，任何环境下都能给出结论
    args = build_parser().parse_args(argv)
    source_root = args.root / "src" / PACKAGE
    if not source_root.is_dir():
        print(f"ERROR package not found: {source_root}")
        return EXIT_VIOLATIONS

    files = iter_python_files(source_root)
    violations = check_layers(source_root)
    for violation in violations:
        print(format_violation(violation))
    print(f"checked {len(files)} modules, {len(violations)} violations")

    # 再做变更归类：拿不到 diff 时只告警，不阻断（新仓库首次提交前必然如此）
    if args.diff_base:
        classification = classify_change(args.root, args.diff_base)
        if classification is None:
            print("WARN diff unavailable, change classification skipped")
        else:
            joined = "; ".join(classification.reasons)
            print(f"change tier: {classification.tier.value} ({joined})")
            if classification.tier is ChangeTier.AXIS and not args.allow_axis:
                print("ERROR axis-level change requires an ADR and --allow-axis")
                return EXIT_AXIS_WITHOUT_ADR

    if violations:
        return EXIT_VIOLATIONS
    return EXIT_OK


def _parse_numstat(numstat: str) -> list[tuple[str, int]]:
    """
    Parse ``git diff --numstat`` output into file and line counts.

    :param numstat: Raw numstat output.
    :return: Pairs of repository-relative path and changed line count.
    """
    # 二进制文件的 numstat 是 "-"，按 0 行处理，避免 int() 抛错
    changed: list[tuple[str, int]] = []
    for line in numstat.splitlines():
        fields = line.split("\t")
        if len(fields) != 3:
            continue
        added, removed, name = fields
        if not name.endswith(".py"):
            continue
        total = (int(added) if added.isdigit() else 0) + (
            int(removed) if removed.isdigit() else 0
        )
        changed.append((name, total))
    return changed


def _axis_reasons(kernel: list[tuple[str, int]], added_kernel: list[str]) -> list[str]:
    """
    Decide whether a kernel change crosses the slot limits of ADR-0009.

    :param kernel: Modified kernel files with their changed line counts.
    :param added_kernel: Newly added files under the kernel directory.
    :return: Reasons for an axis-level verdict, empty when it stays a slot.
    """
    # 任一条件命中即视为结构变化，需要 ADR 而不是悄悄改
    reasons: list[str] = []
    if added_kernel:
        reasons.append(f"new kernel file: {added_kernel[0]}")
    if len(kernel) > SLOT_MAX_FILES:
        reasons.append(f"{len(kernel)} kernel files touched (limit {SLOT_MAX_FILES})")
    total = sum(lines for _, lines in kernel)
    if total > SLOT_MAX_LINES:
        reasons.append(f"{total} kernel lines changed (limit {SLOT_MAX_LINES})")
    return reasons


def _check_file(path: Path, layer: str, tree: ast.Module) -> list[Violation]:
    """
    Check a single parsed module against the layer policy.

    :param path: Absolute path of the module.
    :param layer: Layer the module belongs to.
    :param tree: Parsed module AST.
    :return: Violations found in this module.
    """
    # 先判依赖来源，再判包内方向，两类问题分别报码
    violations: list[Violation] = []
    for item in collect_imports(tree):
        if item.root == PACKAGE:
            violations.extend(_check_direction(path, layer, item))
            continue
        if item.root in sys.stdlib_module_names:
            continue
        violations.extend(_check_third_party(path, layer, item))
    return violations


def _check_third_party(path: Path, layer: str, item: ImportRef) -> list[Violation]:
    """
    Check one third-party import against the layer dependency policy.

    :param path: Absolute path of the importing module.
    :param layer: Layer the importing module belongs to.
    :param item: The third-party import to check.
    :return: A single-element list when the policy is violated.
    """
    # 纯内核层零容忍；驱动层允许但必须延迟，保证 extras 真的是可选的
    if layer in STDLIB_ONLY_LAYERS:
        return [
            Violation(
                str(path),
                item.line,
                "THIRD_PARTY_IN_CORE",
                f"layer '{layer}' may only use the standard library, "
                f"found '{item.root}'",
            )
        ]
    if layer in LAZY_THIRD_PARTY_LAYERS and not item.in_function:
        return [
            Violation(
                str(path),
                item.line,
                "THIRD_PARTY_NOT_LAZY",
                f"layer '{layer}' must import '{item.root}' inside a function",
            )
        ]
    return []


def _check_direction(path: Path, layer: str, item: ImportRef) -> list[Violation]:
    """
    Check one intra-package import against the allowed layer matrix.

    :param path: Absolute path of the importing module.
    :param layer: Layer the importing module belongs to.
    :param item: The intra-package import to check.
    :return: A single-element list when the direction is illegal.
    """
    # 只处理 datainfra.<layer>.<module>；import datainfra 本身是合法的
    parts = item.module.split(".")
    if len(parts) < 2:
        return []
    target = parts[1]
    allowed = ALLOWED_TARGETS.get(layer, frozenset())
    if target not in ALLOWED_TARGETS or target == layer or target in allowed:
        return []
    return [
        Violation(
            str(path),
            item.line,
            "LAYER_DIRECTION",
            f"layer '{layer}' must not import '{target}'; "
            f"allowed: {sorted(allowed) or 'nothing'}",
        )
    ]


################################################################################
# Module Classes
################################################################################
class ImportRef(NamedTuple):
    """
    One absolute import with the context needed by the layer policy.

    :param module: Dotted module name, e.g. ``datainfra.kernel.plan``.
    :param line: Line number of the import statement.
    :param in_function: Whether the import sits inside a function body.
    """

    module: str
    line: int
    in_function: bool

    @property
    def root(self) -> str:
        """
        Return the top-level module name.

        :return: First dotted segment, e.g. ``json`` or ``datainfra``.
        """
        # 顶层名用于区分标准库、第三方与本包
        return self.module.split(".")[0]


class Violation(NamedTuple):
    """
    One rule violation.

    :param path: File path as reported to the user.
    :param line: 1-based line number, ``0`` when unknown.
    :param code: Stable machine-readable code, e.g. ``LAYER_DIRECTION``.
    :param message: Human readable explanation.
    """

    path: str
    line: int
    code: str
    message: str


class ChangeTier(enum.StrEnum):
    """
    Tier of a change per ADR-0009.

    :cvar MECHANISM: New implementation of an existing axis, no ADR needed.
    :cvar SLOT: Fills a declared slot within limits, no ADR needed.
    :cvar AXIS: Adds a variation axis, requires an ADR.
    """

    MECHANISM = "mechanism"
    SLOT = "slot"
    AXIS = "axis"


class Classification(NamedTuple):
    """
    Result of classifying a diff.

    :param tier: Judged tier.
    :param reasons: Human readable triggers, empty for a clean mechanism.
    :param files: Changed Python files under ``src``.
    """

    tier: ChangeTier
    reasons: tuple[str, ...]
    files: tuple[str, ...]


################################################################################
# Script Entry Point
################################################################################
if __name__ == "__main__":
    # 退出码供 CI 判定，禁止在此处吞掉结果
    sys.exit(main())
