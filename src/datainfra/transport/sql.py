################################################################################
# @Project: datainfra
# @File Path: src/datainfra/transport/sql.py
# @Description: DB-API transport: parameterised selects, identifier
#               validation and offset pagination.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import re
from collections.abc import Mapping
from typing import Any, Final

# Local Modules
from datainfra.contract.errors import SpecError, TransportError
from datainfra.contract.ports import (
    TransportCapabilities,
    TransportRequest,
    TransportResponse,
)
from datainfra.contract.query import Cursor

################################################################################
# Module Constants
################################################################################
# 表名不能参数化，只能靠白名单形状校验；这是本层唯一的字符串拼 SQL 点
_IDENTIFIER_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?\Z"
)

# 默认每页行数：翻页由 offset 游标驱动，不给上限会一次性拉全表
DEFAULT_PAGE_SIZE: Final[int] = 500

# 本传输支持的写入模式：只有纯追加，其余模式的方言差异交给专用传输
_APPEND_MODES: Final[frozenset[str]] = frozenset({"append", "insert_only"})


################################################################################
# Module Classes
################################################################################
class SqlTransport:
    """
    Read rows through any DB-API 2.0 connection.

    The connection is supplied by the caller, so this module never imports a
    driver and never opens anything: a source built on it inherits the
    "construction performs no I/O" invariant for free.

    Not thread safe: DB-API connections are not, and pretending otherwise is how
    cursors get interleaved.

    :param connection: Open DB-API 2.0 connection owned by the caller.
    :param page_size: Rows requested per page.
    :raises SpecError: If ``page_size`` is not positive.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    capabilities = TransportCapabilities(thread_safe=False)

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(self, connection: Any, *, page_size: int = DEFAULT_PAGE_SIZE) -> None:
        """
        Store the connection and the page size.

        :param connection: Open DB-API 2.0 connection owned by the caller.
        :param page_size: Rows requested per page.
        :raises SpecError: If ``page_size`` is not positive.
        """
        # 页大小是翻页的粒度，0 或负数会让游标原地不动
        if page_size < 1:
            raise SpecError(f"page_size must be >= 1, got {page_size}")

        # 只持有引用，不在此处执行任何语句
        self._connection = connection
        self._page_size = page_size

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def send(self, request: TransportRequest) -> TransportResponse:
        """
        Run one parameterised select, or one insert when a body is present.

        :param request: Request to perform; ``locator`` is the table name.
        :return: Response whose payload is a list of column-keyed mappings, or
            an acknowledgement for a write.
        :raises SpecError: If the table name is not a safe identifier, or the
            write mode is not supported by this transport.
        :raises TransportError: If the driver rejects the statement.
        """
        # 表名先校验形状，再拼进语句：标识符无法用占位符绑定
        table = request.locator or request.dataset
        if _IDENTIFIER_PATTERN.match(table) is None:
            raise SpecError(f"unsafe table identifier: {table!r}")

        # 有载荷就是写，没有就是读：两条路径的语句形状完全不同
        if request.body is not None:
            return self._insert(table, request)
        return self._select(table, request)

    def close(self) -> None:
        """
        Release nothing: the connection belongs to the caller.
        """
        # 所有权在调用方，这里关闭会让复用的连接意外失效
        return

    ############################################################################
    # Helper Methods
    ############################################################################
    def _select(self, table: str, request: TransportRequest) -> TransportResponse:
        """
        Run one parameterised select with offset paging.

        :param table: Already validated table name.
        :param request: Request carrying the filters and the cursor.
        :return: Response whose payload is a list of row mappings.
        :raises TransportError: If the driver rejects the statement.
        """
        # 过滤条件一律用占位符绑定，值不参与字符串拼接
        filters = {
            key: value
            for key, value in request.params.items()
            if value is not None and key not in {"limit", "offset"}
        }
        # 参数名同样拼进语句（列名位置无法占位），必须逐个过白名单
        for name in filters:
            if _IDENTIFIER_PATTERN.match(name) is None:
                raise SpecError(f"unsafe filter identifier: {name!r}")

        clause = ""
        values: list[Any] = []
        if filters:
            conditions = " AND ".join(f"{name} = ?" for name in sorted(filters))
            clause = f" WHERE {conditions}"
            values = [filters[name] for name in sorted(filters)]

        # 分页走 offset 游标，与 LIMIT 一起构成可续取的页。
        # S608 是刻意豁免：表名无法用占位符绑定，已由 _IDENTIFIER_PATTERN 白名单校验，
        # 值全部走参数绑定，不存在拼接注入面。
        offset = 0
        if request.cursor is not None and request.cursor.offset is not None:
            offset = request.cursor.offset
        sql = f"SELECT * FROM {table}{clause} LIMIT ? OFFSET ?"  # noqa: S608
        values.extend([self._page_size, offset])

        # 驱动异常一律收敛，保留原因链供排障
        try:
            cursor = self._connection.cursor()
        except Exception as error:
            message = f"cannot open cursor for {table!r}: {error}"
            raise TransportError(message, dataset=request.dataset) from error

        try:
            cursor.execute(sql, values)
            columns = [item[0] for item in cursor.description or ()]
            rows = cursor.fetchall()
        except Exception as error:
            message = f"sql failed for {table!r}: {error}"
            raise TransportError(
                message, dataset=request.dataset, retryable=False
            ) from error
        finally:
            cursor.close()

        # 行转映射：列名来自驱动程序，映射交给解码器按 schema 取名
        payload = [dict(zip(columns, row, strict=True)) for row in rows]
        next_cursor = (
            Cursor(offset=offset + len(rows)) if len(rows) == self._page_size else None
        )
        return TransportResponse(payload=payload, cursor=next_cursor)

    def _insert(self, table: str, request: TransportRequest) -> TransportResponse:
        """
        Insert the encoded rows and commit.

        Only append style writes are supported: upsert and replace need
        dialect-specific conflict clauses, and guessing one is how a library
        quietly corrupts a table. A source that needs them supplies its own
        transport.

        :param table: Already validated table name.
        :param request: Request carrying ``columns`` and ``rows`` in its body.
        :return: Acknowledgement with the number of rows inserted.
        :raises SpecError: If the body is malformed or the mode is unsupported.
        :raises TransportError: If the driver rejects the statement.
        """
        # 先卡模式：SQL 的 upsert 方言化严重，不做猜测
        if request.mode and request.mode not in _APPEND_MODES:
            raise SpecError(
                f"sql transport supports append only, got mode {request.mode!r}; "
                "use a dialect specific transport for upsert or replace"
            )

        body = request.body
        if not isinstance(body, Mapping):
            raise SpecError(
                f"sql write body must be a mapping, got {type(body).__name__}"
            )

        columns = [str(name) for name in body.get("columns", [])]
        rows = list(body.get("rows", []))
        if not columns:
            raise SpecError("sql write body needs a column list")

        # 列名同样走白名单：它们来自声明，但仍是拼进语句的标识符
        for column in columns:
            if _IDENTIFIER_PATTERN.match(column) is None:
                raise SpecError(f"unsafe column identifier: {column!r}")
        if not rows:
            return TransportResponse(payload={"accepted": 0})

        # S608 同样豁免：列名与表名都经过白名单，值全部走参数绑定
        placeholders = ", ".join("?" for _ in columns)
        joined = ", ".join(columns)
        sql = f"INSERT INTO {table} ({joined}) VALUES ({placeholders})"  # noqa: S608

        try:
            cursor = self._connection.cursor()
        except Exception as error:
            message = f"cannot open cursor for {table!r}: {error}"
            raise TransportError(message, dataset=request.dataset) from error

        try:
            cursor.executemany(sql, [list(row) for row in rows])
            committed = getattr(self._connection, "commit", None)
            if callable(committed):
                committed()
        except Exception as error:
            # 失败必须回滚：executemany 可以写进去一部分，留着就是半批脏数据
            rolled_back = getattr(self._connection, "rollback", None)
            if callable(rolled_back):
                rolled_back()
            message = f"sql insert failed for {table!r}: {error}"
            raise TransportError(
                message, dataset=request.dataset, retryable=False
            ) from error
        finally:
            cursor.close()

        return TransportResponse(payload={"accepted": len(rows)})
