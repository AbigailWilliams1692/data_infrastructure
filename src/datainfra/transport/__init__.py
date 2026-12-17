################################################################################
# @Project: datainfra
# @File Path: src/datainfra/transport/__init__.py
# @Description: Layer 2: transport implementations of the contract port.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-17
################################################################################

################################################################################
# Import Libraries
################################################################################
# Local Modules
from datainfra.transport.callable import CallableTransport
from datainfra.transport.csv import CsvTransport
from datainfra.transport.file import FileTransport
from datainfra.transport.graphql import GraphqlTransport
from datainfra.transport.http import (
    HttpPaging,
    HttpTransport,
    OffsetPaging,
    TokenPaging,
)
from datainfra.transport.httpx import HttpxTransport
from datainfra.transport.memory import MemoryTransport
from datainfra.transport.sdk import SdkTransport
from datainfra.transport.sql import SqlTransport

################################################################################
# Module Constants
################################################################################
# 默认传输全部基于标准库（urllib HTTP、DB-API SQL、文件直读、GraphQL 装饰器）；
# HttpxTransport 延迟导入可选 extra datainfra[httpx]，SDK 适配器由调用方注入客户端
__all__ = [
    "CallableTransport",
    "CsvTransport",
    "FileTransport",
    "GraphqlTransport",
    "HttpPaging",
    "HttpTransport",
    "HttpxTransport",
    "MemoryTransport",
    "OffsetPaging",
    "SdkTransport",
    "SqlTransport",
    "TokenPaging",
]
