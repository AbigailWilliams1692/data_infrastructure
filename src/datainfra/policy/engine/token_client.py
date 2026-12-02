################################################################################
# @Project: datainfra
# @File Path: src/datainfra/policy/engine/token_client.py
# @Description: Default token client: posts a form over urllib so OAuth2
#               works out of the box, while staying replaceable.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import json
from collections.abc import Mapping
from typing import Any, Final
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

# Local Modules
from datainfra.contract.errors import AuthError, DecodeError, RateLimitError
from datainfra.contract.ports import RateLimiter

################################################################################
# Module Constants
################################################################################
# 令牌端点接受表单编码，这是 RFC 6749 规定的形态
_CONTENT_TYPE: Final[str] = "application/x-www-form-urlencoded"

# 未给出 charset 时按 UTF-8 解码
DEFAULT_CHARSET: Final[str] = "utf-8"


################################################################################
# Module Classes
################################################################################
class UrllibTokenClient:
    """
    Post a form to a token endpoint and decode the JSON answer.

    Provided so OAuth2 works without extra wiring, and injectable so a caller
    can route token requests through their own client. Supplying ``limiter``
    makes token requests consume the same quota as data requests, which is the
    whole point of keeping token I/O outside the scheme (ADR-0008).

    :param timeout: Per-request timeout in seconds.
    :param limiter: Quota gate consulted before each token request.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self, *, timeout: float = 30.0, limiter: RateLimiter | None = None
    ) -> None:
        """
        Store the timeout and the optional quota gate.

        :param timeout: Per-request timeout in seconds.
        :param limiter: Quota gate consulted before each token request.
        """
        # 只保存配置，构造期不发请求：令牌要到第一次取数时才需要
        self._timeout = timeout
        self._limiter = limiter

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def post_form(self, url: str, form: Mapping[str, str]) -> Mapping[str, Any]:
        """
        Post a form and return the decoded body.

        :param url: Absolute token endpoint URL.
        :param form: Form fields to send.
        :return: Decoded JSON object.
        :raises AuthError: If the endpoint refuses or answers with a non-object.
        :raises RateLimitError: If the endpoint reports quota exhaustion.
        :raises DecodeError: If the body is not valid JSON.
        """
        # 令牌请求与数据请求共用配额，避免「总请求数没超却被封」
        if self._limiter is not None:
            self._limiter.acquire()

        payload = urlencode(dict(form)).encode("utf-8")
        request = Request(  # noqa: S310 —— URL 来自方案配置，方案由调用方声明
            url,
            data=payload,
            headers={"Content-Type": _CONTENT_TYPE},
            method="POST",
        )
        try:
            with urlopen(request, timeout=self._timeout) as response:  # noqa: S310
                raw = response.read()
                charset = response.headers.get_content_charset() or DEFAULT_CHARSET
        except HTTPError as error:
            # 令牌端点的 429 与 401 含义不同，分开映射才不会误导重试
            if error.code == 429:
                raise RateLimitError(
                    f"token endpoint rate limited: {error.code}"
                ) from error
            raise AuthError(f"token endpoint rejected: http {error.code}") from error
        except (URLError, TimeoutError, OSError) as error:
            raise AuthError(f"token endpoint unreachable: {error}") from error

        try:
            decoded = json.loads(raw.decode(charset))
        except (LookupError, UnicodeDecodeError, ValueError) as error:
            raise DecodeError("token endpoint returned a non-JSON body") from error

        # 只接受对象：数组或标量说明端点行为变了，继续猜只会出错
        if not isinstance(decoded, dict):
            raise AuthError("token endpoint returned a non-object body")
        return decoded
