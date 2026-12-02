################################################################################
# @Project: datainfra
# @File Path: src/datainfra/contract/dataset.py
# @Description: Declarations of what a source offers: dataset kinds,
#               parameters, dataset specs and source specs.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-01
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Any, Final

# Local Modules
from datainfra.contract.errors import ParamError, SpecError
from datainfra.contract.records import FieldType, Schema
from datainfra.contract.write import WriteSpec

################################################################################
# Module Constants
################################################################################
# 数据集名是点分小写标识，允许单段；大小写与空格会让 MCP 工具名不合法
_DATASET_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$"
)

# 源 id 出现在日志、错误与指标标签里，只允许扁平小写标识
_SOURCE_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_]*$")


################################################################################
# Module Classes
################################################################################
class Kind(StrEnum):
    """
    Semantic category of a dataset.

    The kind selects the default paging, deduplication and incremental
    strategy. It is part of the declaration, not a hint: see ADR-0004 for why
    one generic paging rule cannot serve all five shapes.

    :cvar SNAPSHOT: Current value per entity, no time axis.
    :cvar SERIES: Time indexed values keyed by entity and timestamp.
    :cvar TABLE: Rows keyed by a business key, no inherent time axis.
    :cvar DOCUMENT: Append-only documents ordered by publication time.
    :cvar POINT_SERIES: Time indexed values keyed by location and timestamp.
    """

    SNAPSHOT = "snapshot"
    SERIES = "series"
    TABLE = "table"
    DOCUMENT = "document"
    POINT_SERIES = "point_series"


@dataclass(frozen=True, slots=True)
class ParamSpec:
    """
    One parameter accepted by a dataset.

    :param name: Snake case parameter name.
    :param type: Logical type the value is coerced to.
    :param required: Whether the caller must supply a value.
    :param description: Human readable explanation, exported as tool help.
    :raises SpecError: If ``name`` is empty or ``required`` carries a value
        that could be mistaken for a default.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    name: str
    type: FieldType
    required: bool = False
    description: str = ""

    def __post_init__(self) -> None:
        """
        Reject a parameter that cannot be validated.

        :raises SpecError: If ``name`` is empty.
        """
        # 参数名是调用方拼写错误的唯一提示来源，空名字无法定位问题
        if not self.name:
            raise SpecError("parameter name must not be empty")

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def coerce(self, value: Any) -> Any:
        """
        Validate a caller supplied value against the declared type.

        No implicit parsing happens: a string is not turned into a date here,
        because guessing formats hides caller mistakes until much later.

        :param value: Value supplied by the caller.
        :return: Value unchanged, or converted to ``float`` for numeric input.
        :raises ParamError: If the value does not match the declared type.
        """
        # 必填参数不允许 None，可选参数的 None 原样放行
        if value is None:
            if self.required:
                raise ParamError(f"parameter {self.name!r} is required")
            return None
        return self._coerce_typed(value)

    ############################################################################
    # Helper Methods
    ############################################################################
    def _coerce_typed(self, value: Any) -> Any:
        """
        Validate a non-``None`` value against the declared type.

        :param value: Non-``None`` value supplied by the caller.
        :return: Value unchanged, or converted to ``float`` for numeric input.
        :raises ParamError: If the value does not match the declared type.
        """
        # bool 是 int 的子类，数值分支必须先把它排除，否则 True 会被当 1
        if self.type is FieldType.BOOLEAN:
            if not isinstance(value, bool):
                self._reject(value)
            return value
        if self.type is FieldType.INTEGER:
            if isinstance(value, bool) or not isinstance(value, int):
                self._reject(value)
            return value
        if self.type is FieldType.FLOAT:
            if isinstance(value, bool) or not isinstance(value, int | float):
                self._reject(value)
            return float(value)
        if self.type is FieldType.STRING:
            if not isinstance(value, str):
                self._reject(value)
            return value
        if self.type is FieldType.DATETIME:
            if not isinstance(value, datetime) or value.tzinfo is None:
                self._reject(value)
            return value
        if self.type is FieldType.DATE:
            # datetime 是 date 的子类，这里必须排除，否则日期参数能混进时间
            if isinstance(value, datetime) or not isinstance(value, date):
                self._reject(value)
            return value
        return value

    def _reject(self, value: Any) -> None:
        """
        Raise a parameter error naming the expected type.

        :param value: Rejected value, used in the message.
        :raises ParamError: Always.
        """
        # 消息里给出实际类型而不是值，避免把敏感参数写进日志
        # 入参来自任意调用方，只能在 Any 边界读取类型名；不接触值本身，故定向忽略
        actual_type = type(value).__name__  # pyright: ignore[reportAny]
        raise ParamError(
            f"parameter {self.name!r} expects {self.type.value}, got {actual_type}"
        )


@dataclass(frozen=True, slots=True)
class DatasetSpec:
    """
    Everything a source promises about one dataset.

    This is the declaration the catalog exposes and the contract tests check
    against reality, so the ``output`` schema must be what the source really
    returns, not what would be convenient.

    :param name: Dotted lowercase dataset name, e.g. ``equity.bars.minute``.
    :param kind: Semantic category selecting default strategies.
    :param output: Schema every returned batch must match exactly.
    :param params: Accepted parameters, in declaration order.
    :param description: Human readable explanation, exported as tool help.
    :param locator: Protocol-neutral resource locator. HTTP reads it as a path
        template (``/repos/{owner}/{repo}/issues``), SQL as a table name,
        files as a path. Placeholders consume the matching parameters; the
        rest travel as query or filters.
    :param write: How the dataset accepts records; ``None`` means read-only.
    :raises SpecError: If the name is malformed, parameters repeat, or the
        write declaration names a column the output schema lacks.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    name: str
    kind: Kind
    output: Schema
    params: tuple[ParamSpec, ...] = ()
    description: str = ""
    locator: str = ""
    write: WriteSpec | None = None

    def __post_init__(self) -> None:
        """
        Reject a declaration the pipeline cannot enforce.

        :raises SpecError: If the name is malformed or parameters repeat.
        """
        # 名字不合法会让门面无法解析，也会让将来的 MCP 工具名不合法
        if _DATASET_NAME_PATTERN.match(self.name) is None:
            raise SpecError(f"dataset name must be dotted lowercase, got {self.name!r}")

        # 重复参数会让校验结果取决于遍历顺序，必须构造期拒绝
        names = [param.name for param in self.params]
        if len(names) != len(set(names)):
            raise SpecError(f"duplicate parameters in {self.name!r}: {names}")

        # 写入主键必须真的存在，否则 upsert 会在运行时才发现字段名写错
        if self.write is not None and self.write.key_fields:
            known = set(self.output.column_names)
            missing = [key for key in self.write.key_fields if key not in known]
            if missing:
                raise SpecError(
                    f"write keys of {self.name!r} are not output columns: {missing}"
                )

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def validate_params(self, values: Mapping[str, Any]) -> dict[str, Any]:
        """
        Validate caller parameters against the declaration.

        Missing optional parameters are filled with ``None`` so downstream code
        never needs to distinguish "absent" from "explicitly empty".

        :param values: Raw parameters as supplied by the caller.
        :return: Validated parameters keyed by declared name.
        :raises ParamError: If an unknown key is supplied or a declared value
            does not match its type.
        """
        # 未知参数直接报错：静默丢弃参数是最难排查的一类问题
        declared = {param.name for param in self.params}
        unknown = sorted(set(values) - declared)
        if unknown:
            names = sorted(declared)
            raise ParamError(
                f"unknown parameters for {self.name!r}: {unknown}; declared: {names}"
            )

        # 逐个参数按声明顺序校验，缺省的必填参数立刻报出名字
        result: dict[str, Any] = {}
        for param in self.params:
            if param.name not in values:
                if param.required:
                    raise ParamError(
                        f"missing required parameter {param.name!r} for {self.name!r}"
                    )
                result[param.name] = None
                continue
            result[param.name] = param.coerce(values[param.name])
        return result

    ############################################################################
    # Utility Methods
    ############################################################################
    def param(self, name: str) -> ParamSpec | None:
        """
        Look up a declared parameter.

        :param name: Parameter name.
        :return: Declaration or ``None`` when absent.
        """
        # 供目录导出与工具描述复用，避免调用方自己遍历
        for param in self.params:
            if param.name == name:
                return param
        return None


@dataclass(frozen=True, slots=True)
class SourceSpec:
    """
    Identity and defaults shared by every dataset of one source.

    Policies such as rate limits and retry rules are declared here from P3 on;
    transports and readers are injected as objects, never declared as strings.

    :param id: Flat lowercase source identifier, used in logs and errors.
    :param description: Human readable explanation of the source.
    :param default_timeout: Per-request timeout in seconds.
    :raises SpecError: If the id is malformed or the timeout is not positive.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    id: str
    description: str = ""
    default_timeout: float = 30.0

    def __post_init__(self) -> None:
        """
        Reject a source identity the gates and logs cannot rely on.

        :raises SpecError: If the id is malformed or the timeout is invalid.
        """
        # 源 id 会进指标标签与错误消息，必须扁平小写且非空
        if _SOURCE_ID_PATTERN.match(self.id) is None:
            raise SpecError(f"source id must be flat lowercase, got {self.id!r}")
        if self.default_timeout <= 0:
            raise SpecError(
                f"default_timeout must be positive, got {self.default_timeout}"
            )
