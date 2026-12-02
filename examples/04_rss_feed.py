################################################################################
# @Project: datainfra
# @File Path: examples/04_rss_feed.py
# @Description: A feed source: single request, XML payload, no paging. The
#               shortest proof that a different wire format changes nothing
#               downstream.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

"""读一个 RSS 新闻源：换协议，不换接口。

运行：python examples/04_rss_feed.py

需要网络。它演示：
1. XML 与 JSON 对下游没有区别，`fetch()` 的返回形状完全一致；
2. 单请求的源不需要分页，同一个内核照样驱动；
3. 字段名映射写在源里（`title` / `link` / `published_at`），内核不认识新闻。
"""

################################################################################
# Import Libraries
################################################################################
# Standard Libraries

# Local Modules
from datainfra import TransportError
from datainfra.export import to_records
from datainfra.sources import RssSource

################################################################################
# Module Constants
################################################################################
# 公开 feed：无需鉴权，适合演示
FEED_URL = "https://feeds.bbci.co.uk/news/rss.xml"


################################################################################
# Module Functions
################################################################################
def main() -> None:
    """
    读 feed 并打印前几条标题。
    """
    # 单请求的源也接受策略：网络抖动仍会按退避重试
    source = RssSource(FEED_URL, policies=None)

    try:
        batch = source.fetch("news.items")
    except TransportError as error:
        print(f"网络不可用，跳过这个示例: {error}")
        return

    print(f"取到 {batch.row_count} 条，耗时 {batch.provenance.duration_ms:.0f} ms")
    print(
        f"来源 {batch.provenance.source}（{batch.provenance.physical_requests} 次请求）"
    )

    # 列名由声明决定：title / link / published_at，与底层 XML 标签无关
    for item in to_records(batch)[:5]:
        print(f"  [{item['published_at']}] {item['title'][:70]}")

    # 想换一家媒体只改 URL，下游代码一行不动
    print("\n换源示例：RssSource('https://example.com/feed.xml')")


if __name__ == "__main__":
    main()
