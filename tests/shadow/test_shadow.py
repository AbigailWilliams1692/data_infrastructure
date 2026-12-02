################################################################################
# @Project: datainfra
# @File Path: tests/shadow/test_shadow.py
# @Description: Width check for the transport request: a signing
#               scheme must be possible without reaching inside the
#               transport.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries

# Local Modules
from sigv4_profile import canonical_request, sign

from datainfra import TransportRequest
from datainfra.transport import HttpTransport


################################################################################
# Module Functions
################################################################################
def test_prepared_request_exposes_everything_a_signer_needs() -> None:
    """
    Verify method, path, query, headers and body are all reachable.
    """
    # 少任何一项，SigV4 这类签名就无法实现，接口宽度在这里被钉死
    transport = HttpTransport(
        "https://api.example.com", headers={"X-Signature-Date": "20261202T000000Z"}
    )
    request = TransportRequest(
        dataset="fixture.issues",
        params={"state": "open", "owner": "acme"},
        locator="/repos/{owner}/issues",
    )

    prepared = transport.prepare(request)
    canonical = canonical_request(prepared)

    assert prepared.method == "GET"
    assert "/repos/acme/issues" in canonical
    assert "state=open" in canonical
    assert "x-signature-date:20261202T000000Z" in canonical
    assert len(sign(prepared)) == 64


def test_signature_is_stable_for_the_same_request() -> None:
    """
    Verify signing the same request twice yields the same digest.
    """
    # 签名必须可复现，否则同一个请求在重试时会被服务端判为篡改
    transport = HttpTransport("https://api.example.com")
    request = TransportRequest(dataset="d", params={"b": "2", "a": "1"}, locator="/p")

    first = sign(transport.prepare(request))
    second = sign(transport.prepare(request))

    assert first == second
