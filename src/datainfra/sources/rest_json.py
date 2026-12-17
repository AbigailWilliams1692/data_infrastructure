################################################################################
# @Project: datainfra
# @File Path: src/datainfra/sources/rest_json.py
# @Description: Generic REST/JSON source: path templates, link based
#               pagination and JSON path extraction.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-17
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from collections.abc import Mapping, Sequence
from typing import Final

# Local Modules
from datainfra.contract.dataset import DatasetSpec, Kind, ParamSpec, SourceSpec
from datainfra.contract.ports import Policies, Transport
from datainfra.contract.query import Query
from datainfra.contract.records import Field, FieldType, Schema
from datainfra.kernel.plan import Plan
from datainfra.kernel.source import Source
from datainfra.reader.json import JsonReader
from datainfra.transport.http import HttpPaging, HttpTransport

################################################################################
# Module Constants
################################################################################
# GitHub issues：owner/repo 进路径，state 走查询串，正好覆盖两种参数去向
ISSUE_SCHEMA: Final[Schema] = Schema(
    fields=(
        Field(name="number", type=FieldType.INTEGER, nullable=False),
        Field(name="title", type=FieldType.STRING),
        Field(name="state", type=FieldType.STRING),
        Field(name="created_at", type=FieldType.STRING),
    )
)

GITHUB_ISSUES: Final[DatasetSpec] = DatasetSpec(
    name="github.issues",
    kind=Kind.DOCUMENT,
    output=ISSUE_SCHEMA,
    locator="/repos/{owner}/{repo}/issues",
    params=(
        ParamSpec(name="owner", type=FieldType.STRING, required=True),
        ParamSpec(name="repo", type=FieldType.STRING, required=True),
        ParamSpec(name="state", type=FieldType.STRING),
        ParamSpec(
            name="per_page",
            type=FieldType.INTEGER,
            description="Rows per page; providers cap it (GitHub: 100).",
        ),
    ),
    description="Issues of one repository, newest first.",
)

# 默认每家 API 的根，测试时可替换成录制服务或假传输
DEFAULT_BASE_URL: Final[str] = "https://api.github.com"

# 默认页数上限：100 页 × 每页 30 行 ≈ 3000 行，够大多数查询又不至于挂死
DEFAULT_MAX_STEPS: Final[int] = 100


################################################################################
# Module Classes
################################################################################
class RestJsonSource(Source):
    """
    Read JSON over HTTP with link-based pagination.

    The class is deliberately thin: everything specific to an API lives in its
    dataset declarations, so a second vendor is a new ``DatasetSpec`` rather
    than a new subclass. It exists to prove that shape, not to be reused by
    inheritance.

    :param base_url: API root; locators are resolved against it.
    :param timeout: Per-request timeout in seconds.
    :param headers: Headers merged into every request, e.g. credentials.
    :param datasets: Declarations to serve, defaults to the GitHub sample.
    :param records_path: Dot path to the record array inside the JSON document.
    :param field_map: Declaration column mapped to payload key; identity by
        default. Vendor short names (``t``, ``c``) are common enough to cover
        here instead of forcing a subclass.
    :param max_steps: Ceiling on requests when following the cursor.
    :param paging: Optional declarative HTTP paging (:class:`OffsetPaging` or
        :class:`TokenPaging`); ``None`` uses ``Link`` headers.
    :param missing_nullable_as_none: When ``True``, absent keys for nullable
        columns decode as ``None`` instead of raising :class:`DecodeError`.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    spec = SourceSpec(id="rest_json", description="REST API returning JSON.")
    datasets = (GITHUB_ISSUES,)

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        *,
        timeout: float | None = None,
        headers: Mapping[str, str] | None = None,
        datasets: Sequence[DatasetSpec] | None = None,
        records_path: str = "$",
        field_map: Mapping[str, str] | None = None,
        transport: Transport | None = None,
        policies: Policies | None = None,
        max_steps: int = DEFAULT_MAX_STEPS,
        paging: HttpPaging | None = None,
        missing_nullable_as_none: bool = False,
    ) -> None:
        """
        Wire the HTTP transport and the JSON reader.

        :param base_url: API root; locators are resolved against it.
        :param timeout: Per-request timeout in seconds; defaults to
            ``spec.default_timeout``.
        :param headers: Headers merged into every request.
        :param datasets: Declarations to serve, defaults to the GitHub sample.
        :param records_path: Dot path to the record array inside the JSON document.
        :param field_map: Declaration column mapped to payload key or dot path.
        :param transport: Transport to inject instead of building an HTTP one;
            used by tests and by callers wrapping their own client.
        :param policies: Retry, quota and credential ports.
        :param max_steps: Ceiling on requests when following the cursor; raise
            it when a single query legitimately spans more pages.
        :param paging: Optional declarative offset or token paging config.
        :param missing_nullable_as_none: Whether absent keys for nullable
            columns decode as ``None``.
        """
        # 解码器不绑定 schema：一个源可以声明多个形状不同的数据集。
        # 注入传输时不拥所有权，所有权留在构造方手里；缺省超时取自 SourceSpec。
        injected = transport is not None
        effective_timeout = self.spec.default_timeout if timeout is None else timeout
        super().__init__(
            transport=(
                transport
                if transport is not None
                else HttpTransport(
                    base_url,
                    timeout=effective_timeout,
                    headers=headers,
                    paging=paging,
                )
            ),
            reader=JsonReader(
                records_path=records_path,
                field_map=field_map,
                missing_nullable_as_none=missing_nullable_as_none,
            ),
            owns_transport=not injected,
            datasets=datasets,
            policies=policies,
        )

        # 页数上限是实例状态：一个仓 9 千条 issue 与一个小仓的合理上限不同
        self._max_steps = max_steps

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def plan(self, query: Query, spec: DatasetSpec) -> Plan:
        """
        Follow ``Link`` headers until the API stops handing out one.

        :param query: Validated query, unused: pacing is driven by the cursor.
        :param spec: Declaration of the target dataset.
        :return: Single-step plan that keeps going while a cursor appears.
        """
        # 链接式分页无法预先算出页数，只能由内核按响应游标继续（ADR-0013）
        return Plan.single(follow_cursor=True, max_steps=self._max_steps)
