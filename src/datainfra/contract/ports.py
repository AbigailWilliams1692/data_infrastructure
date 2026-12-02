################################################################################
# @Project: datainfra
# @File Path: src/datainfra/contract/ports.py
# @Description: Ports the kernel drives: transports, readers, policies and
#               the request/response objects they exchange. Implementations
#               live in transport/, reader/ and policy/, so the kernel
#               imports none of them.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, TypeVar

# Local Modules
from datainfra.contract.dataset import DatasetSpec
from datainfra.contract.errors import SpecError
from datainfra.contract.query import Cursor
from datainfra.contract.records import DecodedPage, Record

################################################################################
# Module Constants
################################################################################
# 重试归属：内核、传输（SDK 自带重试）或没有重试层
RETRY_OWNER_KERNEL: str = "kernel"
RETRY_OWNER_TRANSPORT: str = "transport"
RETRY_OWNER_NONE: str = "none"

################################################################################
# Type Aliases
################################################################################
# 策略层对调用方的唯一承诺：把一次调用包起来，原样返回它的结果
T = TypeVar("T")


################################################################################
# Module Classes
################################################################################
@dataclass(frozen=True, slots=True)
class TransportCapabilities:
    """
    What a transport promises about concurrency and duplicated work.

    Three declarations, each of which changes what the kernel is allowed to
    do. Without them the observation layer lies: a transport that retries
    internally makes our retry counter read zero while retries happen, and an
    SDK that owns its timeout makes our budget fictitious (ADR-0012).

    :param thread_safe: Whether one instance may serve concurrent calls.
    :param owns_retry: Whether the transport performs its own retries.
    :param owns_timeout: Whether the transport enforces its own timeout.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    thread_safe: bool = True
    owns_retry: bool = False
    owns_timeout: bool = False


@dataclass(frozen=True, slots=True)
class AttemptStats:
    """
    How much work one logical request actually took.

    Filled by the kernel, never by a source: the numbers describe the pipeline,
    and a source that filled them would be reporting on work it did not do.

    :param attempts: Physical attempts made, at least one.
    :param retries: Attempts that were retries, never above ``attempts - 1``.
    :param wait_ms: Milliseconds spent waiting for a quota token.
    :param owner: Who performed the retries: ``kernel``, ``transport`` or
        ``none``.
    :raises SpecError: If the counters are inconsistent.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    attempts: int = 1
    retries: int = 0
    wait_ms: float = 0.0
    owner: str = RETRY_OWNER_KERNEL

    def __post_init__(self) -> None:
        """
        Reject counters that cannot describe a real execution.

        :raises SpecError: If a counter is negative or self-contradictory.
        """
        # 计数不可能为负，出现负值说明有人手工构造了统计对象
        if self.attempts < 1:
            raise SpecError(f"attempts must be >= 1, got {self.attempts}")
        if self.retries < 0 or self.wait_ms < 0:
            raise SpecError(
                f"retries and wait_ms must be >= 0, got {self.retries}, {self.wait_ms}"
            )

        # 重试次数不可能超过尝试次数减一，超过即为统计错误
        if self.retries > self.attempts - 1:
            raise SpecError(
                f"retries={self.retries} exceeds attempts-1={self.attempts - 1}"
            )


@dataclass(frozen=True, slots=True)
class TransportRequest:
    """
    One physical request handed to a transport.

    The transport never sees the dataset declaration or the pipeline: it gets
    the parameters, the cursor and whatever the policy layer already decided.
    That keeps a transport reusable across sources.

    :param dataset: Dataset name, used by transports that need a path.
    :param params: Validated parameters.
    :param cursor: Position to continue from, ``None`` for the first page.
    :param step: Zero-based plan step, used by scripted test transports.
    :param locator: Protocol-neutral resource locator copied from the dataset
        declaration; HTTP reads it as a path template, SQL as a table name.
    :param headers: Headers contributed by the policy layer, merged over the
        transport's own defaults.
    :param extra_query: Query parameters contributed by the policy layer, such
        as an API key that must travel in the URL.
    :param method: Method override for writes, empty to use the transport's own.
    :param body: Encoded payload for writes, ``None`` for reads. Opaque here:
        only the transport knows how to put it on the wire.
    :param mode: Write mode as a plain string, empty for reads. Transports that
        must choose a statement (insert versus replace) read it; the rest ignore
        it, which keeps the declaration itself out of this object.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    dataset: str
    params: Mapping[str, Any] = field(default_factory=dict)
    cursor: Cursor | None = None
    step: int = 0
    locator: str = ""
    headers: Mapping[str, str] = field(default_factory=dict)
    extra_query: Mapping[str, str] = field(default_factory=dict)
    method: str = ""
    body: Any = None
    mode: str = ""


@dataclass(frozen=True, slots=True)
class TransportResponse:
    """
    One raw response returned by a transport.

    ``payload`` is deliberately untyped: JSON, XML text and row sequences all
    pass through here, and the reader is the only component that knows how to
    interpret a given source's shape.

    :param payload: Raw, undecoded payload produced by the transport.
    :param cursor: Position of the next page, ``None`` when exhausted.
    :param status: Transport level status code, ``200`` for in-process ones.
    :param headers: Response headers, needed by link-based paging and by
        rate-limit hints. Empty for in-process transports.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    payload: Any
    cursor: Cursor | None = None
    status: int = 200
    headers: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RequestView:
    """
    A fully resolved request, as a signer sees it.

    Signature schemes need the final URL, the method and a body digest, none of
    which exist before the transport renders the locator. The transport builds
    this view after rendering and hands it to the injected signer, so signing
    works without the scheme importing any transport.

    :param method: Upper case method used for the request.
    :param url: Absolute URL including the query string.
    :param headers: Headers that will be sent, before signing.
    :param body: Request body, ``None`` for bodyless requests.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    method: str
    url: str
    headers: Mapping[str, str] = field(default_factory=dict)
    body: bytes | None = None


@dataclass(frozen=True, slots=True)
class Policies:
    """
    The cross-cutting behaviours a source was assembled with.

    Held as a bundle so the kernel takes one argument instead of four, and so
    a source can pass ``None`` to mean "no policy layer at all". Every field is
    a port: the kernel never learns which engine or scheme is behind it.

    :param retry: Retry strategy, or ``None`` to attempt exactly once.
    :param rate_limit: Quota gate consulted before each attempt.
    :param auth: Credential holder consulted before each request.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    retry: "RetryStrategy | None" = None
    rate_limit: "RateLimiter | None" = None
    auth: "Authenticator | None" = None


class Transport(Protocol):
    """
    Port implemented by everything that moves bytes or rows.

    :cvar capabilities: Concurrency and ownership promises. The kernel reads
        ``owns_retry`` to decide whether it may add a retry layer at all.
    """

    capabilities: TransportCapabilities

    def send(self, request: TransportRequest) -> TransportResponse:
        """
        Perform one request and return the raw response.

        :param request: Request to perform.
        :return: Raw response.
        """
        ...

    def close(self) -> None:
        """
        Release whatever the transport holds.

        Must be idempotent: the kernel may call it from several paths.
        """
        ...


class Reader(Protocol):
    """
    Port implemented by everything that turns a payload into records.

    A reader is responsible for the shape of one source family; it reports the
    schema it actually produced so drift is detected instead of reshaped.
    """

    def decode(self, response: TransportResponse, spec: DatasetSpec) -> DecodedPage:
        """
        Turn a raw response into a page of records.

        :param response: Raw response from the transport.
        :param spec: Declaration of the dataset being fetched.
        :return: Decoded page carrying the produced schema.
        """
        ...


class Encoder(Protocol):
    """
    Port implemented by everything that turns records into a payload.

    The mirror image of :class:`Reader`, deliberately not its subtype: reading
    and writing fail differently, and a source may well support one direction
    only. The payload is opaque because the transport decides how to put it on
    the wire.
    """

    def encode(self, rows: Sequence[Record], spec: DatasetSpec) -> Any:
        """
        Turn records into the payload a transport can send.

        :param rows: Records to encode, already validated against the schema.
        :param spec: Declaration of the dataset being written.
        :return: Opaque payload, consumed by the transport.
        """
        ...


class RetryStrategy(Protocol):
    """
    Port implemented by anything that repeats a failing call.

    The strategy owns the decision, the delay and the counting; the kernel owns
    the call it wraps. ``run`` returns the result and the statistics together
    so no counter has to be read back from mutable state.
    """

    def run(self, call: Callable[[], T]) -> tuple[T, AttemptStats]:
        """
        Invoke ``call`` until it succeeds or the budget is exhausted.

        Stops early when the failure says retrying cannot help.

        :param call: Zero-argument callable performing one physical attempt.
        :return: Result of the successful attempt and the attempt statistics.
        """
        ...


class RateLimiter(Protocol):
    """
    Port implemented by anything that gates how often a request may be sent.

    A limiter blocks until the caller is allowed to proceed; it never refuses.
    Refusing would push the decision back to the caller, which is exactly the
    duplication the kernel exists to prevent.
    """

    def acquire(self) -> float:
        """
        Wait until one request may be sent.

        :return: Seconds spent waiting, ``0.0`` when no wait was needed.
        """
        ...


class Authenticator(Protocol):
    """
    Port implemented by anything that contributes credentials to a request.

    ``refresh`` is how the kernel handles a rejected token: it asks the
    authenticator to renew, and retries once. Returning ``False`` means the
    credential cannot be renewed, so the original error must surface.
    """

    def headers(self) -> Mapping[str, str]:
        """
        Return the headers to attach to the next request.

        :return: Header mapping, empty when the scheme needs no headers.
        """
        ...

    def query(self) -> Mapping[str, str]:
        """
        Return the query parameters to attach to the next request.

        Some providers only accept the credential in the URL; without this
        channel those sources would have to bypass the policy layer.

        :return: Query mapping, empty for header based schemes.
        """
        ...

    def refresh(self) -> bool:
        """
        Discard the cached credential and obtain a new one.

        :return: ``True`` when a new credential is available.
        """
        ...
