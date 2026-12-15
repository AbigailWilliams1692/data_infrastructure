################################################################################
# @Project: datainfra
# @File Path: src/datainfra/transport/__init__.py
# @Description: Layer 2: transport implementations of the contract port.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-16
################################################################################

################################################################################
# Import Libraries
################################################################################
# Local Modules
from datainfra.transport.callable import CallableTransport
from datainfra.transport.csv import CsvTransport
from datainfra.transport.file import FileTransport
from datainfra.transport.http import (
    HttpPaging,
    HttpTransport,
    OffsetPaging,
    TokenPaging,
)
from datainfra.transport.memory import MemoryTransport
from datainfra.transport.sdk import SdkTransport
from datainfra.transport.sql import SqlTransport

################################################################################
# Module Constants
################################################################################
# 全部基于标准库：HTTP 用 urllib，SQL 用 DB-API，文件直接读盘；
# SDK 适配器不 import 任何厂商库，客户端由调用方注入
__all__ = [
    "CallableTransport",
    "CsvTransport",
    "FileTransport",
    "HttpPaging",
    "HttpTransport",
    "MemoryTransport",
    "OffsetPaging",
    "SdkTransport",
    "SqlTransport",
    "TokenPaging",
]
