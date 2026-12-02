################################################################################
# @Project: datainfra
# @File Path: src/datainfra/sources/__init__.py
# @Description: Layer 3: concrete sources wiring transports, readers
#               and dataset declarations.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Local Modules
from datainfra.sources.csv_file import BARS, CsvFileSource
from datainfra.sources.rest_json import GITHUB_ISSUES, RestJsonSource
from datainfra.sources.rss import RssSource
from datainfra.sources.sqlite import SqliteSource

################################################################################
# Module Constants
################################################################################
# 四个样本源对应四种接入形态：本地文件、本地库、带分页的 REST、单请求的 XML 流
__all__ = [
    "BARS",
    "GITHUB_ISSUES",
    "CsvFileSource",
    "RestJsonSource",
    "RssSource",
    "SqliteSource",
]
