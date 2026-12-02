################################################################################
# @Project: datainfra
# @File Path: src/datainfra/encoder/table_rows.py
# @Description: Encoder producing wire column names plus positional rows, the
#               shape a parameterised INSERT needs.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

# Local Modules
from datainfra.contract.dataset import DatasetSpec
from datainfra.contract.errors import SpecError
from datainfra.contract.records import Record
from datainfra.contract.write import COLUMNAR_COLUMNS_KEY, COLUMNAR_ROWS_KEY


################################################################################
# Module Classes
################################################################################
@dataclass(frozen=True, slots=True)
class TableRows:
    """
    Encode records as wire columns plus positional rows.

    Positional values matter for SQL: a driver binds them in order, and the
    column list has to travel with them because it cannot be inferred from the
    payload. ``field_map`` exists because a declaration uses reader facing names
    (``track_id``) while the table uses storage names (``TrackId``) — the same
    mapping the reader applies in reverse.

    :param field_map: Declaration column name to wire column name.
    :param columns: Wire columns to write, in order; empty writes every column.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    field_map: Mapping[str, str] = field(default_factory=dict)
    columns: tuple[str, ...] = ()

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def encode(self, rows: Sequence[Record], spec: DatasetSpec) -> dict[str, Any]:
        """
        Turn records into a column list and value rows.

        :param rows: Records to encode.
        :param spec: Declaration supplying the column order.
        :return: Mapping with ``columns`` and ``rows`` keys.
        :raises SpecError: If a requested column is not declared by the dataset.
        """
        # 声明顺序是唯一的权威顺序，wire 名只是它的另一种写法
        declared = list(spec.output.column_names)
        wire = [self.field_map.get(name, name) for name in declared]
        names, positions = self._plan(wire)

        # 值按位置取，避免为每一行再建一个字典
        return {
            COLUMNAR_COLUMNS_KEY: names,
            COLUMNAR_ROWS_KEY: [
                [row.values[index] for index in positions] for row in rows
            ],
        }

    ############################################################################
    # Helper Methods
    ############################################################################
    def _plan(self, wire: list[str]) -> tuple[list[str], list[int]]:
        """
        Decide which columns to write and where their values live.

        :param wire: Wire column names in declaration order.
        :return: Column names to write and their index in the record.
        :raises SpecError: If a requested column is not declared.
        """
        # 未指定子集时按声明顺序写全部列
        if not self.columns:
            return wire, list(range(len(wire)))

        # 指定了子集就按给定顺序写，顺序由调用方负责（SQL 依赖它）
        index_by_name = {name: position for position, name in enumerate(wire)}
        missing = [name for name in self.columns if name not in index_by_name]
        if missing:
            raise SpecError(f"columns not declared by dataset: {missing}")
        return list(self.columns), [index_by_name[name] for name in self.columns]
