################################################################################
# @Project: datainfra
# @File Path: src/datainfra/catalogs/registry.py
# @Description: Name to factory registry, so callers and tooling can ask for a
#               source by name without importing every module themselves.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-14
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from collections.abc import Callable
from typing import Any

# Local Modules
from datainfra.contract.errors import SpecError
from datainfra.kernel.source import Source


################################################################################
# Module Classes
################################################################################
class SourceRegistry:
    """
    Hold configured sources by name and expose their catalogs.

    Two uses, both boring: a CLI or an agent needs to list what a deployment
    can reach without hard coding imports, and a test needs to build the same
    source twice. Registration takes a factory rather than an instance so that
    credentials and connections stay with the caller.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(self) -> None:
        """
        Start with an empty registry.
        """
        # 只存工厂，构造期不建立任何源，因此登记本身没有副作用
        self._factories: dict[str, Callable[..., Source]] = {}

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def register(self, name: str, factory: Callable[..., Source]) -> "SourceRegistry":
        """
        Register a factory under a name.

        :param name: Registry name, usually the source id.
        :param factory: Callable returning a configured source.
        :return: This registry, for chaining.
        :raises SpecError: If the name is empty or already taken.
        """
        # 重名会让「按名字取源」变得取决于登记顺序，必须拒绝
        if not name:
            raise SpecError("registry name must not be empty")
        if name in self._factories:
            raise SpecError(f"source {name!r} is already registered")

        # 只登记工厂：谁持有凭据与连接，谁负责构造
        self._factories[name] = factory
        return self

    def names(self) -> tuple[str, ...]:
        """
        Return the registered names.

        :return: Names in sorted order, so help output is stable.
        """
        # 排序让 CLI 与工具描述的输出可 diff
        return tuple(sorted(self._factories))

    def create(self, name: str, **kwargs: Any) -> Source:
        """
        Build the source registered under a name.

        :param name: Registered name.
        :param kwargs: Arguments forwarded to the factory.
        :return: Configured source.
        :raises SpecError: If the name is not registered.
        """
        # 未知名字要报出可用项，否则调用方只能去翻登记代码
        factory = self._factories.get(name)
        if factory is None:
            raise SpecError(f"source {name!r} is not registered; known: {self.names()}")
        return factory(**kwargs)

    ############################################################################
    # Utility Methods
    ############################################################################
    def sources(self) -> dict[str, Source]:
        """
        Build every registered source.

        Safe because constructing a source performs no I/O — that invariant is
        what makes an eager catalog possible at all.

        :return: Name to source mapping.
        """
        # 构造无 IO，所以可以为了列目录而全部实例化
        return {name: self._factories[name]() for name in self.names()}

    def describe(self) -> list[dict[str, Any]]:
        """
        Describe every registered source and its datasets.

        :return: One mapping per source with its id, description and datasets.
        """
        # 目录是公共产物：CLI、MCP 导出与自检都从这一份结构出发
        described: list[dict[str, Any]] = []
        for name, source in self.sources().items():
            with source:
                described.append(
                    {
                        "name": name,
                        "id": source.spec.id,
                        "description": source.spec.description,
                        "datasets": [
                            {
                                "name": spec.name,
                                "kind": spec.kind.value,
                                "description": spec.description,
                                "params": [param.name for param in spec.params],
                                "writable": spec.write is not None,
                            }
                            for spec in source.catalog()
                        ],
                    }
                )
        return described
