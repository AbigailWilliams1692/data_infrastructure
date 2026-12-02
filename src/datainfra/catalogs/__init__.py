################################################################################
# @Project: datainfra
# @File Path: src/datainfra/catalogs/__init__.py
# @Description: Layer 4: domain level aggregation. Holds the name to factory
#               registry that a deployment, a CLI or an agent starts from.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Local Modules
from datainfra.catalogs.registry import SourceRegistry

################################################################################
# Module Constants
################################################################################
__all__ = ["SourceRegistry"]
