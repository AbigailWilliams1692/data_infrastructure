################################################################################
# @Project: datainfra
# @File Path: src/datainfra/encoder/__init__.py
# @Description: Encoding implementations: records to payload. The mirror of
#               reader/, kept separate because reading and writing fail
#               differently and a source may support one direction only.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Local Modules
from datainfra.encoder.json_rows import JsonRows
from datainfra.encoder.table_rows import TableRows

################################################################################
# Module Constants
################################################################################
__all__ = ["JsonRows", "TableRows"]
