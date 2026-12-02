################################################################################
# @Project: datainfra
# @File Path: tests/contract/test_invariants.py
# @Description: The six contract invariants, each asserted against a
#               real kernel run rather than against documentation.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-01
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from typing import Any

# Third-Party Libraries
import pytest
from support import (
    BARS_SCHEMA,
    FakeSource,
    PagedSource,
    faulted_source,
    page,
    paged_source,
    records_source,
    source_with_reader,
    source_with_transport,
)

# Local Modules
from datainfra import (
    Cursor,
    DatasetNotFoundError,
    DecodeError,
    ErrorStage,
    Field,
    FieldType,
    ParamError,
    Schema,
    SchemaMismatchError,
    Source,
    SpecError,
    TransportError,
    TransportRequest,
    TransportResponse,
)
from datainfra.reader import RecordsReader
from datainfra.transport import CallableTransport, MemoryTransport


################################################################################
# Module Functions
################################################################################
def test_construction_performs_no_io() -> None:
    """
    Verify invariant 1: building a source issues no request and closes nothing.
    """
    # 构造期只装配端口，任何 IO 都说明连接被提前建立
    transport = MemoryTransport(pages=[page()])

    FakeSource(transport=transport, reader=RecordsReader(BARS_SCHEMA))

    assert transport.request_count == 0
    assert transport.close_count == 0


def test_fetch_returns_declared_schema() -> None:
    """
    Verify invariant 2: the returned schema equals the declared output.
    """
    # 信封里的 schema 必须就是声明的那一个，下游据此列名取值
    source, _ = records_source()

    batch = source.fetch("equity.bars", symbol="AAA")

    assert batch.schema.signatures == BARS_SCHEMA.signatures
    assert batch.row_count == 2


def test_schema_type_drift_is_rejected() -> None:
    """
    Verify invariant 2: a decoder reporting a different type is refused.
    """
    # 类型漂移比列名漂移更难发现，必须在比较签名时一起拦住
    drifted = Schema(
        fields=(
            Field(name="symbol", type=FieldType.STRING, nullable=False),
            Field(name="close", type=FieldType.STRING),
        )
    )
    source, _ = source_with_reader(RecordsReader(drifted))

    with pytest.raises(SchemaMismatchError) as captured:
        source.fetch("equity.bars", symbol="AAA")

    assert captured.value.stage is ErrorStage.VALIDATE
    assert "close:float" in captured.value.expected
    assert "close:string" in captured.value.actual


def test_missing_column_is_rejected() -> None:
    """
    Verify invariant 2: a decoder that drops a column is refused.
    """
    # 少一列同样是违约，不能因为「其余列都对」就放过
    partial = Schema(fields=(Field(name="symbol", type=FieldType.STRING),))
    source, _ = source_with_reader(RecordsReader(partial))

    with pytest.raises(SchemaMismatchError):
        source.fetch("equity.bars", symbol="AAA")


def test_unknown_dataset_suggests_candidates() -> None:
    """
    Verify the resolve error carries the closest declared names.
    """
    # 拼错名字时要立刻给出候选，而不是让调用方去翻文档
    source, _ = records_source()

    with pytest.raises(DatasetNotFoundError) as captured:
        source.fetch("equity.bar", symbol="AAA")

    assert captured.value.stage is ErrorStage.RESOLVE
    assert "equity.bars" in captured.value.candidates


def test_unknown_parameter_is_rejected() -> None:
    """
    Verify invariant 3: an undeclared parameter fails instead of being dropped.
    """
    # 静默丢弃参数会让调用方以为筛选生效了，这是最危险的一类沉默
    source, _ = records_source()

    with pytest.raises(ParamError) as captured:
        source.fetch("equity.bars", symbol="AAA", limitt=10)

    assert "limitt" in str(captured.value)


def test_missing_required_parameter_is_rejected() -> None:
    """
    Verify invariant 3: a missing required parameter fails at the facade.
    """
    # 必填参数缺失要在入口失败，不能带着 None 一路走到解码
    source, _ = records_source()

    with pytest.raises(ParamError) as captured:
        source.fetch("equity.bars")

    assert "symbol" in str(captured.value)


def test_transport_failure_is_structured() -> None:
    """
    Verify invariant 3: transport failures become retryable TransportError.
    """
    # 第三方异常必须收敛成本库类型，否则调用方无法统一处理
    source, _ = faulted_source(RuntimeError("boom"))

    with pytest.raises(TransportError) as captured:
        source.fetch("equity.bars", symbol="AAA")

    error = captured.value
    assert error.stage is ErrorStage.TRANSPORT
    assert error.retryable is True
    assert error.source == "fake"
    assert error.dataset == "equity.bars"
    assert isinstance(error.__cause__, RuntimeError)


def test_decode_failure_is_structured() -> None:
    """
    Verify invariant 3: undecodable payloads become DecodeError.
    """
    # 载荷形状错误属于解码阶段，不能冒泡成 KeyError 或 TypeError
    transport = MemoryTransport(pages=[TransportResponse(payload="not-a-list-of-rows")])
    source = FakeSource(transport=transport, reader=RecordsReader(BARS_SCHEMA))

    with pytest.raises(DecodeError) as captured:
        source.fetch("equity.bars", symbol="AAA")

    assert captured.value.stage is ErrorStage.DECODE


def test_stream_stops_fetching_after_break() -> None:
    """
    Verify invariant 4: breaking out of the stream stops further requests.
    """
    # 早停必须立即停止物理请求，而不是先取完再丢弃
    source, transport = paged_source()

    for batch in source.stream("equity.bars", symbol="AAA"):
        assert batch.row_count == 2
        break

    assert transport.request_count == 1


def test_stream_runs_every_step() -> None:
    """
    Verify invariant 4: a full stream performs exactly one request per step.
    """
    # 计划有几步就发几个请求，这是「物理请求数 = 计划步数」的基线
    source, transport = paged_source()

    batches = list(source.stream("equity.bars", symbol="AAA"))

    assert len(batches) == 3
    assert transport.request_count == 3


def test_fetch_aggregates_every_page() -> None:
    """
    Verify that fetch merges pages and sums the physical request count.
    """
    # 单批次路径与逐页路径必须同构，否则两条 API 的行为会慢慢分叉
    source, _ = paged_source()

    batch = source.fetch("equity.bars", symbol="AAA")

    assert batch.row_count == 6
    assert batch.provenance.physical_requests == 3


def test_cursor_is_forwarded_to_transport() -> None:
    """
    Verify that plan cursors reach the transport unchanged.
    """
    # 游标是分页的唯一载体，传丢一次就会静默重复取第一页
    seen: list[Any] = []

    def handler(request: TransportRequest) -> TransportResponse:
        """
        Record the cursor of every request.

        :param request: Incoming request.
        :return: A single scripted page.
        """
        # 只关心游标，响应内容与游标无关
        seen.append(request.cursor)
        return page()

    source = PagedSource(
        transport=CallableTransport(handler),
        reader=RecordsReader(BARS_SCHEMA),
    )

    list(source.stream("equity.bars", symbol="AAA"))

    assert seen == [
        Cursor(token="t1"),
        Cursor(token="t2"),
        Cursor(token="t3"),
    ]


def test_injected_transport_is_not_closed() -> None:
    """
    Verify that ownership of an injected transport stays with the caller.
    """
    # 库不发明所有权模型：谁构造传输谁负责关闭
    source, transport = records_source()

    source.close()

    assert transport.close_count == 0


def test_owned_transport_is_closed_once() -> None:
    """
    Verify that an owned transport is closed exactly once.
    """
    # 显式声明所有权时才关闭，且必须幂等
    transport = MemoryTransport(pages=[page()])
    source = source_with_transport(transport, owns=True)

    source.close()
    source.close()

    assert transport.close_count == 1


def test_closed_source_refuses_fetch() -> None:
    """
    Verify a closed source fails instead of reusing stale state.
    """
    # 关闭后继续取数的行为取决于传输实现，直接拒绝才可预测
    source, _ = records_source()
    source.close()

    with pytest.raises(SpecError) as captured:
        source.fetch("equity.bars", symbol="AAA")

    assert "closed" in str(captured.value)


def test_source_never_overrides_execution() -> None:
    """
    Verify invariant 6: a source only adds declarations and hooks.
    """
    # 覆写 _execute 等于放弃重试、配额与追踪，ADR-0005 明令禁止
    assert "_execute" not in FakeSource.__dict__
    assert "_iter_batches" not in FakeSource.__dict__
    assert "fetch" not in FakeSource.__dict__
    assert "stream" not in FakeSource.__dict__

    # 唯一允许覆写的钩子是 plan
    assert set(PagedSource.__dict__) & {"fetch", "stream", "_execute"} == set()
    assert "plan" in PagedSource.__dict__


def test_provenance_is_fully_populated() -> None:
    """
    Verify every provenance field is filled by the kernel.
    """
    # 出处是排障第一手信息，任何空字段都意味着观测断链
    source, _ = records_source()

    provenance = source.fetch("equity.bars", symbol="AAA").provenance

    assert provenance.source == "fake"
    assert provenance.dataset == "equity.bars"
    assert provenance.requested_at.tzinfo is not None
    assert provenance.physical_requests == 1
    assert provenance.retries == 0
    assert provenance.cache_hit is False
    assert provenance.params["symbol"] == "AAA"
    assert provenance.duration_ms >= 0


def test_empty_page_keeps_declared_schema() -> None:
    """
    Verify an empty result is a normal batch, not ``None``.
    """
    # 空结果是正常语义，下游不该为此写 if batch is None
    transport = MemoryTransport(pages=[TransportResponse(payload=[])])
    source = FakeSource(transport=transport, reader=RecordsReader(BARS_SCHEMA))

    batch = source.fetch("equity.bars", symbol="AAA")

    assert batch.is_empty
    assert batch.row_count == 0
    assert batch.schema.signatures == BARS_SCHEMA.signatures


def test_source_without_datasets_is_rejected() -> None:
    """
    Verify a source that declares nothing fails at construction.
    """

    # 没有数据集的源永远取不到数据，属于声明错误而非运行错误
    class EmptySource(Source):
        """
        Source that declares a spec but no dataset, used as a negative case.
        """

        spec = FakeSource.spec

    with pytest.raises(SpecError):
        EmptySource(
            transport=MemoryTransport(pages=[]), reader=RecordsReader(BARS_SCHEMA)
        )
