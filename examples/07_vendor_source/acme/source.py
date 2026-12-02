################################################################################
# @Project: datainfra
# @File Path: examples/07_vendor_source/acme/source.py
# @Description: Assembly for the Acme API: one function that wires the
#               declarations, the transport and the credential policy into a
#               ready Source. No new class, because nothing here is new.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

"""装配函数：把「声明 + 传输 + 凭据」拼成一个可用的源。

注意这里**没有 `AcmeSource` 类**。Acme 是 JSON over HTTP、用 Link 之外的
游标翻页，这两件事分别由 `RestJsonSource` 与 `AcmeTransport` 覆盖了，再包一层
子类只会多一个需要维护的名字。

什么时候才真的需要写 `class XxxSource(Source)`？
1. 响应不是 JSON / XML / CSV 这几种通用形状（例如定长文本、protobuf）；
2. 一次取数要**多个不同端点**拼起来（例如先查元数据再取行情）；
3. 分页既不是 Link、也不是 offset、也不是单一 token（例如按日期窗口推进）。

其余情况：一份声明 + 一个装配函数就够。
"""

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from collections.abc import Sequence
from dataclasses import replace

from acme.datasets import BARS, BASE_URL, FIELD_MAP, RECORDS_PATH
from acme.transport import AcmeTransport

# Local Modules
from datainfra import (
    AuthError,
    DatasetSpec,
    MissingCredentialError,
    Policies,
    Transport,
)
from datainfra.policy import ApiKey, AuthManager, resolve_credential
from datainfra.sources import RestJsonSource
from datainfra.transport import HttpTransport

################################################################################
# Module Constants
################################################################################
# 供应商要求的密钥头部；换名字只改这一处
KEY_HEADER: str = "X-API-Key"

# 单次取数的请求上限：Acme 按页计费，默认给保守值
DEFAULT_MAX_STEPS: int = 50


################################################################################
# Module Functions
################################################################################
def build_acme(
    base_url: str = BASE_URL,
    *,
    api_key: str | None = None,
    timeout: float = 30.0,
    inner: Transport | None = None,
    policies: Policies | None = None,
    datasets: Sequence[DatasetSpec] = (BARS,),
    max_steps: int = DEFAULT_MAX_STEPS,
) -> RestJsonSource:
    """
    Build a ready-to-use Acme source.

    :param base_url: API root; change it for staging or a recorded server.
    :param api_key: Explicit key; ``None`` falls back to the environment
        variable ``DATAINFRA_ACME_API_KEY``.
    :param timeout: Per-request timeout in seconds.
    :param inner: Transport to wrap instead of real HTTP, used by tests.
    :param policies: Retry and quota ports to keep; authentication is added
        here because only this module knows Acme needs a header key.
    :param datasets: Declarations to serve.
    :param max_steps: Ceiling on pages per query.
    :return: Configured source.
    """
    # 凭据是可选增强：没有 key 也能用公开档位，所以缺凭据不算错误
    auth: AuthManager | None = None
    try:
        auth = AuthManager(
            ApiKey(
                resolve_credential(source="acme", name="api_key", value=api_key),
                header=KEY_HEADER,
            ),
            source="acme",
        )
    except (MissingCredentialError, AuthError):
        auth = None

    # 调用方给的策略原样保留，只补上鉴权这一项
    active = policies if policies is not None else Policies()
    if auth is not None:
        active = replace(active, auth=auth)

    # 怪癖在传输里吸收：外层只拿一个符合端口的对象
    transport = AcmeTransport(
        inner if inner is not None else HttpTransport(base_url, timeout=timeout)
    )

    # 注入传输时不拥所有权：谁构造谁负责关闭，这条规则全库一致
    return RestJsonSource(
        base_url,
        datasets=datasets,
        records_path=RECORDS_PATH,
        field_map=FIELD_MAP,
        policies=active,
        transport=transport,
        max_steps=max_steps,
    )
