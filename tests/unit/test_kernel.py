################################################################################
# @Project: datainfra
# @File Path: tests/unit/test_kernel.py
# @Description: Kernel primitives: catalog resolution, plan shape and
#               cursor discipline.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-01
################################################################################

################################################################################
# Import Libraries
################################################################################
# Third-Party Libraries
import pytest

# Local Modules
from datainfra import (
    Catalog,
    Cursor,
    DatasetNotFoundError,
    DatasetSpec,
    Field,
    FieldType,
    Kind,
    Plan,
    Query,
    Schema,
    SpecError,
    Step,
)

################################################################################
# Module Constants
################################################################################
CLOSE_SCHEMA: Schema = Schema(fields=(Field(name="close", type=FieldType.FLOAT),))


################################################################################
# Module Functions
################################################################################
def test_catalog_resolves_declared_dataset() -> None:
    """
    Verify a declared name resolves to its declaration.
    """
    # 解析是门面的第一步，字符串在这里变成声明
    catalog = Catalog([_spec("equity.bars"), _spec("equity.quotes")])

    assert catalog.get("equity.bars").name == "equity.bars"
    assert len(catalog) == 2
    assert "equity.quotes" in catalog


def test_catalog_suggests_candidates_on_miss() -> None:
    """
    Verify a miss raises with the closest declared names.
    """
    # 候选名是调用方自我纠错的唯一线索
    catalog = Catalog([_spec("equity.bars")])

    with pytest.raises(DatasetNotFoundError) as captured:
        catalog.get("equity.bar")

    assert "equity.bars" in captured.value.candidates


def test_catalog_rejects_empty_and_duplicate_declarations() -> None:
    """
    Verify ambiguous catalogs are refused at construction.
    """
    # 空的源取不到数据，重名会让解析取决于声明顺序
    with pytest.raises(SpecError):
        Catalog([])
    with pytest.raises(SpecError):
        Catalog([_spec("equity.bars"), _spec("equity.bars")])


def test_catalog_iterates_in_declaration_order() -> None:
    """
    Verify iteration preserves declaration order.
    """
    # 顺序即 MCP 工具列表与文档的顺序，必须稳定
    catalog = Catalog([_spec("b.dataset"), _spec("a.dataset")])

    assert catalog.names() == ("b.dataset", "a.dataset")
    assert [dataset.name for dataset in catalog] == ["b.dataset", "a.dataset"]


def test_single_plan_has_one_step() -> None:
    """
    Verify the default plan performs exactly one request.
    """
    # 一次请求取完是最常见的形态，默认计划因此只有一步
    plan = Plan.single()

    assert len(plan) == 1
    assert [step.index for step in plan] == [0]
    assert plan.steps[0].cursor is None


def test_plan_rejects_empty_and_gapped_indexes() -> None:
    """
    Verify plans the kernel cannot trace are refused.
    """
    # 空计划会发出零个请求，序号空洞会让观测标签错位
    with pytest.raises(SpecError):
        Plan(steps=())
    with pytest.raises(SpecError):
        Plan(steps=(Step(index=0), Step(index=2)))


def test_cursor_requires_exactly_one_position() -> None:
    """
    Verify ambiguous cursors are refused.
    """
    # 全空无法与「没有下一页」区分，多值说明游标拼错了
    with pytest.raises(SpecError):
        Cursor()
    with pytest.raises(SpecError):
        Cursor(token="t1", offset=0)


def test_cursor_rejects_negative_offset() -> None:
    """
    Verify a negative offset is refused.
    """
    # 负偏移在多数 API 上会返回第一页或报错，两种都不该放过
    with pytest.raises(SpecError):
        Cursor(offset=-1)


def test_query_exposes_parameters() -> None:
    """
    Verify the query wrapper reads parameters without exposing the mapping.
    """
    # 提供 get 是为了避免调用方拿到底层字典后原地修改
    query = Query(dataset="equity.bars", params={"symbol": "AAA"})

    assert query.get("symbol") == "AAA"
    assert query.get("limit") is None
    assert query.get("limit", 10) == 10


def _spec(name: str) -> DatasetSpec:
    """
    Build a minimal dataset declaration.

    :param name: Dataset name.
    :return: Dataset spec with no parameters.
    """
    # 目录测试只关心名字，参数与描述保持空
    return DatasetSpec(name=name, kind=Kind.SERIES, output=CLOSE_SCHEMA)
