################################################################################
# @Project: datainfra
# @File Path: tests/unit/test_errors.py
# @Description: Contract tests for the error tree: stage, context and
#               serialization shape.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-01
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries

# Third-Party Libraries
import pytest

# Local Modules
from datainfra import (
    AuthError,
    DataInfraError,
    DatasetNotFoundError,
    ErrorStage,
    MissingCredentialError,
    RateLimitError,
    SchemaMismatchError,
    TransportError,
)


################################################################################
# Module Functions
################################################################################
def test_base_error_carries_stage_and_context() -> None:
    """
    Verify the base error exposes stage, context and a stable dict shape.
    """
    # 构造一个带完整上下文的错误，覆盖所有可选字段
    error = DataInfraError("boom", source="github", dataset="issues", attempt=2)

    # 基类默认属于 internal 阶段且不可重试
    assert error.stage is ErrorStage.INTERNAL
    assert error.retryable is False

    # 文本形态必须能直接定位问题，不需要再解析属性
    rendered = str(error)
    assert "boom" in rendered
    assert "dataset=issues" in rendered
    assert "source=github" in rendered
    assert "stage=internal" in rendered
    assert "attempt=2" in rendered


def test_to_dict_shape_is_json_serializable() -> None:
    """
    Verify ``to_dict`` yields the documented keys with primitive values.
    """
    # 字典形态是给日志与 Agent 消费的契约，键集合必须稳定
    payload = TransportError("timeout", source="api", dataset="bars").to_dict()

    assert payload == {
        "type": "TransportError",
        "message": "timeout",
        "stage": "transport",
        "source": "api",
        "dataset": "bars",
        "retryable": True,
        "attempt": 1,
    }


def test_transport_error_is_retryable_by_default() -> None:
    """
    Verify transport failures default to retryable.
    """
    # 网络失败通常重试即好，默认值必须体现这一点
    assert TransportError("reset").retryable is True

    # 但确定性失败要能就地否掉，避免重试掩盖配置错误
    assert TransportError("bad url", retryable=False).retryable is False


def test_auth_error_is_not_retryable() -> None:
    """
    Verify credential failures never default to retryable.
    """
    # 同一份坏凭据重试只会白烧配额
    assert AuthError("rejected").retryable is False
    assert AuthError("rejected").stage is ErrorStage.AUTH


def test_rate_limit_is_retryable_and_keeps_hint() -> None:
    """
    Verify the quota error keeps the server hint untouched.
    """
    # 提示值原样保留，换算退避是策略层的职责
    error = RateLimitError("slow down", retry_after=1.5, source="api")

    assert error.retryable is True
    assert error.stage is ErrorStage.RATE_LIMIT
    assert error.retry_after == 1.5


def test_missing_credential_names_variable_not_value() -> None:
    """
    Verify the credential error names the variable and never a secret value.
    """
    # 错误对象会进日志，消息里只允许出现变量名
    error = MissingCredentialError("github", variable="DATAINFRA_GITHUB_TOKEN")

    assert "DATAINFRA_GITHUB_TOKEN" in str(error)
    assert error.variable == "DATAINFRA_GITHUB_TOKEN"
    assert error.stage is ErrorStage.AUTH


def test_dataset_not_found_lists_candidates() -> None:
    """
    Verify the resolve error suggests the available dataset names.
    """
    # 候选名是调用方自我纠错的唯一线索，必须出现在消息里
    error = DatasetNotFoundError(
        "equity.bars.minut", candidates=["equity.bars.minute"], source="vendorx"
    )

    assert error.stage is ErrorStage.RESOLVE
    assert error.dataset == "equity.bars.minut"
    assert error.candidates == ("equity.bars.minute",)
    assert "equity.bars.minute" in str(error)


def test_schema_mismatch_keeps_both_sides() -> None:
    """
    Verify the schema error preserves expected and actual columns.
    """
    # 两侧都要留下，排障时才不用回头翻声明
    error = SchemaMismatchError(
        "bars", expected=["ts", "close"], actual=["ts", "close", "vwap"]
    )

    assert error.stage is ErrorStage.VALIDATE
    assert error.expected == ("ts", "close")
    assert error.actual == ("ts", "close", "vwap")


def test_attempt_must_be_positive() -> None:
    """
    Verify an invalid attempt number is rejected at construction time.
    """
    # 0 或负数是调用方算错了，构造期就该失败
    with pytest.raises(ValueError, match="attempt must be >= 1"):
        DataInfraError("boom", attempt=0)


def test_every_error_inherits_from_base() -> None:
    """
    Verify downstream can always catch a single root type.
    """
    # 单一根异常是调用方只写一个 except 的前提
    for error_type in (
        AuthError,
        DatasetNotFoundError,
        MissingCredentialError,
        RateLimitError,
        SchemaMismatchError,
        TransportError,
    ):
        assert issubclass(error_type, DataInfraError)
