################################################################################
# @Project: datainfra
# @File Path: src/datainfra/kernel/source.py
# @Description: The source facade: resolves a dataset name, builds a
#               plan, drives the loop and enforces the envelope.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-17
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from types import TracebackType
from typing import Any, ClassVar, Self

# Local Modules
from datainfra.contract.dataset import DatasetSpec, SourceSpec
from datainfra.contract.errors import (
    AuthError,
    CapabilityError,
    DataInfraError,
    DecodeError,
    PageLimitError,
    ParamError,
    PartialWriteError,
    SchemaMismatchError,
    SpecError,
    TransportError,
    WriteError,
)
from datainfra.contract.ports import (
    RETRY_OWNER_KERNEL,
    RETRY_OWNER_NONE,
    RETRY_OWNER_TRANSPORT,
    AttemptStats,
    Encoder,
    Policies,
    Reader,
    Transport,
    TransportRequest,
    TransportResponse,
)
from datainfra.contract.provenance import Provenance
from datainfra.contract.query import Query
from datainfra.contract.records import DecodedPage, Record, RecordBatch
from datainfra.contract.write import WriteMode, WriteReceipt, WriteSpec
from datainfra.kernel.catalog import Catalog
from datainfra.kernel.plan import Plan, Step

################################################################################
# Module Constants
################################################################################
# 毫秒换算放在常量里，避免 durations 出现魔法数字
_MILLISECONDS_PER_SECOND = 1000.0

# 幂等键的头部名：供应商普遍接受这个写法，写在库内避免各家自创
_IDEMPOTENCY_HEADER = "Idempotency-Key"


################################################################################
# Module Classes
################################################################################
class Source:
    """
    Facade a concrete source subclasses.

    Subclasses declare ``spec`` and ``datasets`` and may override ``plan``.
    Everything else — name resolution, parameter validation, the request loop,
    schema enforcement and provenance — is owned here so that no source can
    diverge on the parts callers depend on (ADR-0005).

    :param transport: Port used to perform requests; never closed unless the
        caller declares ownership.
    :param reader: Port used to turn raw responses into records.
    :param owns_transport: Whether ``close()`` should close the transport.
    :param datasets: Declarations for a configured source; ``None`` means the
        subclass declared them as a class attribute.
    :param policies: Retry, quota and credential ports; ``None`` means none.
    :raises SpecError: If the subclass declares no datasets or no source spec.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    spec: ClassVar[SourceSpec]
    datasets: ClassVar[tuple[DatasetSpec, ...]] = ()

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self,
        *,
        transport: Transport,
        reader: Reader,
        owns_transport: bool = False,
        datasets: Sequence[DatasetSpec] | None = None,
        policies: Policies | None = None,
        encoder: Encoder | None = None,
    ) -> None:
        """
        Wire the ports and build the catalog.

        No I/O happens here: the transport is injected already constructed, so
        constructing a source never opens a socket or a file.

        :param transport: Port used to perform requests.
        :param reader: Port used to turn raw responses into records.
        :param owns_transport: Whether ``close()`` should close the transport.
        :param datasets: Declarations for a configured source; ``None`` means the
            subclass declared them as a class attribute.
        :param policies: Retry, quota and credential ports; ``None`` means none.
        :param encoder: Port used to turn records into payloads; required by
            datasets that declare a write spec.
        :raises SpecError: If the subclass declares no datasets or no spec.
        """
        # 先检查声明：没有 spec 的源无法产生 provenance，没有数据集的源取不到东西
        if not hasattr(type(self), "spec"):
            raise SpecError(f"{type(self).__name__} must declare a 'spec'")

        declared = tuple(datasets) if datasets is not None else self.datasets
        if not declared:
            raise SpecError(f"{type(self).__name__} must declare 'datasets'")

        # 端口只保存，不在这里构造，也不在这里做连通性检查
        self._transport = transport
        self._reader = reader
        self._owns_transport = owns_transport
        self._policies = policies if policies is not None else Policies()
        self._encoder = encoder

        # 目录在构造期建立一次，之后的解析不再触碰声明列表
        self._catalog = Catalog(declared)
        self._declared = declared
        self._closed = False

    ############################################################################
    # Default Methods
    ############################################################################
    def __enter__(self) -> Self:
        """
        Enter the runtime context.

        :return: This source, unchanged.
        """
        # 上下文管理器不负责建立连接：连接属于注入的传输
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """
        Leave the runtime context and release what this source owns.

        :param exc_type: Exception type raised inside the block, if any.
        :param exc_value: Exception instance raised inside the block, if any.
        :param traceback: Traceback of the exception, if any.
        """
        # 无论成功失败都要释放，避免异常路径漏掉 close
        self.close()

    def __repr__(self) -> str:
        """
        Return an unambiguous representation for debugging.

        :return: Representation containing the source id and dataset count.
        """
        # 只暴露稳定信息，避免 repr 里混进凭据或传输细节
        return (
            f"{type(self).__name__}(id={self.spec.id!r}, datasets={len(self._catalog)})"
        )

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def catalog(self) -> Catalog:
        """
        Return the catalog of declared datasets.

        :return: Immutable catalog.
        """
        # 目录是一等产物：调用方与将来的 MCP 导出都靠它自述能力
        return self._catalog

    def plan(self, query: Query, spec: DatasetSpec) -> Plan:
        """
        Turn a validated query into the steps to execute.

        Subclasses override this when one logical fetch needs several requests
        (time windows, cursor chains). This is the only extension point that
        touches the request shape.

        :param query: Validated query.
        :param spec: Declaration of the target dataset.
        :return: Plan with at least one step.
        """
        # 默认一次请求取完；需要分页的源在这里覆写
        return Plan.single()

    def fetch(self, dataset: str, /, **params: Any) -> RecordBatch:
        """
        Fetch every row of a dataset as one batch.

        :param dataset: Dataset name declared by this source.
        :param params: Parameters as declared by the dataset spec.
        :return: Single batch merging every page, with aggregated provenance.
        :raises DatasetNotFoundError: If the name is not declared.
        :raises ParamError: If a parameter is unknown or mistyped.
        :raises TransportError: If the transport fails.
        :raises DecodeError: If a response cannot be decoded.
        :raises SchemaMismatchError: If decoded columns differ from the spec.
        """
        # 解析与校验一次完成，后续所有步骤复用同一个 query
        spec, query = self._prepare(dataset, params)
        started_at = datetime.now(tz=UTC)
        clock = time.perf_counter()

        # 复用 stream 的循环，保证单批次与逐页两条路径永远同构
        batches = list(self._iter_batches(spec, query))
        duration_ms = (time.perf_counter() - clock) * _MILLISECONDS_PER_SECOND

        # 合并各页并聚合计数：物理请求数与重试数是各页之和，游标取最后一页的
        rows = tuple(row for batch in batches for row in batch.rows)
        cursor = batches[-1].cursor if batches else None
        provenance = Provenance(
            source=self.spec.id,
            dataset=spec.name,
            requested_at=started_at,
            duration_ms=duration_ms,
            physical_requests=sum(
                batch.provenance.physical_requests for batch in batches
            ),
            retries=sum(batch.provenance.retries for batch in batches),
            rate_limit_wait_ms=sum(
                batch.provenance.rate_limit_wait_ms for batch in batches
            ),
            retry_owner=(
                batches[-1].provenance.retry_owner if batches else RETRY_OWNER_NONE
            ),
            params=query.params,
        )
        return RecordBatch(
            schema=spec.output, rows=rows, provenance=provenance, cursor=cursor
        )

    def stream(self, dataset: str, /, **params: Any) -> Iterator[RecordBatch]:
        """
        Yield one batch per plan step.

        Breaking out of the loop is safe: no resource is held between steps,
        and the injected transport is not closed by this object.

        :param dataset: Dataset name declared by this source.
        :param params: Parameters as declared by the dataset spec.
        :return: Iterator of batches, one per executed step.
        :raises DatasetNotFoundError: If the name is not declared.
        :raises ParamError: If a parameter is unknown or mistyped.
        """
        # 校验在返回迭代器之前完成，调用方写错名字会立刻失败而不是等到迭代
        spec, query = self._prepare(dataset, params)
        return self._iter_batches(spec, query)

    def write(
        self,
        dataset: str,
        rows: Sequence[Record | Mapping[str, Any]],
        /,
        *,
        idempotency_key: str | None = None,
        **params: Any,
    ) -> WriteReceipt:
        """
        Deliver records to a dataset that declares a write spec.

        The kernel owns everything mechanical: validating rows against the
        declaration, splitting them into batches, encoding each batch, sending
        it, and reporting what landed. A source only declares the mode and
        supplies an encoder, which is why this method has no extension point.

        Retrying is decided by the mode: an ``APPEND`` write is never repeated
        automatically, because a retry after a lost response duplicates rows. A
        caller who knows the write is replay safe can pass ``idempotency_key``
        and get retries back.

        :param dataset: Dataset name declared by this source.
        :param rows: Records or mapping rows matching the declared schema.
        :param idempotency_key: Token making a repeat harmless, if the provider
            supports one.
        :param params: Parameters as declared by the dataset spec.
        :return: Receipt describing what was written.
        :raises CapabilityError: If the dataset is read only or the source has
            no encoder.
        :raises ParamError: If a row does not match the declared schema.
        :raises PartialWriteError: If a later batch failed after earlier ones
            were accepted; the receipt says how many rows landed.
        """
        # 能力检查先于参数校验：说「这个数据集不能写」比说「缺参数」更有用
        if self._closed:
            raise SpecError(f"source {self.spec.id!r} is closed")
        spec = self._catalog.get(dataset)
        declaration = spec.write
        if declaration is None:
            raise CapabilityError("write", subject=spec.name, source=self.spec.id)
        if self._encoder is None:
            raise CapabilityError(
                "write", subject=type(self).__name__, source=self.spec.id
            )

        query = Query(dataset=dataset, params=spec.validate_params(params))
        records = self._records_from(rows, spec)
        started_at = datetime.now(tz=UTC)
        clock = time.perf_counter()

        # 非幂等模式默认禁止自动重试；给了幂等键才恢复重试能力
        allow_retry = declaration.mode.idempotent or idempotency_key is not None
        size = declaration.max_batch_rows
        batches = declaration.batches_for(len(records))
        # REPLACE 是整表或整区间原子替换：拆成多批会让后一批覆盖前一批，静默丢数据
        if declaration.mode is WriteMode.REPLACE and batches > 1:
            message = (
                f"{spec.name!r} uses REPLACE mode and cannot span {batches} batches "
                f"({len(records)} rows > max_batch_rows={size}); raise "
                "max_batch_rows to replace atomically in one batch"
            )
            raise SpecError(message, source=self.spec.id, dataset=spec.name)

        waits: list[float] = []
        written = 0
        sent = 0
        attempts = 0
        retries = 0
        owner = RETRY_OWNER_NONE
        payload: Any = {}

        for index in range(batches):
            chunk = records[index * size : (index + 1) * size]
            body = self._encode(chunk, spec)
            # 多批写入必须按批派生幂等键，否则后续批次会被服务端当成首批重放而丢弃
            batch_key = (
                None
                if idempotency_key is None
                else (idempotency_key if batches == 1 else f"{idempotency_key}:{index}")
            )
            request = self._build_write_request(
                query, spec, declaration, body, batch_key, step=index
            )
            try:
                response, stats = self._dispatch_with_refresh(
                    request, waits, allow_retry=allow_retry
                )
            except DataInfraError as error:
                # 首批就失败时没有部分写入，原始错误更有价值
                if sent == 0:
                    raise
                receipt = self._receipt(
                    spec,
                    declaration,
                    sent,
                    written,
                    payload,
                    started_at,
                    clock,
                    attempts,
                    retries,
                    owner,
                    waits,
                    query.params,
                )
                message = f"write failed after {written} rows: {error}"
                raise PartialWriteError(
                    message,
                    receipt=receipt,
                    source=self.spec.id,
                    dataset=spec.name,
                ) from error

            sent += 1
            written += len(chunk)
            attempts += stats.attempts
            retries += stats.retries
            # 归属由调度层决定：读路径同样口径，两条路径不能有两种解释
            owner = stats.owner
            # 原样保留服务端回执：解析它是解码器的活，内核不猜
            payload = response.payload

        return self._receipt(
            spec,
            declaration,
            sent,
            written,
            payload,
            started_at,
            clock,
            attempts,
            retries,
            owner,
            waits,
            query.params,
        )

    def close(self) -> None:
        """
        Release resources owned by this source.

        Idempotent. A transport supplied by the caller is never closed here,
        because ownership stays with whoever built it.
        """
        # 重复调用必须安全：上下文管理器与显式调用可能同时发生
        if self._closed:
            return
        self._closed = True
        if self._owns_transport:
            self._transport.close()

    ############################################################################
    # Helper Methods
    ############################################################################
    def _prepare(
        self, dataset: str, params: Mapping[str, Any]
    ) -> tuple[DatasetSpec, Query]:
        """
        Resolve a dataset name and validate its parameters.

        :param dataset: Dataset name as written by the caller.
        :param params: Raw parameters supplied by the caller.
        :return: Declaration and validated query.
        :raises SpecError: If the source has been closed.
        :raises DatasetNotFoundError: If the name is not declared.
        :raises ParamError: If a parameter is unknown or mistyped.
        """
        # 关闭后继续取数会让行为取决于传输实现，直接拒绝更可预测
        if self._closed:
            raise SpecError(f"source {self.spec.id!r} is closed")

        # 名字在这里变成声明，字符串不再向内传递（ADR-0006）
        spec = self._catalog.get(dataset)
        validated = spec.validate_params(params)
        return spec, Query(dataset=dataset, params=validated)

    def _iter_batches(self, spec: DatasetSpec, query: Query) -> Iterator[RecordBatch]:
        """
        Execute a plan and yield one batch per step.

        :param spec: Declaration of the target dataset.
        :param query: Validated query.
        :return: Iterator of batches.
        """
        # 计划由源产出，循环由内核拥有：这是 ADR-0005 的核心边界
        plan = self.plan(query, spec)
        steps = plan.steps
        static_index = 0
        step = steps[0]
        while True:
            clock = time.perf_counter()
            response, stats = self._execute(step, query, spec)
            page = self._decode(response, spec)
            self._check_schema(page, spec)
            duration_ms = (time.perf_counter() - clock) * _MILLISECONDS_PER_SECOND

            # 每页独立携带出处，聚合与否由 fetch 决定
            yield RecordBatch(
                schema=page.schema,
                rows=page.rows,
                provenance=Provenance(
                    source=self.spec.id,
                    dataset=spec.name,
                    requested_at=datetime.now(tz=UTC),
                    duration_ms=duration_ms,
                    physical_requests=stats.attempts,
                    retries=stats.retries,
                    rate_limit_wait_ms=stats.wait_ms,
                    retry_owner=stats.owner,
                    params=query.params,
                ),
                cursor=response.cursor,
            )

            next_index = step.index + 1
            # 当前静态切片声明了追游标且响应带游标：保留本切片的 Step.params 续页，
            # 直到当前切片的游标耗尽再进入下一个静态切片（支持时间窗 × 游标二维分页）
            if plan.follow_cursor and response.cursor is not None:
                if next_index >= plan.max_steps:
                    message = (
                        f"{spec.name!r} needs more than max_steps={plan.max_steps} "
                        f"requests; narrow the query or raise max_steps on the source"
                    )
                    raise PageLimitError(
                        message, source=self.spec.id, dataset=spec.name
                    )
                step = Step(
                    index=next_index,
                    cursor=response.cursor,
                    params=steps[static_index].params,
                )
                continue

            static_index += 1
            if static_index >= len(steps):
                return

            # 追游标模式下跨切片仍受 max_steps 总请求上限保护，防止总页数失控
            if plan.follow_cursor and next_index >= plan.max_steps:
                message = (
                    f"{spec.name!r} needs more than max_steps={plan.max_steps} "
                    f"requests; narrow the query or raise max_steps on the source"
                )
                raise PageLimitError(message, source=self.spec.id, dataset=spec.name)
            next_static = steps[static_index]
            step = Step(
                index=next_index,
                cursor=next_static.cursor,
                params=next_static.params,
            )

    def _execute(
        self, step: Step, query: Query, spec: DatasetSpec
    ) -> tuple[TransportResponse, AttemptStats]:
        """
        Perform exactly one logical request, policies included.

        This method must never be overridden. A source that replaces it also
        gives up retries, quotas and tracing, which is exactly the failure mode
        ADR-0005 exists to prevent.

        A rejected credential is handled here rather than by the retry policy:
        the token is renewed once and the request repeated once. Anything more
        would hammer an endpoint that is already refusing us.

        :param step: Step being executed.
        :param query: Validated query.
        :param spec: Declaration of the target dataset.
        :return: Raw response and the statistics of the work it took.
        :raises AuthError: If the credential is rejected and cannot be renewed.
        :raises TransportError: If the transport raises anything unexpected.
        """
        # 请求只组装一次，除非令牌被换掉：换令牌会改变头部与查询串
        request = self._build_request(step, query, spec)
        waits: list[float] = []
        response, stats = self._dispatch_with_refresh(request, waits)
        return response, replace(stats, wait_ms=sum(waits))

    def _dispatch_with_refresh(
        self, request: TransportRequest, waits: list[float], *, allow_retry: bool = True
    ) -> tuple[TransportResponse, AttemptStats]:
        """
        Dispatch one request and renew the credential once on auth rejection.

        :param request: Request ready to send.
        :param waits: Accumulator for quota waits, in milliseconds.
        :param allow_retry: Whether the retry strategy may repeat the request.
        :return: Raw response and attempt statistics before wait accounting.
        :raises AuthError: If the credential is rejected and cannot be renewed.
        """
        # 读写共用同一套 401 续期逻辑，避免写路径在令牌临期时直接失败
        try:
            return self._dispatch(request, waits, allow_retry=allow_retry)
        except AuthError:
            auth = self._policies.auth
            # 静态方案换不出新凭据，再试一次只会得到同样的 401
            if auth is None or not auth.refresh():
                raise

            # 保留非认证请求头（如 Idempotency-Key），只覆盖续期后的凭据贡献
            refreshed_headers = dict(request.headers)
            refreshed_headers.update(auth.headers())
            refreshed = replace(
                request,
                headers=refreshed_headers,
                extra_query=dict(auth.query()),
            )
            response, second = self._dispatch(refreshed, waits, allow_retry=allow_retry)
            # 被拒的那一次也是真实发出的请求，必须计入尝试与重试
            stats = AttemptStats(
                attempts=second.attempts + 1,
                retries=second.retries + 1,
                owner=second.owner,
            )
            return response, stats

    def _build_request(
        self, step: Step, query: Query, spec: DatasetSpec
    ) -> TransportRequest:
        """
        Assemble the request, including whatever the policy layer contributes.

        :param step: Step being executed.
        :param query: Validated query.
        :param spec: Declaration of the target dataset.
        :return: Request ready to dispatch.
        """
        # 认证信息在组装期取一次：引擎内部有缓存，重复取不会多发令牌请求
        auth = self._policies.auth
        headers = dict(auth.headers()) if auth is not None else {}
        extra_query = dict(auth.query()) if auth is not None else {}

        # 逐步参数覆盖查询参数：时间窗切分靠这一条，缺了它就表达不出「第 3 天」
        params = dict(query.params)
        if step.params:
            unknown = sorted(set(step.params) - {p.name for p in spec.params})
            if unknown:
                message = f"step {step.index} sets undeclared parameters: {unknown}"
                raise SpecError(message, source=self.spec.id, dataset=spec.name)
            params.update(step.params)

        # 传输只认参数、游标与定位串，不认识数据集声明
        return TransportRequest(
            dataset=query.dataset,
            params=params,
            cursor=step.cursor,
            step=step.index,
            locator=spec.locator,
            headers=headers,
            extra_query=extra_query,
        )

    def _dispatch(
        self, request: TransportRequest, waits: list[float], *, allow_retry: bool = True
    ) -> tuple[TransportResponse, AttemptStats]:
        """
        Send one request through the quota gate and the retry strategy.

        :param request: Request to send.
        :param waits: Accumulator for quota waits, in milliseconds.
        :param allow_retry: Whether the retry strategy may repeat the request.
        :return: Response and the attempt statistics before wait accounting.
        """

        # 令牌桶在每次尝试前都要过一遍：重试同样消耗配额
        def call() -> TransportResponse:
            limiter = self._policies.rate_limit
            if limiter is not None:
                waits.append(limiter.acquire() * _MILLISECONDS_PER_SECOND)
            return self._send(request)

        retry = self._policies.retry
        # 传输自带重试时由它负责，内核再加一层会得到双重退避与失真计数
        if self._transport.capabilities.owns_retry:
            return call(), AttemptStats(attempts=1, owner=RETRY_OWNER_TRANSPORT)

        # 非幂等写入不允许自动重试：重放会把同一批行写两次
        if retry is None or not allow_retry:
            return call(), AttemptStats(attempts=1, owner=RETRY_OWNER_NONE)

        response, counted = retry.run(call)
        return response, AttemptStats(
            attempts=counted.attempts,
            retries=counted.retries,
            owner=RETRY_OWNER_KERNEL,
        )

    def _send(self, request: TransportRequest) -> TransportResponse:
        """
        Perform one physical request through the transport port.

        :param request: Request to perform.
        :return: Raw response from the transport.
        :raises TransportError: If the transport raises anything unexpected.
        """
        try:
            return self._transport.send(request)
        except DataInfraError:
            raise
        except Exception as error:
            # 任何非本库异常都收敛成可重试的传输错误，保留原因链
            message = f"transport failed for {request.dataset!r}: {error}"
            raise TransportError(
                message, source=self.spec.id, dataset=request.dataset
            ) from error

    def _records_from(
        self, rows: Sequence[Record | Mapping[str, Any]], spec: DatasetSpec
    ) -> tuple[Record, ...]:
        """
        Normalise caller input into validated records.

        :param rows: Records or mapping rows supplied by the caller.
        :param spec: Declaration the rows must match.
        :return: Records in declaration order.
        :raises ParamError: If a mapping lacks a column, carries an unknown one,
            or a record has the wrong width.
        """
        # 映射行按声明顺序取值，顺序由库负责而不是调用方；同时校验非空列
        columns = spec.output.column_names
        width = len(columns)
        required_columns = [
            (col_index, col.name)
            for col_index, col in enumerate(spec.output.fields)
            if not col.nullable
        ]
        records: list[Record] = []

        for index, row in enumerate(rows):
            if isinstance(row, Record):
                if len(row.values) != width:
                    message = (
                        f"row {index} has {len(row.values)} values, schema has {width}"
                    )
                    raise ParamError(message)
                record = row
            else:
                unknown = sorted(set(row) - set(columns))
                if unknown:
                    raise ParamError(f"row {index} has unknown columns: {unknown}")
                missing = [name for name in columns if name not in row]
                if missing:
                    raise ParamError(f"row {index} is missing columns: {missing}")
                record = Record(values=tuple(row[name] for name in columns))

            for col_index, col_name in required_columns:
                if record.values[col_index] is None:
                    raise ParamError(
                        f"row {index} has None for non-nullable column {col_name!r}"
                    )
            records.append(record)

        return tuple(records)

    def _build_write_request(
        self,
        query: Query,
        spec: DatasetSpec,
        declaration: WriteSpec,
        body: Any,
        idempotency_key: str | None,
        *,
        step: int = 0,
    ) -> TransportRequest:
        """
        Assemble a write request.

        :param query: Validated query carrying the parameters.
        :param spec: Declaration of the target dataset.
        :param declaration: Write declaration supplying the method and mode.
        :param body: Encoded payload.
        :param idempotency_key: Replay token, added as a header when present.
        :param step: Zero-based batch index.
        :return: Request ready to dispatch.
        """
        # 凭据与读路径共用同一个引擎，缓存因此也是共享的
        auth = self._policies.auth
        headers = dict(auth.headers()) if auth is not None else {}
        extra_query = dict(auth.query()) if auth is not None else {}
        if idempotency_key is not None:
            headers[_IDEMPOTENCY_HEADER] = idempotency_key

        return TransportRequest(
            dataset=query.dataset,
            params=query.params,
            step=step,
            locator=spec.locator,
            headers=headers,
            extra_query=extra_query,
            method=declaration.method,
            body=body,
            mode=declaration.mode.value,
        )

    def _encode(self, rows: Sequence[Record], spec: DatasetSpec) -> Any:
        """
        Encode one batch of records through the encoder port.

        :param rows: Validated records for this batch.
        :param spec: Declaration of the dataset being written.
        :return: Opaque payload for the transport.
        :raises WriteError: If the encoder raises anything unexpected.
        """
        # 编码失败统一收敛为 WriteError，避免第三方或自定义编码器的裸异常逃逸
        assert self._encoder is not None  # noqa: S101 —— write() 入口已校验非空
        try:
            return self._encoder.encode(rows, spec)
        except DataInfraError:
            raise
        except Exception as error:
            message = f"cannot encode rows for {spec.name!r}: {error}"
            raise WriteError(message, source=self.spec.id, dataset=spec.name) from error

    def _receipt(  # noqa: PLR0913 —— 全是已聚合的计数器，打包成对象只会增加分配
        self,
        spec: DatasetSpec,
        declaration: WriteSpec,
        batches: int,
        written: int,
        payload: Any,
        started_at: datetime,
        clock: float,
        attempts: int,
        retries: int,
        owner: str,
        waits: Sequence[float],
        params: Mapping[str, Any],
    ) -> WriteReceipt:
        """
        Build the receipt describing a write.

        :param spec: Declaration of the dataset written to.
        :param declaration: Write declaration supplying the mode.
        :param batches: Batches accepted so far.
        :param written: Rows accepted so far.
        :param payload: Last response body, kept raw.
        :param started_at: Moment the call started.
        :param clock: ``perf_counter`` value at the start of the call.
        :param attempts: Physical requests made.
        :param retries: Retries among those attempts.
        :param owner: Layer responsible for retrying, as reported per batch.
        :param waits: Quota waits accumulated per attempt.
        :param params: Validated query parameters attached to the write.
        :return: Receipt carrying aggregated provenance.
        """
        # 因果字段与读路径同形，日志管道不必为写单独写一套解析
        duration_ms = (time.perf_counter() - clock) * _MILLISECONDS_PER_SECOND
        provenance = Provenance(
            source=self.spec.id,
            dataset=spec.name,
            requested_at=started_at,
            duration_ms=duration_ms,
            physical_requests=attempts,
            retries=retries,
            rate_limit_wait_ms=sum(waits),
            retry_owner=owner,
            params=params,
        )
        return WriteReceipt(
            dataset=spec.name,
            mode=declaration.mode,
            batches=batches,
            rows_written=written,
            provenance=provenance,
            payload=payload,
        )

    def _decode(self, response: TransportResponse, spec: DatasetSpec) -> DecodedPage:
        """
        Decode a response through the reader port.

        :param response: Raw response from the transport.
        :param spec: Declaration of the target dataset.
        :return: Decoded page.
        :raises DecodeError: If the reader raises anything unexpected.
        """
        # 解码失败一律归为 decode 阶段，调用方不必知道是哪个解码器抛的
        try:
            return self._reader.decode(response, spec)
        except DataInfraError:
            raise
        except Exception as error:
            message = f"cannot decode response for {spec.name!r}: {error}"
            raise DecodeError(
                message, source=self.spec.id, dataset=spec.name
            ) from error

    def _check_schema(self, page: DecodedPage, spec: DatasetSpec) -> None:
        """
        Enforce that decoded columns match the declaration exactly.

        :param page: Decoded page.
        :param spec: Declaration of the target dataset.
        :raises SchemaMismatchError: If columns or types differ in any way.
        """
        # 比签名而不是比列名：类型漂移同样是破坏契约，而且更难发现
        if page.schema.signatures == spec.output.signatures:
            return
        raise SchemaMismatchError(
            spec.name,
            expected=spec.output.signatures,
            actual=page.schema.signatures,
            source=self.spec.id,
        )
