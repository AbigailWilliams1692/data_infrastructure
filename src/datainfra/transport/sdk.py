################################################################################
# @Project: datainfra
# @File Path: src/datainfra/transport/sdk.py
# @Description: Adapter that turns a third party client into a transport, so
#               the pipeline keeps owning retries, quotas and accounting.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-16
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from collections.abc import Callable, Mapping
from typing import Any

# Local Modules
from datainfra.contract.errors import DataInfraError, TransportError
from datainfra.contract.ports import (
    TransportCapabilities,
    TransportRequest,
    TransportResponse,
)


################################################################################
# Module Classes
################################################################################
class SdkTransport:
    """
    Wrap a vendor client so it speaks the transport port.

    Three adapters, and no more: call the SDK, optionally finish a long running
    operation, optionally translate the SDK's exception into this library's
    error tree. Everything else — retries, quotas, provenance — stays in the
    pipeline, which is the only way its numbers remain true (ADR-0012).

    ``capabilities`` is required because the two facts the kernel must know
    cannot be guessed: whether the SDK already retries, and whether it enforces
    its own timeout. Declaring ``owns_retry=True`` stops the kernel adding a
    second backoff; declaring ``owns_timeout=True`` says our timeout budget does
    not apply.

    :param invoke: Callable performing one request through the SDK.
    :param capabilities: What the SDK does on its own.
    :param finish: Callable resolving a pending operation into a payload, used
        as the blocking wait for long running operations.
    :param translate: Callable mapping an SDK exception into a library error.
    :raises DataInfraError: From ``send`` when the SDK raises.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self,
        invoke: Callable[[TransportRequest], Any],
        *,
        capabilities: TransportCapabilities,
        finish: Callable[[Any], Any] | None = None,
        translate: Callable[[Exception], DataInfraError] | None = None,
    ) -> None:
        """
        Store the adapters; no SDK call happens here.

        :param invoke: Callable performing one request through the SDK.
        :param capabilities: What the SDK does on its own.
        :param finish: Callable resolving a pending operation into a payload.
        :param translate: Callable mapping an SDK exception into a library error.
        """
        # 只保存适配器，构造期不触发任何 SDK 调用
        self.capabilities = capabilities
        self._invoke = invoke
        self._finish = finish
        self._translate = translate

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def send(self, request: TransportRequest) -> TransportResponse:
        """
        Perform one request through the SDK.

        :param request: Request to perform; the body carries any write payload.
        :return: Response wrapping whatever the SDK produced.
        :raises DataInfraError: The translated SDK failure.
        """
        try:
            raw = self._invoke(request)
            # 长任务在这里阻塞等待：同步内核眼里它只是一次慢请求
            if self._finish is not None:
                raw = self._finish(raw)
        except DataInfraError:
            # 适配器已经给出本库错误，原样上抛，避免被再包一层
            raise
        except Exception as error:
            raise self._translate_error(error, request) from error

        # 若适配器已直接返回 TransportResponse（如携带游标），原样透传以支持 SDK 分页
        if isinstance(raw, TransportResponse):
            return raw
        return TransportResponse(payload=raw)

    def close(self) -> None:
        """
        Release nothing: the SDK client belongs to the caller.
        """
        # 所有权在调用方，关闭它会破坏调用方手里的实例
        return

    ############################################################################
    # Helper Methods
    ############################################################################
    def _translate_error(
        self, error: Exception, request: TransportRequest
    ) -> DataInfraError:
        """
        Map an SDK exception into the library error tree.

        :param error: Exception raised by the SDK.
        :param request: Request that failed.
        :return: Library error to raise instead.
        """
        # 有映射表就用映射表：只有供应商自己知道哪个错误码该重试
        if self._translate is not None:
            return self._translate(error)

        # 没有映射表时保守处理：不重试。未知错误重试只会放大问题
        message = f"sdk call failed for {request.dataset!r}: {error}"
        return TransportError(message, dataset=request.dataset, retryable=False)


def sdk_payload(value: Any) -> Mapping[str, Any]:
    """
    Return an SDK object as a mapping when it exposes one.

    Vendor SDKs commonly return model objects with ``model_dump`` or
    ``to_dict``. This helper keeps that adaptation out of the transport, so the
    caller decides how a model becomes data.

    :param value: Object returned by the SDK.
    :return: Mapping view of the object.
    :raises TransportError: If the object offers no mapping representation.
    """
    # 两种常见的模型序列化方法，按顺序尝试即可覆盖多数 SDK
    for name in ("model_dump", "to_dict"):
        method = getattr(value, name, None)
        if callable(method):
            dumped = method()
            if isinstance(dumped, Mapping):
                return dumped
    if isinstance(value, Mapping):
        return value
    raise TransportError(
        f"sdk returned {type(value).__name__}, expected a mapping or a model"
    )
