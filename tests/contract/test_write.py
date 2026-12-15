################################################################################
# @Project: datainfra
# @File Path: tests/contract/test_write.py
# @Description: Contract tests for the write pipeline: batching, capability
#               checks, retry safety and the receipt that proves what landed.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-16
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

# Third-Party Libraries
import pytest
from support import (
    BARS_SCHEMA,
    BARS_SPEC,
    FakeSource,
    WritableBarsSource,
    get_server,
)

# Local Modules
from datainfra import (
    AuthError,
    CapabilityError,
    DatasetSpec,
    ParamError,
    PartialWriteError,
    Policies,
    Record,
    Source,
    SourceSpec,
    SpecError,
    TransportCapabilities,
    TransportError,
    TransportRequest,
    TransportResponse,
    WriteError,
    WriteMode,
    WriteSpec,
)
from datainfra.encoder import JsonRows
from datainfra.policy import Backoff, RetryPolicy
from datainfra.reader import RecordsReader
from datainfra.transport import HttpTransport

################################################################################
# Module Constants
################################################################################
# 退避关掉真实等待：断言的是次数与回执，不是时长
FAST_BACKOFF = Backoff(base=0.01, max_delay=0.01, jitter=0.0)

# 五行数据，配合 max_batch_rows=2 得到三批
FIVE_ROWS: tuple[dict[str, Any], ...] = tuple(
    {"symbol": f"S{index}", "close": float(index)} for index in range(5)
)


################################################################################
# Module Functions
################################################################################
def test_write_splits_the_input_into_batches() -> None:
    """
    Verify rows are grouped by ``max_batch_rows``.
    """
    # 批大小由声明决定，调用方不该关心，也不该被要求自己切
    transport = _WriteTransport([_ack()])
    source = _writable(transport)

    receipt = source.write("equity.bars", list(FIVE_ROWS), symbol="AAA")

    assert receipt.batches == 3
    assert receipt.rows_written == 5
    assert [len(item.body) for item in transport.writes] == [2, 2, 1]


def test_write_sends_the_declared_method_and_mode() -> None:
    """
    Verify the transport receives method and mode.
    """
    # SQL 靠 mode 选语句，HTTP 靠 method 选动词，两者都不能由传输猜
    transport = _WriteTransport([_ack()])
    source = _writable(transport)

    source.write("equity.bars", list(FIVE_ROWS[:1]), symbol="AAA")

    request = transport.writes[0]
    assert request.method == "POST"
    assert request.mode == "upsert"


def test_read_only_dataset_refuses_writes() -> None:
    """
    Verify a dataset without a write spec rejects ``write``.
    """
    # 只读是声明出来的，不是靠运行时失败才知道
    source = FakeSource(
        transport=_WriteTransport([_ack()]), reader=RecordsReader(BARS_SCHEMA)
    )

    with pytest.raises(CapabilityError) as caught:
        source.write("equity.bars", [{"symbol": "AAA", "close": 1.0}])

    assert caught.value.capability == "write"


def test_writable_dataset_needs_an_encoder() -> None:
    """
    Verify a writable source without an encoder fails before any request.
    """
    # 没编码器就发不出载荷，早失败比发出空请求好
    source = WritableBarsSource(
        transport=_WriteTransport([_ack()]), reader=RecordsReader(BARS_SCHEMA)
    )

    with pytest.raises(CapabilityError):
        source.write("equity.bars", [{"symbol": "AAA", "close": 1.0}], symbol="AAA")


def test_append_writes_are_not_retried() -> None:
    """
    Verify a non-idempotent write is attempted exactly once.
    """
    # 丢失响应后重放会把同一批行写两次，这种账算不回来
    transport = _WriteTransport([TransportError("503")])
    source = _appendable(transport)

    with pytest.raises(TransportError):
        source.write("equity.bars", [{"symbol": "AAA", "close": 1.0}], symbol="AAA")

    assert transport.writes == []


def test_idempotency_key_restores_retries() -> None:
    """
    Verify a caller supplied key makes an append replay safe.
    """
    # 调用方给了幂等键，服务端就能去重，重试因此重新安全
    transport = _WriteTransport([TransportError("503"), _ack()])
    source = _appendable(transport)

    receipt = source.write(
        "equity.bars",
        [{"symbol": "AAA", "close": 1.0}],
        idempotency_key="key-1",
        symbol="AAA",
    )

    assert receipt.rows_written == 1
    assert transport.writes[0].headers["Idempotency-Key"] == "key-1"


def test_partial_write_carries_a_receipt() -> None:
    """
    Verify a later batch failure reports what already landed.
    """
    # 只报「失败」的话，调用方无法判断该重发剩余行还是人工对账
    transport = _WriteTransport([_ack(), TransportError("503")])
    source = _writable(transport)

    with pytest.raises(PartialWriteError) as caught:
        source.write("equity.bars", list(FIVE_ROWS), symbol="AAA")

    receipt = caught.value.receipt
    assert receipt.rows_written == 2
    assert receipt.batches == 1
    assert receipt.mode is WriteMode.UPSERT


def test_write_rejects_an_unknown_column() -> None:
    """
    Verify a row key that is not declared fails before sending.
    """
    # 未知列说明调用方与声明不一致，发出去只会被服务端静默忽略
    source = _writable(_WriteTransport([_ack()]))

    with pytest.raises(ParamError):
        source.write(
            "equity.bars", [{"symbol": "AAA", "close": 1.0, "extra": 2}], symbol="AAA"
        )


def test_write_rejects_a_missing_column() -> None:
    """
    Verify a row missing a declared column fails before sending.
    """
    # 缺列会被驱动当成 NULL 或直接报错，两种都不该由内核替调用方决定
    source = _writable(_WriteTransport([_ack()]))

    with pytest.raises(ParamError):
        source.write("equity.bars", [{"symbol": "AAA"}], symbol="AAA")


def test_write_accepts_prebuilt_records() -> None:
    """
    Verify records can be written without re-validating their keys.
    """
    # 从上一批读到的记录可以直接写回，省掉一次字典转换
    transport = _WriteTransport([_ack()])
    source = _writable(transport)

    receipt = source.write("equity.bars", [Record(values=("AAA", 1.5))], symbol="AAA")

    assert receipt.rows_written == 1


def test_write_provenance_counts_attempts() -> None:
    """
    Verify attempts and retries reach the receipt's provenance.
    """
    # 没有出处就无法回答「这次写到底发了几次请求」
    transport = _WriteTransport([TransportError("503"), _ack()])
    source = _writable(transport)

    receipt = source.write("equity.bars", list(FIVE_ROWS[:1]), symbol="AAA")

    assert receipt.provenance.physical_requests == 2
    assert receipt.provenance.retries == 1


def test_empty_input_writes_nothing() -> None:
    """
    Verify zero rows sends no request at all.
    """
    # 空输入不该产生一个空请求：多数接口会把它当成一次无效写入
    transport = _WriteTransport([_ack()])
    source = _writable(transport)

    receipt = source.write("equity.bars", [], symbol="AAA")

    assert receipt.batches == 0
    assert receipt.rows_written == 0
    assert transport.writes == []


def test_http_write_posts_a_json_body() -> None:
    """
    Verify a write really travels over HTTP as a JSON body.
    """
    # 前面的用例都在假传输上跑，这一条才证明序列化与方法是通的
    server = get_server()
    source = _HttpWritable(
        transport=HttpTransport(server.base_url, proxies={}),
        reader=RecordsReader(BARS_SCHEMA),
        encoder=JsonRows(),
    )

    receipt = source.write(
        "equity.bars",
        [{"symbol": "AAA", "close": 1.5}, {"symbol": "BBB", "close": 2.5}],
        symbol="AAA",
    )

    # HTTP 的回执是文本：库不解析它，调用方自己 json.loads 即可
    assert receipt.rows_written == 2
    assert json.loads(receipt.payload)["accepted"] == 2
    assert receipt.provenance.params == {"symbol": "AAA"}


def test_replace_write_refuses_multiple_batches() -> None:
    """
    Verify REPLACE rejects inputs wider than ``max_batch_rows``.
    """
    # 多批 REPLACE 会让后批覆盖前批、静默丢数据，必须在发请求前直接拒绝
    transport = _WriteTransport([_ack()])
    source = _ReplaceBarsSource(
        transport=transport,
        reader=RecordsReader(BARS_SCHEMA),
        encoder=JsonRows(),
    )

    with pytest.raises(SpecError, match="REPLACE"):
        source.write("equity.bars", list(FIVE_ROWS), symbol="AAA")

    assert transport.writes == []


def test_multi_batch_write_derives_distinct_idempotency_keys_and_steps() -> None:
    """
    Verify each batch receives a distinct idempotency key and step index.
    """
    # 多批复用同一个键会被服务端当成重放而丢弃后续批次；step 必须随批次递增
    transport = _WriteTransport([_ack()])
    source = _appendable(transport)

    receipt = source.write(
        "equity.bars", list(FIVE_ROWS), idempotency_key="job-42", symbol="AAA"
    )

    assert receipt.batches == 3
    assert [req.headers["Idempotency-Key"] for req in transport.writes] == [
        "job-42:0",
        "job-42:1",
        "job-42:2",
    ]
    assert [req.step for req in transport.writes] == [0, 1, 2]
    assert receipt.provenance.params == {"symbol": "AAA"}


def test_write_refreshes_expired_token_once_and_preserves_idempotency_key() -> None:
    """
    Verify write recovers from a 401 by renewing the credential once.
    """
    # 写路径与读路径保持对称：令牌临期被拒时续期一次，并保留幂等键头部
    auth = _RenewableAuth()
    transport = _WriteTransport([AuthError("expired"), _ack()])
    source = WritableBarsSource(
        transport=transport,
        reader=RecordsReader(BARS_SCHEMA),
        encoder=JsonRows(),
        policies=Policies(auth=auth),
    )

    receipt = source.write(
        "equity.bars",
        [{"symbol": "AAA", "close": 1.0}],
        idempotency_key="k1",
        symbol="AAA",
    )

    assert auth.refreshes == 1
    assert receipt.provenance.physical_requests == 2
    assert receipt.provenance.retries == 1
    assert transport.writes[0].headers["Authorization"] == "Bearer token-2"
    assert transport.writes[0].headers["Idempotency-Key"] == "k1"


def test_unexpected_encoder_error_is_wrapped_as_write_error() -> None:
    """
    Verify a failing encoder surfaces as :class:`WriteError`.
    """
    # 编码器抛出非本库异常时应收敛进错误树，不向调用方泄漏裸异常
    source = WritableBarsSource(
        transport=_WriteTransport([_ack()]),
        reader=RecordsReader(BARS_SCHEMA),
        encoder=_BrokenEncoder(),
    )

    with pytest.raises(WriteError, match="cannot encode rows"):
        source.write("equity.bars", [{"symbol": "AAA", "close": 1.0}], symbol="AAA")


def test_write_enforces_non_nullable_columns() -> None:
    """
    Verify writing ``None`` into a ``nullable=False`` column fails pre-I/O.
    """
    # symbol 声明了 nullable=False，映射行与 Record 行均须在发请求前拦截
    transport = _WriteTransport([_ack()])
    source = _writable(transport)

    with pytest.raises(ParamError, match="non-nullable column 'symbol'"):
        source.write("equity.bars", [{"symbol": None, "close": 1.0}], symbol="AAA")
    with pytest.raises(ParamError, match="non-nullable column 'symbol'"):
        source.write("equity.bars", [Record(values=(None, 1.0))], symbol="AAA")

    assert transport.writes == []


def _ack() -> TransportResponse:
    """
    Build a write acknowledgement.

    :return: Response echoing an accepted count.
    """
    # 服务端回执的具体形状由供应商决定，库只把它原样放进回执
    return TransportResponse(payload={"accepted": 2})


def _retry() -> RetryPolicy:
    """
    Build a retry strategy that never really sleeps.

    :return: Three attempt strategy with a flat minimal delay.
    """
    # 等待行为已在单测里验证，这里只需要次数
    return RetryPolicy(max_attempts=3, backoff=FAST_BACKOFF, sleep=lambda _: None)


def _writable(transport: _WriteTransport) -> Source:
    """
    Build the upsert source used by most cases.

    :param transport: Transport to inject.
    :return: Configured source.
    """
    # 复用 support 里的声明，保证与见证组合用同一套形状
    return WritableBarsSource(
        transport=transport,
        reader=RecordsReader(BARS_SCHEMA),
        encoder=JsonRows(),
        policies=Policies(retry=_retry()),
    )


def _appendable(transport: _WriteTransport) -> Source:
    """
    Build an append-only source, whose writes are not replay safe.

    :param transport: Transport to inject.
    :return: Configured source.
    """
    # 追加模式是重试开关的唯一反例，必须单独有一个源
    return _AppendBarsSource(
        transport=transport,
        reader=RecordsReader(BARS_SCHEMA),
        encoder=JsonRows(),
        policies=Policies(retry=_retry()),
    )


################################################################################
# Module Classes
################################################################################
class _ReplaceBarsSource(Source):
    """
    Source whose dataset uses REPLACE with a small batch ceiling.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    spec = SourceSpec(id="replaceable", description="Replace mode source.")
    datasets = (
        DatasetSpec(
            name="equity.bars",
            kind=BARS_SPEC.kind,
            output=BARS_SCHEMA,
            params=BARS_SPEC.params,
            write=WriteSpec(mode=WriteMode.REPLACE, max_batch_rows=2),
        ),
    )


class _RenewableAuth:
    """
    Minimal renewable authenticator for testing write-path 401 refresh.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(self) -> None:
        """
        Start with the first token version.
        """
        self._version = 1
        self.refreshes = 0

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def headers(self) -> dict[str, str]:
        """
        Return the current bearer header.

        :return: Authorization header for the active token version.
        """
        return {"Authorization": f"Bearer token-{self._version}"}

    def query(self) -> dict[str, str]:
        """
        Return no query credentials.

        :return: Empty mapping.
        """
        return {}

    def refresh(self) -> bool:
        """
        Advance to a new token version.

        :return: Always ``True``.
        """
        self._version += 1
        self.refreshes += 1
        return True


class _BrokenEncoder:
    """
    Encoder that always fails with a bare runtime error.
    """

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def encode(self, rows: Sequence[Record], spec: DatasetSpec) -> Any:
        """
        Raise an unexpected exception.

        :param rows: Unused rows.
        :param spec: Unused declaration.
        :return: Never returns.
        :raises RuntimeError: Always.
        """
        raise RuntimeError("encoder exploded")


class _AppendBarsSource(Source):
    """
    Source whose dataset only appends, so writes are not idempotent.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    spec = SourceSpec(id="appendable", description="Append only source.")
    datasets = (
        DatasetSpec(
            name="equity.bars",
            kind=BARS_SPEC.kind,
            output=BARS_SCHEMA,
            params=BARS_SPEC.params,
            write=WriteSpec(mode=WriteMode.APPEND, max_batch_rows=2),
        ),
    )


class _HttpWritable(Source):
    """
    Writable source whose locator points at the loopback server.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    spec = SourceSpec(id="http_writable", description="HTTP write source.")
    datasets = (
        DatasetSpec(
            name="equity.bars",
            kind=BARS_SPEC.kind,
            output=BARS_SCHEMA,
            params=BARS_SPEC.params,
            locator="/issues",
            write=WriteSpec(mode=WriteMode.APPEND, max_batch_rows=10, method="POST"),
        ),
    )


class _WriteTransport:
    """
    Transport that plays back write outcomes and records the requests.

    Only writes are exercised here: the read path has its own transports and
    mixing both in one fake would hide which call a failure belongs to.

    :param outcomes: Responses to return or errors to raise, in order.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(self, outcomes: Sequence[Exception | TransportResponse]) -> None:
        """
        Store the script and start with no recorded writes.

        :param outcomes: Responses to return or errors to raise, in order.
        """
        # 最后一个结果会重复，测试因此能表达「失败一次」与「一直失败」
        self._outcomes = tuple(outcomes)
        self._attempts = 0
        self.writes: list[TransportRequest] = []
        self.capabilities = TransportCapabilities(thread_safe=False)

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def send(self, request: TransportRequest) -> TransportResponse:
        """
        Return the next scripted outcome.

        :param request: Write request.
        :return: Scripted acknowledgement.
        :raises Exception: The scripted failure, when the outcome is one.
        """
        # 尝试数单独计数：失败不写 writes，否则重试会停在同一个脚本位置
        outcome = self._outcomes[min(self._attempts, len(self._outcomes) - 1)]
        self._attempts += 1
        if isinstance(outcome, Exception):
            raise outcome
        self.writes.append(request)
        return outcome

    def close(self) -> None:
        """
        Release nothing: the fake holds no resources.
        """
        # 端口要求幂等关闭
        return
