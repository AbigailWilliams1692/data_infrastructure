################################################################################
# @Project: datainfra
# @File Path: src/datainfra/kernel/catalog.py
# @Description: In-memory catalog of the datasets one source declares.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-01
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import difflib
from collections.abc import Iterator, Sequence

# Local Modules
from datainfra.contract.dataset import DatasetSpec
from datainfra.contract.errors import DatasetNotFoundError, SpecError

################################################################################
# Module Constants
################################################################################
# 只提示最接近的三个候选：再多就变成噪音，答案本身也有歧义
_MAX_SUGGESTIONS = 3


################################################################################
# Module Classes
################################################################################
class Catalog:
    """
    Immutable registry of the datasets a source offers.

    The catalog is the only way the facade turns a dataset name into a
    declaration, which is why the string never travels further than this
    boundary (ADR-0006).

    :param datasets: Declarations in declaration order.
    :raises SpecError: If no dataset is given or names repeat.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(self, datasets: Sequence[DatasetSpec]) -> None:
        """
        Build the catalog and reject ambiguous declarations.

        :param datasets: Declarations in declaration order.
        :raises SpecError: If no dataset is given or names repeat.
        """
        # 没有数据集等于一个什么都取不到的源，构造期就应失败
        if not datasets:
            raise SpecError("a source must declare at least one dataset")

        # 重名会让解析结果依赖声明顺序，属于必须拦截的歧义
        names = [dataset.name for dataset in datasets]
        if len(names) != len(set(names)):
            raise SpecError(f"duplicate dataset names: {names}")

        # 两份结构：字典供解析，元组保留声明顺序供遍历与提示
        self._by_name = {dataset.name: dataset for dataset in datasets}
        self._order: tuple[str, ...] = tuple(names)

    ############################################################################
    # Default Methods
    ############################################################################
    def __len__(self) -> int:
        """
        Return the number of datasets.

        :return: Dataset count.
        """
        # 供 len(catalog) 使用，避免调用方拿 names 再数一遍
        return len(self._order)

    def __iter__(self) -> Iterator[DatasetSpec]:
        """
        Iterate over declarations in declaration order.

        :return: Iterator of dataset declarations.
        """
        # 顺序即声明顺序，MCP 导出与文档生成都依赖它保持稳定
        for name in self._order:
            yield self._by_name[name]

    def __contains__(self, name: object) -> bool:
        """
        Tell whether a dataset name is declared.

        :param name: Candidate name.
        :return: ``True`` when declared.
        """
        # 允许直接写 "x" in catalog，比先取 names 再判断更自然
        return isinstance(name, str) and name in self._by_name

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def get(self, name: str) -> DatasetSpec:
        """
        Resolve a dataset name into its declaration.

        :param name: Dataset name as written by the caller.
        :return: Matching declaration.
        :raises DatasetNotFoundError: If the name is not declared. The error
            carries the closest declared names as candidates.
        """
        # 命中就直接返回，未命中时补上相邻候选，让拼写错误一眼可见
        dataset = self._by_name.get(name)
        if dataset is not None:
            return dataset

        candidates = difflib.get_close_matches(name, self._order, n=_MAX_SUGGESTIONS)
        raise DatasetNotFoundError(name, candidates=candidates)

    ############################################################################
    # Utility Methods
    ############################################################################
    def names(self) -> tuple[str, ...]:
        """
        Return every declared dataset name.

        :return: Names in declaration order.
        """
        # 返回不可变元组，避免调用方顺手修改内部顺序
        return self._order
