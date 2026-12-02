################################################################################
# @Project: datainfra
# @File Path: examples/07_vendor_source/acme/__init__.py
# @Description: Public surface of the Acme vendor package: exports only, so the
#               caller never reaches into the internals.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

"""Acme 行情源：一个包，三个文件，全部对外只暴露这三个名字。"""

################################################################################
# Import Libraries
################################################################################
# Local Modules
from acme.datasets import BARS, BARS_SCHEMA, BASE_URL
from acme.source import build_acme
from acme.transport import AcmeTransport

################################################################################
# Module Constants
################################################################################
# 出口只放调用方真正会用的名字：内部实现细节不进入 __all__
__all__ = ["BARS", "BARS_SCHEMA", "BASE_URL", "AcmeTransport", "build_acme"]
