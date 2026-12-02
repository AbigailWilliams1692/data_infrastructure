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
