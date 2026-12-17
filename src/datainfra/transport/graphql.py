################################################################################
# @Project: datainfra
# @File Path: src/datainfra/transport/graphql.py
# @Description: GraphQL transport decorator over any inner transport: builds
#               POST JSON query payloads, surfaces HTTP 200 GraphQL errors,
#               and supports custom variable and cursor translation.
# @Creation Date: 2026-12-17
# @Last Update: 2026-12-17
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any, Final

# Local Modules
from datainfra.contract.errors import SpecError, TransportError
from datainfra.contract.ports import (
    Transport,
    TransportRequest,
    TransportResponse,
)
from datainfra.contract.query import Cursor

################################################################################
# Module Constants
################################################################################
# 响应 errors 数组里最多拼接几条摘要，避免单条错误消息被成百个字段错误淹没
_MAX_ERRORS_IN_MESSAGE: Final[int] = 3


################################################################################
# Type Aliases
################################################################################
# 将请求（含参数与游标）翻译为 GraphQL variables 字典的钩子
type VariablesBuilder = Callable[[TransportRequest], Mapping[str, Any]]

# 从已解析的 GraphQL JSON 响应与原请求中提取下一页游标的钩子
type CursorExtractor = Callable[[Mapping[str, Any], TransportRequest], Cursor | None]


################################################################################
# Module Functions
################################################################################
def _format_errors(errors: Sequence[Any]) -> str:
    """
    Summarize a non-empty GraphQL ``errors`` array into one readable line.

    :param errors: Entries from the response ``errors`` field.
    :return: Semicolon-separated summary bounded to the first few entries.
    """
    # 优先取标准 GraphQL error.message 字段，缺省再回退到原始文本
    parts: list[str] = []
    for entry in errors[:_MAX_ERRORS_IN_MESSAGE]:
        if isinstance(entry, Mapping) and isinstance(entry.get("message"), str):
            parts.append(entry["message"])
        else:
            parts.append(str(entry))
    remaining = len(errors) - len(parts)
    if remaining > 0:
        parts.append(f"... (+{remaining} more)")
    return "; ".join(parts)


################################################################################
# Module Classes
################################################################################
class GraphqlTransport:
    """
    Wrap an inner transport to speak GraphQL over HTTP POST.

    Builds the standard ``{"query", "variables", "operationName"}`` JSON body,
    forwards it through ``inner`` while preserving policy headers and query
    parameters, and checks HTTP 200 JSON bodies for a non-empty ``errors`` list
    so protocol errors surface as :class:`TransportError` instead of a
    misleading missing-path :class:`DecodeError`.

    :param inner: Underlying transport such as :class:`HttpTransport`,
        :class:`HttpxTransport`, or :class:`MemoryTransport`.
    :param query: Default GraphQL query text used when ``queries`` has no match.
    :param queries: Mapping from dataset ``locator`` or dataset name to GraphQL
        query text, allowing one transport to serve several datasets.
    :param operation_name: Default ``operationName`` included when not ``None``.
    :param operation_names: Mapping from ``locator`` or dataset name to
        ``operationName``.
    :param endpoint: Locator forwarded to ``inner`` (default ``""`` keeps the
        inner transport's ``base_url`` path intact, including trailing slashes).
    :param variables_builder: Optional callable turning a request (including
        its cursor) into the GraphQL ``variables`` mapping. Defaults to
        forwarding ``request.params`` verbatim.
    :param cursor_extractor: Optional callable extracting the next-page cursor
        from the parsed JSON response document and original request.
    :param owns_inner: Whether :meth:`close` should close ``inner``.
    :raises SpecError: If neither ``query`` nor ``queries`` supplies a non-empty
        GraphQL query string.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(
        self,
        inner: Transport,
        *,
        query: str | None = None,
        queries: Mapping[str, str] | None = None,
        operation_name: str | None = None,
        operation_names: Mapping[str, str] | None = None,
        endpoint: str = "",
        variables_builder: VariablesBuilder | None = None,
        cursor_extractor: CursorExtractor | None = None,
        owns_inner: bool = False,
    ) -> None:
        """
        Validate the query configuration and store the wrapped transport.

        :param inner: Underlying transport performing the actual I/O.
        :param query: Default GraphQL query text.
        :param queries: Per-locator or per-dataset GraphQL query texts.
        :param operation_name: Default GraphQL ``operationName``.
        :param operation_names: Per-locator or per-dataset ``operationName``.
        :param endpoint: Locator forwarded to ``inner``.
        :param variables_builder: Optional builder for ``variables``.
        :param cursor_extractor: Optional extractor for body-level cursors.
        :param owns_inner: Whether :meth:`close` closes ``inner``.
        :raises SpecError: If no non-empty GraphQL query is provided.
        """
        # 构造期校验查询模板非空，避免运行到 send() 才发现空查询串
        normalized_query = query.strip() if query is not None else None
        normalized_queries = {
            key: value.strip() for key, value in (queries or {}).items()
        }
        if normalized_query is not None and not normalized_query:
            raise SpecError("GraphQL query must be non-empty")
        for key, value in normalized_queries.items():
            if not value:
                raise SpecError(f"GraphQL query for {key!r} must be non-empty")
        if normalized_query is None and not normalized_queries:
            raise SpecError("GraphqlTransport requires 'query' or 'queries'")

        self._inner = inner
        self.capabilities = inner.capabilities
        self._query = normalized_query
        self._queries = normalized_queries
        self._operation_name = operation_name
        self._operation_names = dict(operation_names or {})
        self._endpoint = endpoint
        self._variables_builder = variables_builder
        self._cursor_extractor = cursor_extractor
        self._owns_inner = owns_inner

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def send(self, request: TransportRequest) -> TransportResponse:
        """
        Send one GraphQL operation through the inner transport.

        :param request: Transport-agnostic request from the kernel.
        :return: Inner response, enriched with an extracted cursor when
            ``cursor_extractor`` is configured.
        :raises SpecError: If no query matches the request or a cursor cannot
            be translated without ``variables_builder``.
        :raises TransportError: If the GraphQL response contains a non-empty
            ``errors`` array.
        """
        # 组装标准 GraphQL JSON 请求体，缺省省略 operationName 以兼容严格服务端
        resolved_query = self._resolve_query(request)
        resolved_op = self._resolve_operation(request)
        variables = self._build_variables(request)

        payload: dict[str, Any] = {
            "query": resolved_query,
            "variables": variables,
        }
        if resolved_op is not None:
            payload["operationName"] = resolved_op

        # 保留策略层头与额外查询串，仅将参数转入 POST JSON 载荷并清空内层游标
        forwarded = replace(
            request,
            locator=self._endpoint,
            params={},
            cursor=None,
            method="POST",
            body=payload,
        )
        response = self._inner.send(forwarded)
        document = self._as_mapping(response.payload)
        if document is None:
            return response

        errors = document.get("errors")
        if isinstance(errors, list) and errors:
            summary = _format_errors(errors)
            message = f"graphql errors for {request.dataset!r}: {summary}"
            raise TransportError(message, dataset=request.dataset, retryable=False)

        if self._cursor_extractor is not None:
            next_cursor = self._cursor_extractor(document, request)
            return replace(response, cursor=next_cursor)
        return response

    def close(self) -> None:
        """
        Close the inner transport if this decorator owns it.
        """
        # 遵循库统一的所有权契约：外部注入的传输默认不在这里关闭
        if self._owns_inner:
            self._inner.close()

    ############################################################################
    # Helper Methods
    ############################################################################
    def _resolve_query(self, request: TransportRequest) -> str:
        """
        Select the GraphQL query string for a request.

        :param request: Request carrying ``locator`` and ``dataset``.
        :return: Matching GraphQL query text.
        :raises SpecError: If neither ``queries`` nor ``query`` matches.
        """
        # 优先按 locator 匹配，其次按 dataset 名匹配，最后回退到默认 query
        if request.locator in self._queries:
            return self._queries[request.locator]
        if request.dataset in self._queries:
            return self._queries[request.dataset]
        if self._query is not None:
            return self._query
        raise SpecError(
            f"no GraphQL query configured for locator {request.locator!r} "
            f"or dataset {request.dataset!r}"
        )

    def _resolve_operation(self, request: TransportRequest) -> str | None:
        """
        Select the optional ``operationName`` for a request.

        :param request: Request carrying ``locator`` and ``dataset``.
        :return: Operation name, or ``None`` if omitted.
        """
        # 与 query 保持同一解析优先级
        if request.locator in self._operation_names:
            return self._operation_names[request.locator]
        if request.dataset in self._operation_names:
            return self._operation_names[request.dataset]
        return self._operation_name

    def _build_variables(self, request: TransportRequest) -> dict[str, Any]:
        """
        Build the GraphQL ``variables`` mapping for a request.

        :param request: Request carrying validated parameters and optional cursor.
        :return: Variables dictionary ready for JSON serialization.
        :raises SpecError: If ``request.cursor`` is set without a
            ``variables_builder``.
        """
        # 没有 variables_builder 时拒绝静默丢弃游标，防止翻页原地死循环
        if self._variables_builder is not None:
            return dict(self._variables_builder(request))
        if request.cursor is not None:
            raise SpecError(
                f"{request.dataset!r} carries a cursor; supply variables_builder "
                "on GraphqlTransport to translate it into GraphQL variables"
            )
        return dict(request.params)

    def _as_mapping(self, payload: Any) -> Mapping[str, Any] | None:
        """
        Decode a response payload into a mapping for error and cursor checks.

        :param payload: Raw payload returned by ``inner``.
        :return: Decoded JSON object, or ``None`` when not a JSON object.
        """
        # 非法 JSON 交给下游 JsonReader 报结构化 DecodeError，这里不重复报错
        if isinstance(payload, Mapping):
            return payload
        if not isinstance(payload, str):
            return None
        try:
            decoded = json.loads(payload)
        except ValueError:
            return None
        return decoded if isinstance(decoded, Mapping) else None
