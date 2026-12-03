################################################################################
# @Project: datainfra
# @File Path: examples/07_vendor_source/acme/transport.py
# @Description: The one protocol quirk of this vendor, absorbed in a transport:
#               Acme hands the next page token in the response body, while the
#               pipeline expects it on the response cursor.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

"""把 Acme 的翻页怪癖收进传输：正文里的 token → 端口上的游标。

为什么不是写一个 `AcmeSource` 子类？因为这件事与「源」无关——它只关乎
「响应长什么样、下一页怎么请求」。传输层正是为此存在的：

- 读了响应的人只有传输，所以只有它能把正文里的 token 变成 `Cursor`；
- 下一页要带上 `?cursor=...`，也只有传输能在组装请求时补这个参数；
- 内核因此不需要知道 Acme 的存在，`plan(follow_cursor=True)` 照旧工作。

这就是「端口窄、适配器厚」的具体样子：新增一家怪供应商，不动内核一行。
"""

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import json
from collections.abc import Mapping
from dataclasses import replace
from typing import Any, Final

# Local Modules
from datainfra import Cursor, TransportCapabilities, TransportRequest, TransportResponse
from datainfra.contract.ports import Transport

################################################################################
# Module Constants
################################################################################
# 供应商的约定：正文里的下一页 token 与请求里的游标参数名
NEXT_TOKEN_KEY: Final[str] = "next_cursor"
CURSOR_PARAM: Final[str] = "cursor"


################################################################################
# Module Classes
################################################################################
class AcmeTransport:
    """
    Wrap any transport and translate Acme's body cursor into a port cursor.

    The wrapper is deliberately transport-agnostic: it takes an inner port and
    decorates it, so the same code works over HTTP, over a recorded fake, or
    over a vendor SDK. That is also what makes it testable without a network.

    :param inner: Transport that actually moves the bytes.
    :param cursor_param: Query parameter Acme expects on the next request.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    # 只是转调，不持有可变状态；重试归属由内层决定，内核照旧看内层声明
    capabilities = TransportCapabilities()

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(self, inner: Transport, *, cursor_param: str = CURSOR_PARAM) -> None:
        """
        Store the inner transport and the parameter name.

        :param inner: Transport that actually moves the bytes.
        :param cursor_param: Query parameter Acme expects on the next request.
        """
        self._inner = inner
        self._cursor_param = cursor_param

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def send(self, request: TransportRequest) -> TransportResponse:
        """
        Send one request, adding the page token and lifting the next one.

        :param request: Request from the kernel.
        :return: Response whose cursor is the token Acme put in the body.
        """
        # 游标里的 token 只在传输内部有意义：进查询串，内核不需要知道参数名
        actual = request
        if request.cursor is not None and request.cursor.token is not None:
            params = dict(request.params)
            params[self._cursor_param] = request.cursor.token
            # 参数化之后必须清掉游标：token 已经被翻译成查询参数，
            # 再往下传会让内层传输看到一个它无法表达的位置
            actual = replace(request, params=params, cursor=None)

        response = self._inner.send(actual)
        return replace(response, cursor=self._next_cursor(response.payload))

    def close(self) -> None:
        """
        Close the inner transport, which owns the actual resources.
        """
        # 所有权向下传递，外层只是装饰器
        self._inner.close()

    ############################################################################
    # Helper Methods
    ############################################################################
    def _next_cursor(self, payload: Any) -> Cursor | None:
        """
        Read the next page token out of the response body.

        :param payload: Raw response payload, text for HTTP.
        :return: Token cursor, or ``None`` when this was the last page.
        """
        # 解析失败不抛错：解码阶段会给出更好的错误，这里只负责翻页
        if not isinstance(payload, str):
            return None
        try:
            decoded = json.loads(payload)
        except json.JSONDecodeError:
            return None

        # 只认字符串且非空的 token：空串意味着「没有下一页」
        if not isinstance(decoded, Mapping):
            return None
        token = decoded.get(NEXT_TOKEN_KEY)
        if not isinstance(token, str) or not token:
            return None
        return Cursor(token=token)
