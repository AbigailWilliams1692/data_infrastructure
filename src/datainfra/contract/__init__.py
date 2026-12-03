################################################################################
# @Project: datainfra
# @File Path: src/datainfra/contract/__init__.py
# @Description: Layer 0 contract: pure data types, ports and the error tree.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Local Modules
from datainfra.contract.dataset import DatasetSpec, Kind, ParamSpec, SourceSpec
from datainfra.contract.errors import (
    AuthError,
    CapabilityError,
    DataInfraError,
    DatasetNotFoundError,
    DecodeError,
    ErrorStage,
    ExportError,
    MissingCredentialError,
    PageLimitError,
    ParamError,
    PartialWriteError,
    RateLimitError,
    SchemaMismatchError,
    SpecError,
    TransportError,
    WriteError,
)
from datainfra.contract.ports import (
    AttemptStats,
    Authenticator,
    Encoder,
    Policies,
    RateLimiter,
    Reader,
    RequestView,
    RetryStrategy,
    Transport,
    TransportCapabilities,
    TransportRequest,
    TransportResponse,
)
from datainfra.contract.provenance import Provenance
from datainfra.contract.query import Cursor, Query
from datainfra.contract.records import (
    DecodedPage,
    Field,
    FieldType,
    Record,
    RecordBatch,
    Schema,
    register_exporter,
)
from datainfra.contract.secret import Secret
from datainfra.contract.write import WriteMode, WriteReceipt, WriteSpec

################################################################################
# Module Constants
################################################################################
# contract 层的导出面；这是整个库的词汇表，增删都属公共 API 变更
__all__ = [
    "AttemptStats",
    "AuthError",
    "Authenticator",
    "CapabilityError",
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
    "Policies",
    "Provenance",
    "Query",
    "RateLimitError",
    "RateLimiter",
    "Reader",
    "Record",
    "RecordBatch",
    "RequestView",
    "RetryStrategy",
    "Schema",
    "SchemaMismatchError",
    "Secret",
    "SourceSpec",
    "SpecError",
    "Transport",
    "TransportCapabilities",
    "TransportError",
    "TransportRequest",
    "TransportResponse",
    "WriteError",
    "WriteMode",
    "WriteReceipt",
    "WriteSpec",
    "register_exporter",
]
