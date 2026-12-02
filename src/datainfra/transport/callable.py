################################################################################
# @Project: datainfra
# @File Path: src/datainfra/transport/callable.py
# @Description: Transport backed by a user supplied function, for
#               tests and for wrapping exotic protocols in-place.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-01
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from collections.abc import Callable

# Local Modules
from datainfra.contract.ports import (
    TransportCapabilities,
    TransportRequest,
    TransportResponse,
)


################################################################################
# Module Classes
################################################################################
class CallableTransport:
    """
    Delegate requests to a plain function.

    Useful when a caller already has a way to fetch bytes and only wants the
    pipeline around it. It is not thread safe, because the supplied function
    makes no such promise.

    :param handler: Function turning a request into a response.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    capabilities = TransportCapabilities(thread_safe=False)

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self, handler: Callable[[TransportRequest], TransportResponse]
    ) -> None:
        """
        Store the handler.

        :param handler: Function turning a request into a response.
        """
        # 只保存调用目标，不提前调用，构造期不产生副作用
        self._handler = handler
        self._closed = False

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def send(self, request: TransportRequest) -> TransportResponse:
        """
        Delegate one request to the handler.

        :param request: Request to perform.
        :return: Response produced by the handler.
        """
        # 异常原样向上抛，由内核统一收敛为 TransportError
        return self._handler(request)

    def close(self) -> None:
        """
        Mark the transport as closed.
        """
        # 没有真实资源，只记录状态，保证 close 幂等可观测
        self._closed = True

    ############################################################################
    # Utility Methods
    ############################################################################
    @property
    def is_closed(self) -> bool:
        """
        Tell whether the transport was closed.

        :return: ``True`` after :meth:`close` was called.
        """
        # 供测试断言所有权与生命周期
        return self._closed
