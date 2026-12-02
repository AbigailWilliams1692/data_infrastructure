################################################################################
# @Project: datainfra
# @File Path: src/datainfra/export/frame.py
# @Description: Table export: turn a batch into records or a DataFrame without
#               making pandas a hard dependency.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from collections.abc import Sequence
from typing import Any

# Local Modules
from datainfra.contract.errors import ExportError
from datainfra.contract.records import RecordBatch


################################################################################
# Module Functions
################################################################################
def to_records(batch: RecordBatch) -> list[dict[str, Any]]:
    """
    Turn a batch into a list of column-keyed mappings.

    The dependency free export: enough for CSV, JSON, or handing rows to a
    template, and it never fails because an optional package is missing.

    :param batch: Batch to convert.
    :return: One mapping per row, keyed by column name.
    """
    # 列名来自 schema，记录只持有位置化的值
    return [row.as_dict(batch.schema) for row in batch.rows]


def to_frame(batch: RecordBatch) -> Any:
    """
    Turn a batch into a pandas DataFrame.

    :param batch: Batch to convert.
    :return: DataFrame with one column per declared field.
    :raises ExportError: If pandas is not installed.
    """
    # 延迟导入：extras 的意义就在于不装 pandas 也能用库
    pandas = _pandas()

    # 直接构造：行已按声明顺序排好，不需要再按列重排
    return pandas.DataFrame(
        [list(row.values) for row in batch.rows],
        columns=list(batch.schema.column_names),
    )


def frames(batches: Sequence[RecordBatch]) -> Any:
    """
    Concatenate several batches into one DataFrame.

    Streaming callers get one batch per page; analysis usually wants the whole
    set. Doing the concatenation here keeps pandas optional and the call site
    short.

    :param batches: Batches to combine, in order.
    :return: DataFrame with every row, empty when no batches were given.
    :raises ExportError: If pandas is not installed.
    """
    # 先取到模块再分支：空输入与正常输入走同一条导入路径
    pandas = _pandas()
    if not batches:
        # 空结果是合法结果（例如休市日），返回空表而不是报错
        return pandas.DataFrame()
    return pandas.concat([to_frame(batch) for batch in batches], ignore_index=True)


def _pandas() -> Any:
    """
    Import pandas or explain which extra installs it.

    :return: The pandas module.
    :raises ExportError: If pandas is not installed.
    """
    # 把 ImportError 翻成结构化错误：调用方不该靠捕获第三方异常来判断
    try:
        import pandas  # type: ignore[import-untyped]
    except ImportError as error:
        raise ExportError(
            "pandas is required for frame export; install datainfra[pandas]"
        ) from error
    return pandas
