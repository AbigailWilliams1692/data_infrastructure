################################################################################
# @Project: datainfra
# @File Path: src/datainfra/contract/errors.py
# @Description: Error tree of the library, one class per pipeline stage.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-01
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import enum
from collections.abc import Sequence
from typing import Any, ClassVar


################################################################################
# Module Classes
################################################################################
class ErrorStage(enum.StrEnum):
    """
    Pipeline stage a failure belongs to.

    Downstream code and agents branch on this value instead of parsing
    messages, so the member set is closed: adding one is a public API change.

    :cvar SPEC: A source or dataset declaration is invalid.
    :cvar RESOLVE: A dataset name could not be resolved in the catalog.
    :cvar AUTH: Credentials are missing, expired or rejected.
    :cvar RATE_LIMIT: The remote quota refused the request.
    :cvar TRANSPORT: Bytes could not be exchanged with the remote side.
    :cvar DECODE: A response could not be turned into records.
    :cvar VALIDATE: Records do not match the declared schema.
    :cvar WRITE: Records could not be delivered to the source.
    :cvar EXPORT: A result could not be rendered into an export format.
    :cvar INTERNAL: A library bug, never caused by caller input.
    """

    SPEC = "spec"
    RESOLVE = "resolve"
    AUTH = "auth"
    RATE_LIMIT = "rate_limit"
    TRANSPORT = "transport"
    DECODE = "decode"
    VALIDATE = "validate"
    WRITE = "write"
    EXPORT = "export"
    INTERNAL = "internal"


class DataInfraError(Exception):
    """
    Base class for every error this library raises.

    Carries the structured fields needed to locate a failure without parsing
    the message: stage, source, dataset, retryability and attempt number.
    ``to_dict()`` is the stable shape consumed by logs and agent tooling.

    :param message: Human readable description of the failure.
    :param source: Identifier of the source that produced the failure.
    :param dataset: Dataset name involved in the failure, if any.
    :param retryable: Whether the same call may succeed when retried. ``None``
        falls back to the class default, so subclasses need no constructor.
    :param attempt: One-based attempt number that produced this failure.
    :ivar message: Message as supplied by the raiser.
    :ivar source: Source identifier or ``None``.
    :ivar dataset: Dataset name or ``None``.
    :ivar retryable: Effective retryability of this failure.
    :ivar attempt: Effective attempt number.
    :ivar stage: Pipeline stage, fixed per subclass.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    stage: ClassVar[ErrorStage] = ErrorStage.INTERNAL
    default_retryable: ClassVar[bool] = False

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self,
        message: str,
        *,
        source: str | None = None,
        dataset: str | None = None,
        retryable: bool | None = None,
        attempt: int = 1,
    ) -> None:
        """
        Initialize the error with its structured context.

        :param message: Human readable description of the failure.
        :param source: Identifier of the source that produced the failure.
        :param dataset: Dataset name involved in the failure, if any.
        :param retryable: Override for the class default retryability.
        :param attempt: One-based attempt number, must be at least 1.
        :raises ValueError: If ``attempt`` is lower than 1.
        """
        # 先交给 Exception 保存消息，__str__ 会在此之上附加结构化字段
        super().__init__(message)

        # attempt 是观测字段，0 或负数说明调用方算错了，尽早失败
        if attempt < 1:
            raise ValueError(f"attempt must be >= 1, got {attempt}")

        # 结构化字段即契约：下游与 Agent 靠它分支，不靠解析文案
        self.message = message
        self.source = source
        self.dataset = dataset
        self.retryable = self.default_retryable if retryable is None else retryable
        self.attempt = attempt

    ############################################################################
    # Default Methods
    ############################################################################
    def __str__(self) -> str:
        """
        Render the error with the fields needed to locate it.

        :return: Message followed by the non-empty context fields.
        """
        # 固定顺序拼装上下文，保证同一错误在日志里的样子稳定可比对
        parts = [self.message]
        if self.dataset is not None:
            parts.append(f"dataset={self.dataset}")
        if self.source is not None:
            parts.append(f"source={self.source}")
        parts.append(f"stage={self.stage.value}")
        if self.retryable:
            parts.append("retryable")
        if self.attempt > 1:
            parts.append(f"attempt={self.attempt}")
        return " | ".join(parts)

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def to_dict(self) -> dict[str, Any]:
        """
        Serialize the error for logs, exports and agent consumption.

        The key set is stable; values are JSON-serializable primitives.

        :return: Mapping with ``type``, ``message``, ``stage``, ``source``,
            ``dataset``, ``retryable`` and ``attempt``.
        """
        # 类型名用限定的类名，避免下游拿到 module.qualname 这种不稳定形状
        return {
            "type": type(self).__name__,
            "message": self.message,
            "stage": self.stage.value,
            "source": self.source,
            "dataset": self.dataset,
            "retryable": self.retryable,
            "attempt": self.attempt,
        }


class SpecError(DataInfraError):
    """
    Report an invalid source or dataset declaration.

    Mostly raised from constructors and from catalog registration, so callers
    can treat it as a programming error. Two subclasses are the exception and
    can surface mid-fetch: :class:`PageLimitError` (the query outgrew the plan)
    and :class:`CapabilityError` (the dataset never declared the operation).

    :param message: Human readable description of the failure.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    stage: ClassVar[ErrorStage] = ErrorStage.SPEC


class ParamError(SpecError):
    """
    Report a query parameter that violates the dataset declaration.

    :param message: Human readable description of the failure.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    stage: ClassVar[ErrorStage] = ErrorStage.SPEC


class PageLimitError(SpecError):
    """
    Report a fetch that needed more requests than its plan allows.

    A subclass of :class:`SpecError` because nothing failed on the wire: the
    query simply reaches further than the configured ceiling. It is raised
    instead of truncating, because a silently short result is worse than a loud
    stop — the caller can narrow the query or raise ``max_steps``.

    :param message: Human readable description of the failure.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    stage: ClassVar[ErrorStage] = ErrorStage.SPEC


class DatasetNotFoundError(SpecError):
    """
    Report a dataset name that the source catalog does not declare.

    :param dataset: The dataset name that failed to resolve.
    :param candidates: Known dataset names, used to suggest a correction.
    :param source: Identifier of the source that was asked.
    :ivar candidates: Candidate names as supplied, kept for tooling.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    stage: ClassVar[ErrorStage] = ErrorStage.RESOLVE

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self,
        dataset: str,
        *,
        candidates: Sequence[str] = (),
        source: str | None = None,
    ) -> None:
        """
        Initialize the error with the available dataset names.

        :param dataset: The dataset name that failed to resolve.
        :param candidates: Known dataset names for the suggestion hint.
        :param source: Identifier of the source that was asked.
        """
        # 候选名只做展示与提示，匹配算法留给 catalog，错误对象不承担判断
        hint = f"; available: {', '.join(candidates)}" if candidates else ""
        super().__init__(
            f"dataset {dataset!r} not found{hint}",
            source=source,
            dataset=dataset,
        )

        # 保留原始候选，供上层做二次提示或测试断言
        self.candidates = tuple(candidates)


class AuthError(DataInfraError):
    """
    Report credentials that are missing, expired or rejected.

    Never retryable by default: repeating a call with the same broken
    credentials only burns quota.

    :param message: Human readable description of the failure.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    stage: ClassVar[ErrorStage] = ErrorStage.AUTH


class MissingCredentialError(AuthError):
    """
    Report credentials that were neither supplied nor found in the environment.

    The message names the environment variable to set and never carries a
    secret value.

    :param source: Identifier of the source that needs the credential.
    :param variable: Environment variable name the caller should provide.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(self, source: str, *, variable: str) -> None:
        """
        Initialize the error naming the missing variable.

        :param source: Identifier of the source that needs the credential.
        :param variable: Environment variable name the caller should set.
        """
        # 只报变量名，不报值：错误对象会进日志，任何取值都可能泄漏密钥
        super().__init__(
            f"missing credential for source {source!r}; set {variable}",
            source=source,
        )

        # 保存变量名，便于调用方在提示里原样引用
        self.variable = variable


class RateLimitError(DataInfraError):
    """
    Report a request refused by the remote quota.

    Retryable by default: the same request usually succeeds after waiting.

    :param message: Human readable description of the failure.
    :param retry_after: Seconds the remote side asked to wait, if supplied.
    :param source: Identifier of the source that refused the request.
    :param dataset: Dataset name involved in the failure, if any.
    :param attempt: One-based attempt number that was refused.
    :ivar retry_after: Server hint in seconds, or ``None`` when absent.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    stage: ClassVar[ErrorStage] = ErrorStage.RATE_LIMIT
    default_retryable: ClassVar[bool] = True

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self,
        message: str,
        *,
        retry_after: float | None = None,
        source: str | None = None,
        dataset: str | None = None,
        attempt: int = 1,
    ) -> None:
        """
        Initialize the error with the optional server hint.

        :param message: Human readable description of the failure.
        :param retry_after: Seconds the remote side asked to wait.
        :param source: Identifier of the source that refused the request.
        :param dataset: Dataset name involved in the failure, if any.
        :param attempt: One-based attempt number that was refused.
        """
        # 交给基类处理结构化字段，本类只额外携带服务端提示
        super().__init__(message, source=source, dataset=dataset, attempt=attempt)

        # 保留原始提示值，退避策略由策略层换算，不在错误里做算术
        self.retry_after = retry_after


class TransportError(DataInfraError):
    """
    Report a failure while exchanging bytes with the remote side.

    Retryable by default; pass ``retryable=False`` for deterministic
    failures such as a malformed URL or an unsupported scheme.

    :param message: Human readable description of the failure.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    stage: ClassVar[ErrorStage] = ErrorStage.TRANSPORT
    default_retryable: ClassVar[bool] = True


class DecodeError(DataInfraError):
    """
    Report a response that could not be turned into records.

    Not retryable: the same bytes would fail the same way, so retrying only
    hides a decoder bug or a changed upstream payload.

    :param message: Human readable description of the failure.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    stage: ClassVar[ErrorStage] = ErrorStage.DECODE


class SchemaMismatchError(DataInfraError):
    """
    Report records that do not match the schema declared by the dataset.

    :param dataset: Dataset whose declaration was violated.
    :param expected: Declared column names, in declaration order.
    :param actual: Column names found in the decoded records.
    :ivar expected: Declared column names as supplied.
    :ivar actual: Actual column names as supplied.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    stage: ClassVar[ErrorStage] = ErrorStage.VALIDATE

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self,
        dataset: str,
        *,
        expected: Sequence[str],
        actual: Sequence[str],
        source: str | None = None,
    ) -> None:
        """
        Initialize the error with both column lists.

        :param dataset: Dataset whose declaration was violated.
        :param expected: Declared column names, in declaration order.
        :param actual: Column names found in the decoded records.
        :param source: Identifier of the source that produced the records.
        """
        # 两侧列名都写进消息，排障时不必再回头翻声明
        super().__init__(
            f"schema mismatch for {dataset!r}: "
            f"expected {list(expected)}, got {list(actual)}",
            source=source,
            dataset=dataset,
        )

        # 保留两侧原始列名，供测试与工具做 diff
        self.expected = tuple(expected)
        self.actual = tuple(actual)


class CapabilityError(SpecError):
    """
    Report a call the dataset never declared support for.

    Raised before any I/O: writing to a read-only dataset, or writing with a
    mode the dataset does not implement. Treat it as a programming error, the
    same way an unknown dataset name is.

    :param capability: Capability that was requested, e.g. ``write``.
    :param subject: Dataset or source that lacks it.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self, capability: str, *, subject: str, source: str | None = None
    ) -> None:
        """
        Initialize the error naming the missing capability.

        :param capability: Capability that was requested.
        :param subject: Dataset or source that lacks it.
        :param source: Identifier of the source that was asked.
        """
        # 消息要说清「谁不支持什么」，否则调用方只能去翻声明
        super().__init__(
            f"{subject!r} does not declare support for {capability!r}",
            source=source,
            dataset=subject,
        )

        # 保留能力名，便于上层按能力分支给提示
        self.capability = capability


class WriteError(DataInfraError):
    """
    Report records that could not be delivered to the source.

    Not retryable by default: whether a retry is safe depends on the dataset's
    write mode, which the kernel has already consulted before reaching here.

    :param message: Human readable description of the failure.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    stage: ClassVar[ErrorStage] = ErrorStage.WRITE


class PartialWriteError(WriteError):
    """
    Report a write where earlier batches already landed.

    A caller that only sees "failed" cannot know whether to resend everything,
    resend the rest, or reconcile by hand. The receipt answers that.

    :param message: Human readable description of the failure.
    :param receipt: What the write managed to do before failing.
    :ivar receipt: Receipt describing the successful prefix.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self,
        message: str,
        *,
        receipt: Any,
        source: str | None = None,
        dataset: str | None = None,
    ) -> None:
        """
        Initialize the error with the partial receipt.

        :param message: Human readable description of the failure.
        :param receipt: What the write managed to do before failing.
        :param source: Identifier of the source that failed.
        :param dataset: Dataset involved in the failure.
        """
        # 回执是这类错误唯一有价值的部分，缺了它就等于普通 WriteError
        super().__init__(message, source=source, dataset=dataset)

        # 保留回执原件，调用方据此决定重发剩余行还是人工对账
        self.receipt = receipt


class ExportError(DataInfraError):
    """
    Report a batch that could not be rendered into an export format.

    Raised by the export layer only, so a caller that never exports will never
    see it. Missing optional dependencies land here too: the message names the
    extra to install rather than letting an ImportError escape.

    :param message: Human readable description of the failure.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    stage: ClassVar[ErrorStage] = ErrorStage.EXPORT
