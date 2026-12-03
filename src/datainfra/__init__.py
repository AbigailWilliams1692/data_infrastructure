################################################################################
# @Project: datainfra
# @File Path: src/datainfra/__init__.py
# @Description: Public surface of the library. Anything absent from
#               __all__ is an implementation detail and may change
#               without a major release.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-01
################################################################################

################################################################################
# Import Libraries
################################################################################
# Local Modules
from datainfra._version import __version__
from datainfra.contract import (
    AttemptStats,
    AuthError,
    CapabilityError,
    Cursor,
    DataInfraError,
    DatasetNotFoundError,
    DatasetSpec,
    DecodedPage,
    DecodeError,
    Encoder,
    ErrorStage,
    ExportError,
    Field,
    FieldType,
    Kind,
    MissingCredentialError,
    PageLimitError,
    ParamError,
    ParamSpec,
    PartialWriteError,
    Policies,
    Provenance,
    Query,
    RateLimitError,
    Reader,
    Record,
    RecordBatch,
    RequestView,
    Schema,
    SchemaMismatchError,
    Secret,
    SourceSpec,
    SpecError,
    Transport,
    TransportCapabilities,
    TransportError,
    TransportRequest,
    TransportResponse,
    WriteError,
    WriteMode,
    WriteReceipt,
    WriteSpec,
)
from datainfra.kernel import Catalog, Plan, Source, Step

# 导入出口层只是为了登记 RecordBatch 的转换方法（to_records / to_dataframe /
# to_jsonl / to_json）。契约层不能反向依赖它，所以由门面来做这件事：
# 少了这一行，用户拿到 batch 后调 .to_dataframe() 会得到「没有登记转换器」。
import datainfra.export  # noqa: F401  # isort: skip

################################################################################
# Module Constants
################################################################################
# 导出面即契约：不在此列的名字随时可能改名，下游不应直接 import
__all__ = [
    "AttemptStats",
    "AuthError",
    "CapabilityError",
    "Catalog",
    "Cursor",
    "DataInfraError",
    "DatasetNotFoundError",
    "DatasetSpec",
    "DecodeError",
    "DecodedPage",
    "Encoder",
    "ErrorStage",
    "ExportError",
    "Field",
    "FieldType",
    "Kind",
    "MissingCredentialError",
    "PageLimitError",
    "ParamError",
    "ParamSpec",
    "PartialWriteError",
    "Plan",
    "Policies",
    "Provenance",
    "Query",
    "RateLimitError",
    "Reader",
    "Record",
    "RecordBatch",
    "RequestView",
    "Schema",
    "SchemaMismatchError",
    "Secret",
    "Source",
    "SourceSpec",
    "SpecError",
    "Step",
    "Transport",
    "TransportCapabilities",
    "TransportError",
    "TransportRequest",
    "TransportResponse",
    "WriteError",
    "WriteMode",
    "WriteReceipt",
    "WriteSpec",
    "__version__",
]
