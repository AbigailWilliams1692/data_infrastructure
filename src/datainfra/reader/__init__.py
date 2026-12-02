################################################################################
# @Project: datainfra
# @File Path: src/datainfra/reader/__init__.py
# @Description: Layer 2: reader implementations of the contract port.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Local Modules
from datainfra.reader.columns import ColumnsReader
from datainfra.reader.csv import CsvReader
from datainfra.reader.json import JsonReader
from datainfra.reader.records import RecordsReader
from datainfra.reader.xml import XmlReader

################################################################################
# Module Constants
################################################################################
# 列式文件（Parquet / Avro）等解码器按需增加，驱动依赖走 extras
__all__ = [
    "ColumnsReader",
    "CsvReader",
    "JsonReader",
    "RecordsReader",
    "XmlReader",
]
