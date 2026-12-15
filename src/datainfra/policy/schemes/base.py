################################################################################
# @Project: datainfra
# @File Path: src/datainfra/policy/schemes/base.py
# @Description: Shapes every authentication scheme obeys: the credential it
#               produces, the client it may call and the two families of
#               scheme (header schemes and request signers).
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-16
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

# Local Modules
from datainfra.contract.errors import SpecError
from datainfra.contract.ports import RequestView


################################################################################
# Module Classes
################################################################################
@dataclass(frozen=True, slots=True)
class AuthResult:
    """
    What a scheme contributes to one request.

    Two channels because providers disagree: most send a header, some demand
    the key in the query string. ``expires_at`` is what lets the engine refresh
    a token before it is rejected rather than after.

    :param headers: Headers to add to the request.
    :param query: Query parameters to add to the request.
    :param expires_in: Seconds the credential stays valid, ``None`` for
        credentials that do not expire. Relative on purpose: the engine owns
        the clock, so a scheme cannot disagree with it about "now".
    :raises SpecError: If ``expires_in`` is negative.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    headers: Mapping[str, str] = field(default_factory=dict)
    query: Mapping[str, str] = field(default_factory=dict)
    expires_in: float | None = None

    def __post_init__(self) -> None:
        """
        Reject a lifetime that would make the credential dead on arrival.

        :raises SpecError: If ``expires_in`` is negative.
        """
        # 负寿命会让凭据一拿到就被判定过期，形成刷新风暴
        if self.expires_in is not None and self.expires_in < 0:
            raise SpecError(f"expires_in must be >= 0, got {self.expires_in}")


class TokenClient(Protocol):
    """
    The only way a scheme may reach the network.

    One method, on purpose: the moment this port grows a second method, the
    scheme starts doing transport work and the quota accounting in the engine
    stops being true (ADR-0008).
    """

    def post_form(
        self,
        url: str,
        form: Mapping[str, str],
        *,
        headers: Mapping[str, str] | None = None,
    ) -> Mapping[str, Any]:
        """
        Post a form and return the decoded JSON body.

        :param url: Absolute token endpoint URL.
        :param form: Form fields to send.
        :param headers: Optional extra headers, e.g. HTTP Basic auth.
        :return: Decoded response body.
        """
        ...


class AuthScheme(Protocol):
    """
    Shape of a credential scheme that needs no view of the request.

    Schemes are stateless and small: configuration goes in, an
    :class:`AuthResult` comes out. Anything needing retries, caching or clocks
    belongs to the engine, not here.

    """

    def can_renew(self) -> bool:
        """
        Report whether a rejected credential can be replaced.

        :return: ``True`` when the engine may ask for a new credential.
        """
        ...

    def authenticate(self, client: TokenClient | None = None) -> AuthResult:
        """
        Produce the credential for the next request.

        :param client: Token client, required only by token based schemes.
        :return: Credential to attach.
        """
        ...


class RequestSigner(Protocol):
    """
    Shape of a scheme that must see the finished request.

    Signature algorithms hash the method, path, sorted query and body, none of
    which exist until the transport renders the locator. Such schemes are
    injected into the transport instead of the policy chain.

    :param view: Fully rendered request.
    :return: Headers to add, typically an ``Authorization`` header.
    """

    def __call__(self, view: RequestView) -> Mapping[str, str]:
        """
        Sign one request.

        :param view: Fully rendered request.
        :return: Headers carrying the signature.
        """
        ...
