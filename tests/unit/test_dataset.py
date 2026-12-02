################################################################################
# @Project: datainfra
# @File Path: tests/unit/test_dataset.py
# @Description: Declaration rules: kinds, parameter coercion, dataset
#               naming and source identity.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-01
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from datetime import UTC, date, datetime

# Third-Party Libraries
import pytest

# Local Modules
from datainfra import (
    DatasetSpec,
    Field,
    FieldType,
    Kind,
    ParamError,
    ParamSpec,
    Schema,
    SourceSpec,
    SpecError,
)

################################################################################
# Module Constants
################################################################################
CLOSE_SCHEMA: Schema = Schema(fields=(Field(name="close", type=FieldType.FLOAT),))


################################################################################
# Module Functions
################################################################################
def test_kind_covers_the_five_shapes() -> None:
    """
    Verify the kind taxonomy stays at five values.
    """
    # 枚举一次列全，后续新增 kind 才算破坏性变更（ADR-0004）
    assert {kind.value for kind in Kind} == {
        "snapshot",
        "series",
        "table",
        "document",
        "point_series",
    }


def test_required_parameter_rejects_none() -> None:
    """
    Verify a required parameter cannot carry ``None``.
    """
    # 必填参数的 None 等同于缺失，必须在 coercion 阶段拦住
    parameter = ParamSpec(name="symbol", type=FieldType.STRING, required=True)

    with pytest.raises(ParamError):
        parameter.coerce(None)


def test_optional_parameter_defaults_to_none() -> None:
    """
    Verify an optional parameter accepts ``None``.
    """
    # 可选参数缺省即 None，下游不必区分「缺失」与「显式为空」
    parameter = ParamSpec(name="limit", type=FieldType.INTEGER)

    assert parameter.coerce(None) is None


def test_integer_parameter_rejects_boolean() -> None:
    """
    Verify ``bool`` is not accepted where an integer is declared.
    """
    # bool 是 int 的子类，不排除就会把 True 当成 1
    parameter = ParamSpec(name="limit", type=FieldType.INTEGER)

    with pytest.raises(ParamError):
        parameter.coerce(True)


def test_float_parameter_accepts_integer() -> None:
    """
    Verify an integer is promoted when a float is declared.
    """
    # 1 与 1.0 在语义上是同一个价格，不带隐式损失
    parameter = ParamSpec(name="threshold", type=FieldType.FLOAT)

    assert parameter.coerce(1) == 1.0


def test_datetime_parameter_requires_timezone() -> None:
    """
    Verify a naive datetime is refused.
    """
    # 无时区时间在跨源比较时必然出错，构造期就拒绝
    parameter = ParamSpec(name="since", type=FieldType.DATETIME)

    with pytest.raises(ParamError):
        parameter.coerce(datetime(2026, 1, 1))  # noqa: DTZ001

    aware = datetime(2026, 1, 1, tzinfo=UTC)
    assert parameter.coerce(aware) == aware


def test_date_parameter_rejects_datetime() -> None:
    """
    Verify a datetime is not silently truncated to a date.
    """
    # datetime 是 date 的子类，不排除会把时间部分悄悄丢掉
    parameter = ParamSpec(name="day", type=FieldType.DATE)

    with pytest.raises(ParamError):
        parameter.coerce(datetime(2026, 1, 1, tzinfo=UTC))

    assert parameter.coerce(date(2026, 1, 1)) == date(2026, 1, 1)


def test_dataset_name_must_be_dotted_lowercase() -> None:
    """
    Verify malformed dataset names are refused.
    """
    # 名字会变成将来的 MCP 工具名，大小写与空格都不合法
    for name in ("Equity.Bars", "equity bars", "_equity", "equity."):
        with pytest.raises(SpecError):
            DatasetSpec(name=name, kind=Kind.SERIES, output=CLOSE_SCHEMA)


def test_dataset_rejects_duplicate_parameters() -> None:
    """
    Verify duplicate parameter names are refused.
    """
    # 重复参数会让校验结果取决于遍历顺序
    with pytest.raises(SpecError):
        DatasetSpec(
            name="equity.bars",
            kind=Kind.SERIES,
            output=CLOSE_SCHEMA,
            params=(
                ParamSpec(name="symbol", type=FieldType.STRING),
                ParamSpec(name="symbol", type=FieldType.STRING),
            ),
        )


def test_validate_params_rejects_unknown_keys() -> None:
    """
    Verify unknown parameters fail instead of being dropped.
    """
    # 静默丢弃参数会让调用方以为筛选生效了
    spec = _spec()

    with pytest.raises(ParamError) as captured:
        spec.validate_params({"symbol": "AAA", "volume": 1})

    assert "volume" in str(captured.value)


def test_validate_params_fills_optional_with_none() -> None:
    """
    Verify optional parameters are present after validation.
    """
    # 固定键集合让下游取值不必判断键是否存在
    result = _spec().validate_params({"symbol": "AAA"})

    assert result == {"symbol": "AAA", "limit": None}


def test_validate_params_coerces_values() -> None:
    """
    Verify declared types are applied during validation.
    """
    # 校验的同时完成类型收敛，Query 里就只剩正确的类型
    result = _spec().validate_params({"symbol": "AAA", "limit": 5})

    assert result == {"symbol": "AAA", "limit": 5}


def test_dataset_lookup_returns_declaration() -> None:
    """
    Verify parameter lookup by name.
    """
    # 目录导出与工具描述都靠这个方法取声明
    spec = _spec()

    assert spec.param("symbol") is not None
    assert spec.param("volume") is None


def test_source_id_must_be_flat_lowercase() -> None:
    """
    Verify malformed source ids are refused.
    """
    # 源 id 会进指标标签与错误消息
    for bad in ("Vendor-X", "vendor x", "_vendor", ""):
        with pytest.raises(SpecError):
            SourceSpec(id=bad)


def test_source_timeout_must_be_positive() -> None:
    """
    Verify a non-positive timeout is refused.
    """
    # 0 秒超时会让每个请求立刻失败，属于配置错误
    with pytest.raises(SpecError):
        SourceSpec(id="vendor", default_timeout=0)


def _spec() -> DatasetSpec:
    """
    Build the dataset declaration used by several cases.

    :return: Dataset spec with one required and one optional parameter.
    """
    # 共用声明，避免每个用例重复构造
    return DatasetSpec(
        name="equity.bars",
        kind=Kind.SERIES,
        output=CLOSE_SCHEMA,
        params=(
            ParamSpec(name="symbol", type=FieldType.STRING, required=True),
            ParamSpec(name="limit", type=FieldType.INTEGER),
        ),
    )
