################################################################################
# @Project: datainfra
# @File Path: src/datainfra/policy/schemes/hmac_signature.py
# @Description: Request signer: HMAC-SHA256 over method, path, sorted query
#               and body digest, with a timestamp header.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import hashlib
import hmac
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final
from urllib.parse import parse_qsl, urlsplit

# Local Modules
from datainfra.contract.ports import RequestView
from datainfra.contract.secret import Secret

################################################################################
# Module Constants
################################################################################
# 时间戳头的名字与算法标识：供应商惯例，签名串里也要用到
TIMESTAMP_HEADER: Final[str] = "X-Timestamp"
ALGORITHM: Final[str] = "HMAC-SHA256"


################################################################################
# Module Classes
################################################################################
@dataclass(frozen=True, slots=True)
class HmacSignature:
    """
    Sign a fully rendered request with a shared secret.

    This is the class of scheme that cannot live in the policy chain: the
    signature covers the final URL, the sorted query and the body digest, all
    of which only exist inside the transport. It is therefore injected as a
    transport ``signer`` (ADR-0007), which is also how the request view avoids
    the scheme importing any transport.

    :param secret: Shared signing secret, wrapped so it never prints.
    :param key_id: Key identifier sent alongside the signature.
    :param timestamp_header: Header carrying the request timestamp.
    :param clock: Wall clock, injectable so signatures are reproducible.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    secret: Secret
    key_id: str
    timestamp_header: str = TIMESTAMP_HEADER
    clock: Callable[[], float] = time.time

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def __call__(self, view: RequestView) -> dict[str, str]:
        """
        Sign one request and return the headers that carry the signature.

        :param view: Fully rendered request.
        :return: Headers to merge into the outgoing request.
        """
        # 时间戳参与签名，同时单独发一份，服务端才能校验时钟偏移
        stamp = str(int(self.clock()))
        digest = self._digest(self._canonical(view, stamp))
        return {
            self.timestamp_header: stamp,
            "Authorization": (
                f"{ALGORITHM} key_id={self.key_id}, ts={stamp}, sig={digest}"
            ),
        }

    ############################################################################
    # Helper Methods
    ############################################################################
    def _canonical(self, view: RequestView, stamp: str) -> str:
        """
        Build the string the signature is computed over.

        :param view: Fully rendered request.
        :param stamp: Timestamp sent with the request.
        :return: Newline separated canonical request.
        """
        # 查询串必须排序后再拼，否则参数顺序不同会得到不同签名
        parts = urlsplit(view.url)
        query = "&".join(
            f"{key}={value}" for key, value in sorted(parse_qsl(parts.query))
        )

        # 只对 body 取摘要：body 可能很大，签名不需要覆盖原文
        body = view.body or b""
        body_digest = hashlib.sha256(body).hexdigest()
        return "\n".join([view.method, parts.path, query, body_digest, stamp])

    def _digest(self, canonical: str) -> str:
        """
        Compute the HMAC of the canonical string.

        :param canonical: Canonical request text.
        :return: Lower case hex digest.
        """
        # compare_digest 由服务端使用；这里只负责生成，仍用同一套字节编码
        return hmac.new(
            self.secret.reveal().encode("utf-8"),
            canonical.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
