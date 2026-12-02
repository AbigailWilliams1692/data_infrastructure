################################################################################
# @Project: datainfra
# @File Path: src/datainfra/sources/sqlite.py
# @Description: SQLite source over the Chinook sample: one table
#               dataset, offset paging, no network.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from typing import Any, Final

# Local Modules
from datainfra.contract.dataset import DatasetSpec, Kind, SourceSpec
from datainfra.contract.ports import Policies
from datainfra.contract.query import Query
from datainfra.contract.records import Field, FieldType, Schema
from datainfra.contract.write import WriteMode, WriteSpec
from datainfra.encoder.table_rows import TableRows
from datainfra.kernel.plan import Plan
from datainfra.kernel.source import Source
from datainfra.reader.records import RecordsReader
from datainfra.transport.sql import DEFAULT_PAGE_SIZE, SqlTransport

################################################################################
# Module Constants
################################################################################
# Chinook 的 Track 表：列名是 CamelCase，输出统一成 snake_case
TRACK_SCHEMA: Final[Schema] = Schema(
    fields=(
        Field(name="track_id", type=FieldType.INTEGER, nullable=False),
        Field(name="name", type=FieldType.STRING),
        Field(name="album_id", type=FieldType.INTEGER),
        Field(name="unit_price", type=FieldType.FLOAT),
    )
)

# 列名映射放在源里，内核与解码器都不认识数据库的命名习惯
TRACK_FIELD_MAP: Final[dict[str, str]] = {
    "track_id": "TrackId",
    "name": "Name",
    "album_id": "AlbumId",
    "unit_price": "UnitPrice",
}

TRACKS: Final[DatasetSpec] = DatasetSpec(
    name="chinook.tracks",
    kind=Kind.TABLE,
    output=TRACK_SCHEMA,
    locator="Track",
    description="One row per track of the Chinook sample database.",
    write=WriteSpec(mode=WriteMode.APPEND, max_batch_rows=100),
)


################################################################################
# Module Classes
################################################################################
class SqliteSource(Source):
    """
    Read tables through a caller supplied SQLite connection.

    The connection is injected, so building this source performs no I/O and
    the caller keeps ownership of it. Paging is offset based and driven by the
    transport, which is why this source declares no ``plan`` at all.

    The ``chinook.tracks`` dataset also accepts appends, so this is the
    reference example for the write pipeline.

    :param connection: Open DB-API 2.0 connection.
    :param page_size: Rows requested per page.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    spec = SourceSpec(id="sqlite", description="SQLite through DB-API 2.0.")
    datasets = (TRACKS,)

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self,
        connection: Any,
        *,
        page_size: int = DEFAULT_PAGE_SIZE,
        policies: Policies | None = None,
    ) -> None:
        """
        Wire the SQL transport and the row reader.

        :param connection: Open DB-API 2.0 connection.
        :param page_size: Rows requested per page.
        :param policies: Retry and quota ports; authentication is unused here.
        """
        # 解码器不绑定 schema：同一源可以声明多张表，各自形状不同
        super().__init__(
            transport=SqlTransport(connection, page_size=page_size),
            reader=RecordsReader(field_map=TRACK_FIELD_MAP),
            encoder=TableRows(field_map=TRACK_FIELD_MAP),
            owns_transport=True,
            policies=policies,
        )

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def plan(self, query: Query, spec: DatasetSpec) -> Plan:
        """
        Keep asking for pages while the transport keeps returning full ones.

        :param query: Validated query.
        :param spec: Declaration of the target dataset.
        :return: Single-step plan that follows the offset cursor.
        """
        # offset 分页能取多少页事先不知道，只能按响应游标继续（ADR-0013）
        return Plan.single(follow_cursor=True)
