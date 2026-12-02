################################################################################
# @Project: datainfra
# @File Path: examples/07_vendor_source/run.py
# @Description: Run the vendor package against a recorded double page, so the
#               whole structure is exercised without a network or a key.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

"""新增一家 REST 供应商：完整可跑的样子。

运行：python examples/07_vendor_source/run.py

它不联网：用一个「录好的两页响应」替换真正的 HTTP，其余全是生产代码——
真实的传输包装、真实的声明、真实的策略装配、真实的翻页循环。

看完这个文件就能回答三个问题：
1. 新源放哪（本项目，不进 datainfra 仓库）；
2. 要几个文件（声明 + 装配，加协议怪癖的传输）；
3. 怎么验（换掉最内层传输，其余不动）。
"""

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import json
import sys
from datetime import date
from pathlib import Path

# 让脚本直接运行时也能 import 同目录的 acme 包
sys.path.insert(0, str(Path(__file__).parent))

# Local Modules
from acme import build_acme

from datainfra import TransportRequest, TransportResponse
from datainfra.export import to_frame
from datainfra.transport import CallableTransport

################################################################################
# Module Constants
################################################################################
# 两页响应：第一页带 next_cursor，第二页没有了。字段名用供应商的短名
PAGE_ONE = {
    "data": [
        {
            "s": "AAPL",
            "t": "2026-12-01T09:30:00+00:00",
            "o": 231.1,
            "h": 231.6,
            "l": 230.9,
            "c": 231.4,
            "v": 12000,
        },
        {
            "s": "AAPL",
            "t": "2026-12-01T09:31:00+00:00",
            "o": 231.4,
            "h": 231.9,
            "l": 231.2,
            "c": 231.8,
            "v": 9800,
        },
    ],
    "next_cursor": "page-2",
}

PAGE_TWO = {
    "data": [
        {
            "s": "AAPL",
            "t": "2026-12-01T09:32:00+00:00",
            "o": 231.8,
            "h": 232.0,
            "l": 231.5,
            "c": 231.6,
            "v": 7600,
        },
    ],
    "next_cursor": None,
}


################################################################################
# Module Functions
################################################################################
def recorded_vendor() -> CallableTransport:
    """
    造一个「录好的供应商」：按游标参数决定返回第几页。

    :return: 可注入的传输。
    """
    # 记录每次请求，最后打印出来证明游标确实被带到了第二页
    seen: list[TransportRequest] = []

    def handler(request: TransportRequest) -> TransportResponse:
        # 游标参数由 AcmeTransport 补上，这里只判断在第几页
        seen.append(request)
        page = PAGE_TWO if request.params.get("cursor") == "page-2" else PAGE_ONE
        return TransportResponse(payload=json.dumps(page))

    transport = CallableTransport(handler)
    # 把记录贴在对象上，仅用于示例打印
    transport.seen = seen  # type: ignore[attr-defined]
    return transport


def main() -> None:
    """
    取两页数据并打印结果。
    """
    transport = recorded_vendor()
    source = build_acme(inner=transport, api_key=None)

    # 调用方只给业务参数：翻页、字段映射、类型转换都不出现。
    # 日期参数按声明类型校验，字符串会被拒——宁可早报错，也不让 "2026-13-45" 发到线上
    batch = source.fetch("acme.bars", symbol="AAPL", start=date(2026, 12, 1))

    print(f"rows={batch.row_count} requests={batch.provenance.physical_requests}")
    print(f"dataset={batch.provenance.dataset} params={batch.provenance.params}")

    frame = to_frame(batch)
    print("\n", frame.to_string(index=False), sep="")

    seen = getattr(transport, "seen", [])
    cursor_used = seen[-1].params.get("cursor")
    print(f"\n共发出 {len(seen)} 次请求，第二次带的游标参数: {cursor_used}")
    assert len(seen) == 2, "两页应当正好两次请求"
    assert "cursor" not in seen[0].params, "第一页不该带游标"


if __name__ == "__main__":
    main()
