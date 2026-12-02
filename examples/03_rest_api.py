################################################################################
# @Project: datainfra
# @File Path: examples/03_rest_api.py
# @Description: A real REST API through the pipeline: bearer token from the
#               environment or a file, retry, quota, and paging the caller never
#               sees.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

"""接一个真实 REST API：鉴权、重试、限流怎么装上去。

运行：python examples/03_rest_api.py

需要网络。令牌可选，三种给法任选一种：

    # 1) 直接给值（容器、CI 的常规做法）
    export DATAINFRA_GITHUB_TOKEN=ghp_xxx

    # 2) 给一个文件路径，文件里只有那一行令牌（本机开发更常见）
    export DATAINFRA_GITHUB_TOKEN_FILE=~/secrets/github-PAT.txt

    # 3) 什么都不给，走匿名限额（每小时 60 次）

它演示：
1. 凭据从环境变量或文件读，代码里不出现密钥，屏幕上也不打印；
2. 重试与限流是**声明**出来的，不是每个源自己写 while 循环；
3. 分页对调用方不可见：`fetch()` 返回整段结果，`Link` 头由传输消化；
4. 出处告诉你重试了几次、因配额等了多久。
"""

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import os
from pathlib import Path

# Local Modules
from datainfra import (
    AuthError,
    MissingCredentialError,
    PageLimitError,
    Policies,
    Secret,
    TransportError,
)
from datainfra.export import to_frame
from datainfra.policy import (
    AuthManager,
    Backoff,
    Bearer,
    RetryPolicy,
    TokenBucket,
    resolve_credential,
)
from datainfra.sources import GITHUB_ISSUES, RestJsonSource

################################################################################
# Module Constants
################################################################################
# 这两个仓的组合能在两三页内展示翻页，且不必等上几分钟的配额
OWNER: str = "psf"
REPO: str = "requests"


################################################################################
# Module Functions
################################################################################
def _token() -> tuple[Secret | None, str]:
    """
    按「环境变量 → 文件 → 匿名」的顺序取令牌。

    :return: 令牌与它的来源说明；没有令牌时返回 ``(None, "匿名")``。
    """
    # 环境变量优先：CI 与容器里只有它可用
    try:
        return resolve_credential(source="github", name="token"), "环境变量"
    except MissingCredentialError:
        pass

    # 本机开发更常见的是「文件里放着一行密钥」，路径也走环境变量，代码不写死
    location = os.environ.get("DATAINFRA_GITHUB_TOKEN_FILE")
    if not location:
        return None, "匿名"

    # 记事本与 OneDrive 文件常带 CRLF 与 BOM，不清理会让头部出现不可见字符
    raw = Path(location).expanduser().read_text(encoding="utf-8-sig").strip()
    if not raw:
        return None, "匿名"
    return Secret(raw, name="github_token"), f"文件 {location}"


def main() -> None:
    """
    取一个仓库的 issue 列表，并打印出处。
    """
    token, origin = _token()
    print(f"凭据来源: {origin}")

    # 令牌可选：有就用，没有就走匿名限额
    auth = AuthManager(Bearer(token)) if token is not None else None

    # 策略三件套：失败重试、配额排队、凭据注入
    policies = Policies(
        retry=RetryPolicy(max_attempts=3, backoff=Backoff(base=0.5, max_delay=4.0)),
        rate_limit=TokenBucket.per_minute(30),
        auth=auth,
    )

    # 一个源可以声明多个数据集，这里只用一个；base_url 可换成任何兼容的 API
    source = RestJsonSource(datasets=(GITHUB_ISSUES,), policies=policies)

    try:
        # per_page 是声明过的参数：值由调用方给，翻页由传输自己跟 Link 头
        batch = source.fetch(
            "github.issues",
            owner=OWNER,
            repo=REPO,
            state="open",
            per_page=100,
        )
    except AuthError as error:
        # GitHub 对匿名访问的限流也回 403，所以这句同时覆盖令牌失效与配额用尽
        print(f"被拒绝（令牌失效或匿名限额用尽）: {error}")
        return
    except PageLimitError as error:
        # 数据比计划允许的页数还多：要么收窄查询，要么调大 max_steps
        print(f"结果超出页数上限: {error}")
        return
    except TransportError as error:
        print(f"网络不可用，跳过这个示例: {error}")
        return

    print(f"取到 {batch.row_count} 行")
    print(f"重试次数      : {batch.provenance.retries}")
    print(f"配额等待(ms)  : {batch.provenance.rate_limit_wait_ms:.0f}")
    print(f"重试归属      : {batch.provenance.retry_owner}")
    print(f"物理请求数    : {batch.provenance.physical_requests}")

    # 出处里的 physical_requests 是真实发出的请求数，包含重试
    frame = to_frame(batch)
    print("\n最近 5 条：")
    print(frame[["number", "state", "title"]].head(5).to_string(index=False))


if __name__ == "__main__":
    main()
