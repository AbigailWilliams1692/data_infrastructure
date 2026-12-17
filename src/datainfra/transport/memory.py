################################################################################
# @Project: datainfra
# @File Path: src/datainfra/transport/memory.py
# @Description: In-memory transport for tests: serves scripted
#               responses, injects faults and counts calls.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-17
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from collections.abc import Mapping, Sequence

# Local Modules
from datainfra.contract.errors import TransportError
from datainfra.contract.ports import (
    TransportCapabilities,
    TransportRequest,
    TransportResponse,
)


################################################################################
# Module Classes
################################################################################
class MemoryTransport:
    """
    Serve pre-built responses instead of touching the network.

    This is the transport contract tests use: it counts requests so the kernel
    can be checked for over-fetching, and it raises scripted failures so error
    paths are exercised without monkeypatching.

    :param pages: Responses indexed by request step.
    :param faults: Step index mapped to the exception that step should raise.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    capabilities = TransportCapabilities()

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self,
        pages: Sequence[TransportResponse],
        *,
        faults: Mapping[int, Exception] | None = None,
    ) -> None:
        """
        Store the scripted pages and faults.

        :param pages: Responses indexed by request step.
        :param faults: Step index mapped to the exception that step should raise.
        """
        # 页面与故障都在构造时固定，测试用例因此完全确定
        self._pages = tuple(pages)
        self._faults = dict(faults or {})
        self._requests = 0
        self._close_calls = 0
        self._received: list[TransportRequest] = []
        self._writes: list[TransportRequest] = []

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def send(self, request: TransportRequest) -> TransportResponse:
        """
        Return the scripted response for a step, or acknowledge a write.

        :param request: Request to serve.
        :return: Scripted response, or an acknowledgement for a write.
        :raises TransportError: If the step is scripted to fail, or the step
            exceeds the number of supplied pages.
        """
        # 计数必须在任何分支之前：失败的重试也会消耗一次物理请求
        self._requests += 1
        self._received.append(request)
        fault = self._faults.get(request.step)
        if fault is not None:
            raise fault
        # 仅按写模式区分写请求：GraphQL 等 POST 读请求也携带 body 但 mode 为空
        if request.mode:
            return self._accept(request)
        if request.step >= len(self._pages):
            raise TransportError(
                f"no scripted page for step {request.step}",
                dataset=request.dataset,
            )
        return self._pages[request.step]

    def close(self) -> None:
        """
        Record the close call; nothing is actually held.
        """
        # 计数而不是直接返回，让所有权相关的断言可以验证
        self._close_calls += 1

    ############################################################################
    # Utility Methods
    ############################################################################
    @property
    def request_count(self) -> int:
        """
        Return the number of requests served or attempted.

        :return: Request count, including failed attempts.
        """
        # 物理请求数是检验「逻辑请求与物理请求分离」的唯一依据
        return self._requests

    @property
    def requests(self) -> tuple[TransportRequest, ...]:
        """
        Return every request received, in order, including failed attempts.

        :return: Recorded requests.
        """
        # 装饰器传输（如 GraphQL）的离线单测需要检查实际发出的请求体与参数
        return tuple(self._received)

    @property
    def writes(self) -> tuple[TransportRequest, ...]:
        """
        Return the write requests received, in order.

        :return: Requests whose write mode was set.
        """
        # 写路径的断言靠它：发了几个批次、每批带了哪些行
        return tuple(self._writes)

    @property
    def close_count(self) -> int:
        """
        Return the number of close calls received.

        :return: Close call count.
        """
        # 用于断言注入的传输不归 Source 关闭
        return self._close_calls

    ############################################################################
    # Helper Methods
    ############################################################################
    def _accept(self, request: TransportRequest) -> TransportResponse:
        """
        Record a write request and acknowledge it.

        :param request: Request carrying the encoded payload.
        :return: Acknowledgement echoing how many rows arrived.
        """
        # 记录后回一个与实际行数一致的回执，避免测试依赖魔法数字
        self._writes.append(request)
        body = request.body
        if isinstance(body, Mapping):
            rows = body.get("rows", [])
        else:
            rows = body if isinstance(body, list) else []
        return TransportResponse(payload={"accepted": len(rows)})
