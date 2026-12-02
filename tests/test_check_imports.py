################################################################################
# @Project: datainfra
# @File Path: tests/test_check_imports.py
# @Description: Negative tests for the import gate: each rule must
#               fail on a deliberately broken fixture tree.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-01
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from pathlib import Path

# Local Modules
import check_imports


################################################################################
# Module Functions
################################################################################
def test_clean_tree_has_no_violations(tmp_path: Path) -> None:
    """
    Verify a compliant tree passes both rules.

    :param tmp_path: Pytest temporary directory.
    """
    # 干净树只含标准库与合法的包内依赖
    package = _write_package(
        tmp_path,
        {
            "contract/model.py": "import json\n",
            "kernel/plan.py": "from datainfra.contract.model import json\n",
        },
    )

    assert check_imports.check_layers(package) == []


def test_third_party_in_core_is_rejected(tmp_path: Path) -> None:
    """
    Verify the core layers may not import third-party packages.

    :param tmp_path: Pytest temporary directory.
    """
    # contract 必须能在零依赖环境里 import，任何第三方库都应被拦下
    package = _write_package(tmp_path, {"contract/bad.py": "import requests\n"})

    violations = check_imports.check_layers(package)

    assert [violation.code for violation in violations] == ["THIRD_PARTY_IN_CORE"]


def test_third_party_from_kernel_is_rejected(tmp_path: Path) -> None:
    """
    Verify the kernel is covered by the same zero-dependency rule.

    :param tmp_path: Pytest temporary directory.
    """
    # kernel 与 contract 同属纯内核，规则不能只在 contract 生效
    package = _write_package(tmp_path, {"kernel/bad.py": "import orjson\n"})

    violations = check_imports.check_layers(package)

    assert [violation.code for violation in violations] == ["THIRD_PARTY_IN_CORE"]


def test_third_party_must_be_lazy_in_driver_layers(tmp_path: Path) -> None:
    """
    Verify driver layers may import third-party only inside functions.

    :param tmp_path: Pytest temporary directory.
    """
    # 模块级导入会让 import datainfra 就拉起驱动，extras 失去意义
    package = _write_package(
        tmp_path,
        {
            "transport/eager.py": "import psycopg\n",
            "transport/lazy_ok.py": (
                "def connect() -> object:\n    import psycopg\n    return psycopg\n"
            ),
        },
    )

    violations = check_imports.check_layers(package)

    # 只有模块级那一处违规，函数内导入必须放行
    assert [violation.code for violation in violations] == ["THIRD_PARTY_NOT_LAZY"]
    assert "eager.py" in violations[0].path


def test_reverse_layer_dependency_is_rejected(tmp_path: Path) -> None:
    """
    Verify a lower layer may not import a higher one.

    :param tmp_path: Pytest temporary directory.
    """
    # contract 认识 kernel 就等于把依赖方向倒置，整个分层失效
    package = _write_package(
        tmp_path,
        {"contract/up.py": "from datainfra.kernel.plan import build\n"},
    )

    violations = check_imports.check_layers(package)

    assert [violation.code for violation in violations] == ["LAYER_DIRECTION"]


def test_sources_may_import_kernel(tmp_path: Path) -> None:
    """
    Verify the legal direction from sources to kernel is not flagged.

    :param tmp_path: Pytest temporary directory.
    """
    # 正向依赖必须放行，否则门禁会把正常代码挡住
    package = _write_package(
        tmp_path,
        {"sources/vendor.py": "from datainfra.kernel.plan import build\n"},
    )

    assert check_imports.check_layers(package) == []


def test_main_returns_violation_exit_code(tmp_path: Path) -> None:
    """
    Verify the CLI reports violations through the documented exit code.

    :param tmp_path: Pytest temporary directory.
    """
    # 退出码是与 CI 的接口，改动必须被测试锁住
    _write_package(tmp_path, {"contract/bad.py": "import requests\n"})

    assert check_imports.main(["--root", str(tmp_path)]) == 1


def test_main_returns_zero_for_clean_tree(tmp_path: Path) -> None:
    """
    Verify the CLI exits zero on a compliant tree.

    :param tmp_path: Pytest temporary directory.
    """
    # 干净树必须 0，否则门禁永远红
    _write_package(tmp_path, {"contract/model.py": "import json\n"})

    assert check_imports.main(["--root", str(tmp_path)]) == 0


def test_missing_package_is_a_violation(tmp_path: Path) -> None:
    """
    Verify a missing package fails instead of silently passing.

    :param tmp_path: Pytest temporary directory.
    """
    # 路径写错时假绿最危险：门禁必须把「找不到」当作失败
    assert check_imports.main(["--root", str(tmp_path)]) == 1


def test_diff_without_kernel_change_is_mechanism(tmp_path: Path) -> None:
    """
    Verify a diff that only touches sources is classified as a mechanism.

    :param tmp_path: Pytest temporary directory.
    """
    # 只改 sources 属于加机制，不需要 ADR
    _write_package(tmp_path, {"sources/vendor.py": "VALUE = 1\n"})
    _init_git_repo(tmp_path)

    classification = check_imports.classify_change(tmp_path, "HEAD")

    assert classification is not None
    assert classification.tier is check_imports.ChangeTier.MECHANISM


def test_large_kernel_change_is_axis(tmp_path: Path) -> None:
    """
    Verify a kernel change beyond the slot limits is classified as an axis.

    :param tmp_path: Pytest temporary directory.
    """
    # 超过 50 行的内核改动按加轴处理，必须要求 ADR
    _write_package(tmp_path, {"kernel/plan.py": "VALUE = 0\n"})
    _init_git_repo(tmp_path)
    body = "".join(f"VALUE_{index} = {index}\n" for index in range(60))
    (tmp_path / "src" / "datainfra" / "kernel" / "plan.py").write_text(
        body, encoding="utf-8"
    )

    classification = check_imports.classify_change(tmp_path, "HEAD")

    assert classification is not None
    assert classification.tier is check_imports.ChangeTier.AXIS


def test_small_kernel_change_is_slot(tmp_path: Path) -> None:
    """
    Verify a kernel change inside the limits is classified as a slot.

    :param tmp_path: Pytest temporary directory.
    """
    # 插槽档是常态改动，必须放行且不要求 ADR
    _write_package(tmp_path, {"kernel/plan.py": "VALUE = 0\n"})
    _init_git_repo(tmp_path)
    (tmp_path / "src" / "datainfra" / "kernel" / "plan.py").write_text(
        "VALUE = 0\nEXTRA = 1\n", encoding="utf-8"
    )

    classification = check_imports.classify_change(tmp_path, "HEAD")

    assert classification is not None
    assert classification.tier is check_imports.ChangeTier.SLOT


def _write_package(root: Path, files: dict[str, str]) -> Path:
    """
    Create a minimal package tree for a fixture.

    :param root: Temporary repository root.
    :param files: Relative path under the package mapped to file content.
    :return: Path of ``src/datainfra``.
    """
    # 先建包根再写各个模块，保证 relative_to 与 layer_of 能正常工作
    package = root / "src" / "datainfra"
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    for relative, content in files.items():
        target = package / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return package


def _init_git_repo(root: Path) -> None:
    """
    Initialize a git repository with one commit for diff-based tests.

    :param root: Temporary repository root.
    """
    # 变更归类依赖 git diff，测试里必须真的建一个仓库而不是打桩
    check_imports.run_git(root, ["init"])
    check_imports.run_git(root, ["config", "user.email", "test@example.com"])
    check_imports.run_git(root, ["config", "user.name", "test"])
    check_imports.run_git(root, ["add", "."])
    check_imports.run_git(root, ["commit", "-m", "baseline"])
