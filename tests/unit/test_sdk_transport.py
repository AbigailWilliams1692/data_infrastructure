################################################################################
# @Project: datainfra
# @File Path: tests/unit/test_sdk_transport.py
# @Description: Unit tests for the third party SDK adapter: one call, an
#               optional blocking wait, and an honest error mapping.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-16
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from typing import Any

# Third-Party Libraries
import pytest

# Local Modules
from datainfra import (
    AuthError,
    Cursor,
    TransportCapabilities,
    TransportError,
    TransportRequest,
    TransportResponse,
)
from datainfra.transport import SdkTransport
from datainfra.transport.sdk import sdk_payload

################################################################################
# Module Constants
################################################################################
# 默认声明：不并发、自带重试与超时，这是多数厂商 SDK 的实际情况
SDK_CAPS = TransportCapabilities(thread_safe=False, owns_retry=True, owns_timeout=True)


################################################################################
# Module Functions
################################################################################
def test_sdk_transport_returns_the_sdk_payload() -> None:
    """
    Verify the transport wraps whatever the SDK returned.
    """
    # 适配器只做搬运，不理解载荷含义
    transport = SdkTransport(lambda request: {"rows": [1, 2]}, capabilities=SDK_CAPS)

    response = transport.send(TransportRequest(dataset="d"))

    assert response.payload == {"rows": [1, 2]}


def test_sdk_transport_passes_through_transport_response_with_cursor() -> None:
    """
    Verify an SDK callback returning :class:`TransportResponse` preserves cursor.
    """
    # 允许 SDK 适配器直接返回 TransportResponse，从而自然接入游标分页
    page = TransportResponse(payload={"rows": [1]}, cursor=Cursor(token="next-1"))
    transport = SdkTransport(lambda request: page, capabilities=SDK_CAPS)

    response = transport.send(TransportRequest(dataset="d"))

    assert response == page
    assert response.cursor == Cursor(token="next-1")


def test_sdk_transport_waits_through_finish() -> None:
    """
    Verify a pending operation is resolved before returning.
    """
    # 长任务在同步内核眼里就是一次慢请求，等待放在适配器里最省事
    pending = {"done": False}

    def invoke(request: TransportRequest) -> dict[str, Any]:
        pending["done"] = True
        return {"state": "pending"}

    def finish(raw: Any) -> Any:
        assert raw == {"state": "pending"}
        return {"state": "done", "rows": []}

    transport = SdkTransport(invoke, capabilities=SDK_CAPS, finish=finish)

    assert transport.send(TransportRequest(dataset="d")).payload["state"] == "done"
    assert pending["done"] is True


def test_sdk_transport_uses_the_supplied_error_map() -> None:
    """
    Verify a vendor error is translated into a library error.
    """

    # 只有供应商自己知道哪个错误码该重试，映射表由调用方提供
    def translate(error: Exception) -> AuthError:
        return AuthError(f"vendor said no: {error}")

    def invoke(request: TransportRequest) -> Any:
        raise RuntimeError("403")

    transport = SdkTransport(invoke, capabilities=SDK_CAPS, translate=translate)

    with pytest.raises(AuthError):
        transport.send(TransportRequest(dataset="d"))


def test_sdk_transport_defaults_to_non_retryable() -> None:
    """
    Verify an unmapped failure is not retried.
    """

    # 未知错误重试只会放大问题；要重试就得先给出映射表
    def invoke(request: TransportRequest) -> Any:
        raise RuntimeError("boom")

    transport = SdkTransport(invoke, capabilities=SDK_CAPS)

    with pytest.raises(TransportError) as caught:
        transport.send(TransportRequest(dataset="d"))

    assert caught.value.retryable is False
    assert caught.value.dataset == "d"


def test_sdk_transport_keeps_library_errors_untouched() -> None:
    """
    Verify an error already in the library tree is not wrapped again.
    """

    # 二次包装会把原始 stage 与 retryable 丢掉，排障时反而更糊涂
    def invoke(request: TransportRequest) -> Any:
        raise AuthError("already ours")

    transport = SdkTransport(invoke, capabilities=SDK_CAPS)

    with pytest.raises(AuthError):
        transport.send(TransportRequest(dataset="d"))


def test_sdk_transport_exposes_the_declared_capabilities() -> None:
    """
    Verify the kernel can read the SDK's retry ownership.
    """
    # 内核据此决定是否叠加退避，声明必须原样透出
    transport = SdkTransport(lambda request: {}, capabilities=SDK_CAPS)

    assert transport.capabilities.owns_retry is True
    assert transport.capabilities.thread_safe is False


def test_sdk_payload_accepts_a_model_object() -> None:
    """
    Verify a model with ``model_dump`` becomes a mapping.
    """
    # 主流 SDK 返回模型对象，序列化方法各有各的名字
    assert sdk_payload(_Model({"a": 1})) == {"a": 1}
    assert sdk_payload({"b": 2}) == {"b": 2}


def test_sdk_payload_rejects_an_opaque_object() -> None:
    """
    Verify an object with no mapping representation is refused loudly.
    """
    # 拿不到映射就说明适配层写错了，静默返回空表会让下游以为没有数据
    with pytest.raises(TransportError):
        sdk_payload(object())


################################################################################
# Module Classes
################################################################################
class _Model:
    """
    Minimal stand in for a vendor SDK model object.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(self, payload: dict[str, Any]) -> None:
        """
        Store the payload the model should dump.

        :param payload: Mapping returned by ``model_dump``.
        """
        # 只保留需要被 dump 的内容
        self._payload = payload

    ############################################################################
    # Utility Methods
    ############################################################################
    def model_dump(self) -> dict[str, Any]:
        """
        Return the stored payload.

        :return: The mapping this model stands for.
        """
        # 名字与 pydantic v2 一致，便于验证适配分支
        return self._payload
