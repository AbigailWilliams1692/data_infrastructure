################################################################################
# @Project: datainfra
# @File Path: examples/05_custom_source.py
# @Description: The pattern for a brand new vendor API: declare a dataset,
#               override plan() to split a range, keep everything else. Runs
#               against a local server, so it works offline.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

"""接入一家新 API：三个文件的工作量，全部写在这里给你看。

运行：python examples/05_custom_source.py

脚本内置一个本地 HTTP 服务模拟供应商（按单日窗口返回数据），因此**无需网络、无需凭据**。
它演示接入新源的固定动作：
1. 声明 `DatasetSpec`：提供什么数据、输出哪些列、接受哪些参数；
2. 复用 `HttpTransport` + `JsonReader`，只写字段映射；
3. 覆写 `plan()`：把「取 3 天」拆成 3 个请求，每步带自己的参数。

关键在于第 3 步：调用方只说 `start=2026-12-01`，不知道被拆成了三次请求。
这就是「新增源不改内核」的具体样子——本文件之外，库里一行都没动。
"""

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import json
import threading
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse
from wsgiref.simple_server import WSGIRequestHandler, make_server

# Local Modules
from datainfra import (
    DatasetSpec,
    Field,
    FieldType,
    Kind,
    ParamSpec,
    Plan,
    Policies,
    Query,
    Schema,
    Source,
    SourceSpec,
    Step,
)
from datainfra.export import to_records
from datainfra.policy import Backoff, RetryPolicy
from datainfra.reader.json import JsonReader
from datainfra.transport.http import HttpTransport

################################################################################
# Module Constants
################################################################################
# 供应商返回的列：时间是字符串，其余是数值
BARS_SCHEMA = Schema(
    fields=(
        Field(name="symbol", type=FieldType.STRING, nullable=False),
        Field(name="ts", type=FieldType.STRING),
        Field(name="close", type=FieldType.FLOAT),
    )
)

# 「一天一次请求」是供应商的限制，写进 plan，调用方不必知道
BARS = DatasetSpec(
    name="vendorx.bars.daily",
    kind=Kind.SERIES,
    output=BARS_SCHEMA,
    locator="/bars",
    params=(
        ParamSpec(name="symbol", type=FieldType.STRING, required=True),
        ParamSpec(name="start", type=FieldType.DATE, required=True),
    ),
    description="Daily bars from the fictional VendorX API.",
)

# 声明列名 → 供应商字段名。这 20% 永远落不进声明式表格，所以留在源里
FIELD_MAP = {"symbol": "symbol", "ts": "time", "close": "c"}

# 演示窗口：从 start 起取 3 天
WINDOW_DAYS = 3


################################################################################
# Module Functions
################################################################################
def serve(
    environ: dict[str, Any], start_response: Callable[..., Any]
) -> Iterable[bytes]:
    """
    模拟供应商：按 start 参数返回这一天的两根 bar。

    :param environ: WSGI 环境。
    :param start_response: WSGI 回调，用于发送状态与头部。
    :return: 响应体分块。
    """
    # 只认 /bars，其余 404，行为与真实接口一致
    if urlparse(environ.get("PATH_INFO", "")).path != "/bars":
        start_response("404 Not Found", [("Content-Length", "0")])
        return [b""]

    query = parse_qs(environ.get("QUERY_STRING", ""))
    day = query.get("start", ["2026-12-01"])[0]
    symbol = query.get("symbol", ["?"])[0]
    payload = json.dumps(
        {
            "day": day,
            "data": {
                "bars": [
                    {"symbol": symbol, "time": f"{day}T10:00:00", "c": 101.5},
                    {"symbol": symbol, "time": f"{day}T16:00:00", "c": 102.25},
                ]
            },
        }
    ).encode("utf-8")
    start_response(
        "200 OK",
        [("Content-Type", "application/json"), ("Content-Length", str(len(payload)))],
    )
    return [payload]


################################################################################
# Module Classes
################################################################################
class _Quiet(WSGIRequestHandler):
    """
    不打印访问日志的请求处理器。
    """

    def log_message(self, format: str, *args: Any) -> None:
        """
        吞掉日志行。

        :param format: 基类给出的格式串。
        :param args: 格式参数。
        """
        # 示例输出里不需要访问日志
        return


class _VendorServer:
    """
    后台线程里的本地供应商服务。
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(self) -> None:
        """
        绑定空闲端口并准备线程。
        """
        # 端口 0 让系统挑一个空闲端口，避免与本地其它服务冲突
        self._server = make_server("127.0.0.1", 0, serve, handler_class=_Quiet)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def start(self) -> "_VendorServer":
        """
        启动服务。

        :return: 自身，便于链式调用。
        """
        # daemon 线程保证脚本退出时不会挂住
        self._thread.start()
        return self

    def stop(self) -> None:
        """
        停止服务并释放端口。
        """
        # shutdown 阻塞到 serve_forever 返回，之后才能安全关闭
        self._server.shutdown()
        self._server.server_close()

    ############################################################################
    # Utility Methods
    ############################################################################
    @property
    def base_url(self) -> str:
        """
        返回根地址。

        :return: 形如 ``http://127.0.0.1:50001``。
        """
        # 端口在绑定时才确定，只能启动后读取
        # server_name 是机器名，走代理时会被拦；绑定地址才是真正可达的那个
        host = str(self._server.server_address[0])
        port = int(self._server.server_address[1])
        return f"http://{host}:{port}"


class VendorXBarsSource(Source):
    """
    某个供应商的行情源。

    只做三件事，其余全部继承：声明数据集、指定解码器、覆写 `plan`。
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    spec = SourceSpec(id="vendorx", description="Fictional bar vendor.")
    datasets = (BARS,)

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(self, base_url: str, *, policies: Policies | None = None) -> None:
        """
        接上 HTTP 传输与 JSON 解码器。

        :param base_url: 供应商根地址。
        :param policies: 重试、配额与凭据，由调用方装配后注入。
        """
        # 解码器要知道行在响应里的哪一层，这是声明式覆盖不到的部分
        super().__init__(
            transport=HttpTransport(base_url, timeout=10.0),
            reader=JsonReader(records_path="$.data.bars", field_map=FIELD_MAP),
            owns_transport=True,
            policies=policies,
        )

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def plan(self, query: Query, spec: DatasetSpec) -> Plan:
        """
        把「取 3 天」拆成 3 个请求。

        :param query: 已校验的查询。
        :param spec: 目标数据集的声明。
        :return: 三个步骤，每步带自己的起始日。
        """
        # 每步用 params 覆盖查询参数：第 2、3 步的 start 因此不同
        start: date = query.params["start"]
        days = [start + timedelta(days=offset) for offset in range(WINDOW_DAYS)]
        return Plan(
            steps=tuple(
                Step(index=index, params={"start": day})
                for index, day in enumerate(days)
            )
        )


def main() -> None:
    """
    起本地供应商，取三天数据，打印结果与出处。
    """
    server = _VendorServer().start()
    try:
        # 策略是装配出来的，源本身完全不知道重试的存在
        policies = Policies(
            retry=RetryPolicy(max_attempts=2, backoff=Backoff(base=0.2, max_delay=1.0))
        )
        source = VendorXBarsSource(server.base_url, policies=policies)

        # 调用方只说「从哪天开始」，分页与拆窗对它不可见
        batch = source.fetch(
            "vendorx.bars.daily", symbol="AAPL", start=date(2026, 12, 1)
        )

        requests = batch.provenance.physical_requests
        print(f"3 天数据 -> {batch.row_count} 行，{requests} 次请求")
        for row in to_records(batch):
            print(f"  {row['ts']}  {row['symbol']}  {row['close']}")

        print("\n注意：源码里没有一行计算日期窗口以外的请求逻辑——")
        print("      切窗在 plan()，发送、重试、观测都在内核。")
    finally:
        server.stop()


if __name__ == "__main__":
    main()
