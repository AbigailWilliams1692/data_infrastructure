################################################################################
# @Project: datainfra
# @File Path: src/datainfra/encoder/json_rows.py
# @Description: Encoder producing a list of column-keyed mappings, the shape
#               almost every JSON write API accepts.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

# Local Modules
from datainfra.contract.dataset import DatasetSpec
from datainfra.contract.records import Record


################################################################################
# Module Classes
################################################################################
@dataclass(frozen=True, slots=True)
class JsonRows:
    """
    Encode records as ``[{"column": value}, ...]``.

    The payload stays a plain Python structure: the transport decides whether
    it becomes a JSON body, a form post or something else. Keeping encoding and
    serialization apart is what lets one encoder serve HTTP, SDK and file
    transports.

    :param include_none: Whether columns whose value is ``None`` are emitted.
    """

    ############################################################################
    # Constructor Method
    ############################################################################
    include_none: bool = True

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def encode(self, rows: Sequence[Record], spec: DatasetSpec) -> list[dict[str, Any]]:
        """
        Turn records into mapping rows.

        :param rows: Records to encode.
        :param spec: Declaration supplying the column names.
        :return: One mapping per record.
        """
        # 列名来自声明而不是记录本身，记录只持有位置化的值
        encoded: list[dict[str, Any]] = []
        for row in rows:
            item = row.as_dict(spec.output)
            if not self.include_none:
                item = {key: value for key, value in item.items() if value is not None}
            encoded.append(item)
        return encoded
