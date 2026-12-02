################################################################################
# @Project: datainfra
# @File Path: tests/shadow/sigv4_profile.py
# @Description: Shadow implementation that signs a prepared request the
#               way a SigV4 scheme would. It never signs for real: its
#               only job is to prove the transport exposes enough of
#               the request for a signing scheme to exist.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import hashlib
from typing import Final
from urllib.parse import parse_qsl, urlencode, urlsplit

# Local Modules
from datainfra.transport.http import PreparedHttpRequest

################################################################################
# Module Constants
################################################################################
# 影子实现：不产生可用签名，只验证接口宽度
SHADOW_PREFIX: Final[str] = "SHADOW"


################################################################################
# Module Functions
################################################################################
def canonical_request(request: PreparedHttpRequest) -> str:
    """
    Build the canonical string a signing scheme would hash.

    A real signature needs the method, the path, the sorted query parameters,
    a subset of headers and a body digest. If any of those is unavailable on
    the prepared request, the interface is too narrow and this function cannot
    be written at all — that is the point of the shadow.

    :param request: Prepared request from the transport.
    :return: Canonical request text, newline separated.
    """
    # 拆URL：签名要求路径与查询串分开，且查询串必须排序后再拼
    parts = urlsplit(request.url)
    query = "&".join(f"{key}={value}" for key, value in sorted(parse_qsl(parts.query)))
    headers = ";".join(
        f"{key.lower()}:{request.headers[key]}" for key in sorted(request.headers)
    )

    # body 的哈希必须覆盖到，否则签名只保护了头部
    body = request.body or b""
    digest = hashlib.sha256(body).hexdigest()
    return "\n".join(
        [request.method, parts.path, query, headers, digest, SHADOW_PREFIX]
    )


def sign(request: PreparedHttpRequest) -> str:
    """
    Produce a fake signature over the canonical request.

    :param request: Prepared request from the transport.
    :return: Hex digest standing in for a real signature.
    """
    # 只是对 canonical 串再哈希一次，绝不用于真实鉴权
    return hashlib.sha256(canonical_request(request).encode("utf-8")).hexdigest()


def build_query_string(values: dict[str, object]) -> str:
    """
    Encode a mapping the way a canonical query string would appear.

    :param values: Query parameters to encode.
    :return: Encoded query string.
    """
    # 暴露给测试：证明查询串确实能被重建，而不是只能被读取
    return urlencode(sorted(values.items()))
