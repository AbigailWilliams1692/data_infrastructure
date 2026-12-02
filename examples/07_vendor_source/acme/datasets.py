################################################################################
# @Project: datainfra
# @File Path: examples/07_vendor_source/acme/datasets.py
# @Description: Declarations for the Acme market data API: the schema, the
#               endpoint and the parameters. This is the only file you must
#               write for a JSON-over-HTTP vendor.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

"""Acme 行情的声明：一份 schema、一份数据集、一份字段映射。

这个文件不含任何逻辑。它回答三个问题：
1. 数据长什么样（`Schema`）；
2. 从哪儿取（`locator`，路径模板）；
3. 调用方能传什么（`params`）。

把它当成「给这个供应商写的数据字典」，而不是「适配代码」。
"""

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from typing import Final

# Local Modules
from datainfra import DatasetSpec, Field, FieldType, Kind, ParamSpec, Schema

################################################################################
# Module Constants
################################################################################
# 供应商的根地址：只在装配时用一次，不写进任何请求逻辑
BASE_URL: Final[str] = "https://api.acme.example"

# 声明侧用完整的英文名，工程里读起来不需要查文档
BARS_SCHEMA: Final[Schema] = Schema(
    fields=(
        Field(name="symbol", type=FieldType.STRING, nullable=False),
        Field(name="ts", type=FieldType.DATETIME, nullable=False),
        Field(name="open", type=FieldType.FLOAT),
        Field(name="high", type=FieldType.FLOAT),
        Field(name="low", type=FieldType.FLOAT),
        Field(name="close", type=FieldType.FLOAT),
        Field(name="volume", type=FieldType.INTEGER),
    )
)

# 声明名 → 供应商的短字段名。映射写在这里，解码器就是通用实现
FIELD_MAP: Final[dict[str, str]] = {
    "symbol": "s",
    "ts": "t",
    "open": "o",
    "high": "h",
    "low": "l",
    "close": "c",
    "volume": "v",
}

# 记录数组在响应里的位置：Acme 把行放在 {"data": [...]} 下。
# 点路径必须以 $ 开头，$ 表示整个文档，避免与真正的键名混淆
RECORDS_PATH: Final[str] = "$.data"

# 一个数据集 = 一个端点 + 一套参数。路径占位符名必须与参数名一致
BARS: Final[DatasetSpec] = DatasetSpec(
    name="acme.bars",
    kind=Kind.SERIES,
    output=BARS_SCHEMA,
    locator="/v1/bars/{symbol}",
    params=(
        ParamSpec(name="symbol", type=FieldType.STRING, required=True),
        ParamSpec(name="start", type=FieldType.DATE),
        ParamSpec(name="end", type=FieldType.DATE),
    ),
    description="Intraday bars for one symbol.",
)
