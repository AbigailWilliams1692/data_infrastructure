################################################################################
# @Project: datainfra
# @File Path: tests/unit/test_version.py
# @Description: Public-surface smoke tests: version format and exports.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-01
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import re
from typing import Final

# Local Modules
import datainfra

################################################################################
# Module Constants
################################################################################
# 版本必须是三段式：构建与发布流程都按这个形状做判断
SEMVER_PATTERN: Final[re.Pattern[str]] = re.compile(r"^\d+\.\d+\.\d+$")


################################################################################
# Module Functions
################################################################################
def test_version_is_semver() -> None:
    """
    Verify the package exposes a three-part version string.
    """
    # 版本单一真源在 _version.py，公开面只暴露结果
    assert SEMVER_PATTERN.match(datainfra.__version__) is not None


def test_all_is_sorted_and_unique() -> None:
    """
    Verify ``__all__`` is sorted without duplicates.
    """
    # 排序去重让 diff 干净，也避免同名导出出现两次
    names = list(datainfra.__all__)
    assert names == sorted(names)
    assert len(names) == len(set(names))


def test_every_exported_name_exists() -> None:
    """
    Verify every name in ``__all__`` is actually importable.
    """
    # 导出面即契约，列了却拿不到等同于发布了一个坏包
    for name in datainfra.__all__:
        assert hasattr(datainfra, name), name
