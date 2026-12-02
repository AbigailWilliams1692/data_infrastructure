################################################################################
# @Project: datainfra
# @File Path: src/datainfra/sources/csv_file.py
# @Description: Local CSV source: the smallest complete example of a source,
#               and the one used by the quickstart, since it needs no network
#               and no credentials.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from collections.abc import Sequence
from pathlib import Path
from typing import Final

# Local Modules
from datainfra.contract.dataset import DatasetSpec, Kind, ParamSpec, SourceSpec
from datainfra.contract.ports import Policies, Transport
from datainfra.contract.records import Field, FieldType, Schema
from datainfra.contract.write import WriteMode, WriteSpec
from datainfra.encoder.table_rows import TableRows
from datainfra.kernel.source import Source
from datainfra.reader.csv import CsvReader
from datainfra.transport.csv import CsvTransport

################################################################################
# Module Constants
################################################################################
# 一分钟 OHLCV：金融数据里最常见的一行，字段名与业界习惯一致
BARS_SCHEMA: Final[Schema] = Schema(
    fields=(
        Field(name="symbol", type=FieldType.STRING, nullable=False),
        Field(name="ts", type=FieldType.DATETIME, nullable=False),
        Field(name="open", type=FieldType.FLOAT),
        Field(name="high", type=FieldType.FLOAT),
        Field(name="low", type=FieldType.FLOAT),
        Field(name="close", type=FieldType.FLOAT),
        Field(name="volume", type=FieldType.INTEGER),
    )
)

BARS: Final[DatasetSpec] = DatasetSpec(
    name="file.bars",
    kind=Kind.SERIES,
    output=BARS_SCHEMA,
    params=(ParamSpec(name="symbol", type=FieldType.STRING, description="Ticker."),),
    locator="bars.csv",
    description="Minute bars stored as a CSV file.",
    # 行数据落文件只有追加与整体替换两种含义，按 500 行一批交出去
    write=WriteSpec(mode=WriteMode.APPEND, max_batch_rows=500),
)


################################################################################
# Module Classes
################################################################################
class CsvFileSource(Source):
    """
    Read and append to one CSV file as a dataset.

    Both directions share the same transport, so the write side inherits the
    path confinement, the quoting rules and the header handling that the read
    side already relies on. ``file.bars`` is declared ``APPEND``: a retry after
    a lost response would duplicate rows, which is why the kernel will not
    retry it unless the caller supplies an idempotency key.

    :param root: Directory containing the CSV file.
    :param datasets: Declarations to serve, defaults to the bars sample.
    :param policies: Retry, quota and credential ports.
    :param transport: Transport to inject instead of reading from ``root``.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    spec = SourceSpec(id="csv_file", description="Local CSV file.")
    datasets = (BARS,)

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self,
        root: str | Path = ".",
        *,
        datasets: Sequence[DatasetSpec] | None = None,
        policies: Policies | None = None,
        transport: Transport | None = None,
    ) -> None:
        """
        Wire the CSV transport, the CSV reader and the row encoder.

        :param root: Directory containing the CSV file.
        :param datasets: Declarations to serve, defaults to the bars sample.
        :param policies: Retry, quota and credential ports.
        :param transport: Transport to inject instead of reading from ``root``.
        """
        # 注入传输时不拥所有权；否则 CsvTransport 归本源持有
        injected = transport is not None
        super().__init__(
            transport=(transport if transport is not None else CsvTransport(root)),
            reader=CsvReader(),
            encoder=TableRows(),
            owns_transport=not injected,
            datasets=datasets,
            policies=policies,
        )
