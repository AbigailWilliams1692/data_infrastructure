################################################################################
# @Project: datainfra
# @File Path: src/datainfra/sources/rss.py
# @Description: RSS / Atom feed source: single request, XML items.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-16
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from collections.abc import Mapping
from typing import Final

# Local Modules
from datainfra.contract.dataset import DatasetSpec, Kind, SourceSpec
from datainfra.contract.ports import Policies, Transport
from datainfra.contract.records import Field, FieldType, Schema
from datainfra.kernel.source import Source
from datainfra.reader.xml import XmlReader
from datainfra.transport.http import HttpTransport

################################################################################
# Module Constants
################################################################################
# 三种 feed 都能落进同一张表：标题、链接、发布时间
FEED_SCHEMA: Final[Schema] = Schema(
    fields=(
        Field(name="title", type=FieldType.STRING),
        Field(name="link", type=FieldType.STRING),
        Field(name="published_at", type=FieldType.STRING),
    )
)

# BBC 与多数 RSS 2.0 用 item + pubDate；Atom 用 entry + updated
RSS_FIELD_MAP: Final[dict[str, str]] = {"published_at": "pubDate"}
ATOM_FIELD_MAP: Final[dict[str, str]] = {"published_at": "updated"}

DEFAULT_DATASET_NAME: Final[str] = "news.items"


################################################################################
# Module Classes
################################################################################
class RssSource(Source):
    """
    Read a public feed in one request.

    Feeds have no pagination and no parameters, so this source is the smallest
    useful one: it proves the kernel works with a single step and a document
    shaped payload.

    :param feed_url: Absolute feed URL; used as the dataset locator.
    :param item_tag: Item element name, ``item`` for RSS, ``entry`` for Atom.
    :param timeout: Per-request timeout in seconds.
    :param field_map: Column name mapped to child tag name.
    :param dataset_name: Dataset name exposed by the catalog.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    spec = SourceSpec(id="rss", description="Public RSS or Atom feed.")

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self,
        feed_url: str,
        *,
        item_tag: str = "item",
        timeout: float | None = None,
        field_map: Mapping[str, str] | None = None,
        dataset_name: str = DEFAULT_DATASET_NAME,
        transport: Transport | None = None,
        policies: Policies | None = None,
    ) -> None:
        """
        Declare the dataset and wire the transport.

        :param feed_url: Absolute feed URL; used as the dataset locator.
        :param item_tag: Item element name, ``item`` for RSS, ``entry`` for Atom.
        :param timeout: Per-request timeout in seconds; defaults to
            ``spec.default_timeout``.
        :param field_map: Column name mapped to child tag name.
        :param dataset_name: Dataset name exposed by the catalog.
        :param transport: Transport to inject instead of building an HTTP one.
        :param policies: Retry, quota and credential ports.
        """
        # feed 地址是数据集的一部分，因此声明在构造期生成而不是写死类属性
        dataset = DatasetSpec(
            name=dataset_name,
            kind=Kind.DOCUMENT,
            output=FEED_SCHEMA,
            locator=feed_url,
            description=f"Items of the feed {feed_url}.",
        )

        # 空 base_url：locator 自带完整 URL，不需要前缀；缺省超时取自 SourceSpec
        injected = transport is not None
        effective_timeout = self.spec.default_timeout if timeout is None else timeout
        super().__init__(
            transport=(
                transport
                if transport is not None
                else HttpTransport("", timeout=effective_timeout)
            ),
            reader=XmlReader(
                item_tag=item_tag,
                field_map=dict(field_map if field_map is not None else RSS_FIELD_MAP),
            ),
            owns_transport=not injected,
            datasets=(dataset,),
            policies=policies,
        )
