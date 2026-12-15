################################################################################
# @Project: datainfra
# @File Path: src/datainfra/export/__init__.py
# @Description: Terminal layer: render results as frames, JSON Lines or MCP
#               tool descriptions. Nothing depends on this package.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-16
################################################################################

################################################################################
# Import Libraries
################################################################################
# Local Modules
from datainfra.contract.records import register_exporter
from datainfra.export.frame import frames, to_frame, to_records
from datainfra.export.jsonl import to_json, to_jsonl, write_jsonl
from datainfra.export.mcp import (
    coerce_json_params,
    registry_tool_specs,
    tool_name,
    tool_spec,
    tool_specs,
)

################################################################################
# Module Constants
################################################################################
# 导入本层即把转换方法挂到 RecordBatch 上：契约层只留槽位，实现在这里。
# 副作用是刻意的——没有它，调用方就得牢记「先 import datainfra.export」。
register_exporter("records", to_records)
register_exporter("dataframe", to_frame)
register_exporter("jsonl", to_jsonl)
register_exporter("json", to_json)

__all__ = [
    "coerce_json_params",
    "frames",
    "registry_tool_specs",
    "to_frame",
    "to_json",
    "to_jsonl",
    "to_records",
    "tool_name",
    "tool_spec",
    "tool_specs",
    "write_jsonl",
]
