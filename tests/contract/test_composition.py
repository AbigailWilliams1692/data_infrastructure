################################################################################
# @Project: datainfra
# @File Path: tests/contract/test_composition.py
# @Description: Incremental composition duty: every witness recorded in
#               mechanisms.json must actually run, so the registry can
#               never drift away from the code.
# @Creation Date: 2026-12-01
# @Last Update: 2026-12-17
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final

# Third-Party Libraries
import pytest

# Local Modules
from support import stop_server, witness_builders

################################################################################
# Module Constants
################################################################################
REGISTRY_PATH: Final[Path] = Path(__file__).with_name("mechanisms.json")


################################################################################
# Module Functions
################################################################################
def load_registry() -> dict[str, Any]:
    """
    Read the witness registry shipped next to this test.

    :return: Decoded registry payload.
    """
    # 与门禁脚本读同一份文件，测试与 CI 的判断依据因此完全一致
    return json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))


def witness_names() -> list[str]:
    """
    List every witness name declared in the registry.

    :return: Witness names in declaration order.
    """
    # 用作 pytest 参数化来源，新增见证会自动多一个用例
    return [witness["name"] for witness in load_registry()["witnesses"]]


@pytest.fixture(scope="module", autouse=True)
def _shutdown_server() -> Iterator[None]:
    """
    Stop the loopback server after the module finishes.

    :return: Iterator used by pytest to bracket the module.
    """
    # 回环服务器是懒启动的，必须在用例结束后显式关闭，否则端口挂住
    yield
    stop_server()


@pytest.mark.parametrize("name", witness_names())
def test_witness_runs_end_to_end(name: str) -> None:
    """
    Verify a recorded witness actually fetches through the real kernel.

    A dataset that declares a write spec is also written back, so the witness
    covers both directions of the codec axis instead of only the read side.

    :param name: Witness name from the registry.
    """
    # 见证的价值在于真的跑一遍：换轴组合能跑通才算正交
    if name.startswith("w_httpx_"):
        pytest.importorskip("httpx")
    builders = witness_builders()
    source, dataset, params = builders[name]()

    with source:
        batch = source.fetch(dataset, **params)

        declared = source.catalog().get(dataset).output
        assert batch.row_count >= 1
        assert batch.provenance.physical_requests >= 1
        assert batch.schema.signatures == declared.signatures

        write_spec = source.catalog().get(dataset).write
        if write_spec is not None:
            # 可写数据集顺便把读到的行写回去，编码器与写路径因此也在见证之内
            receipt = source.write(dataset, list(batch.rows), **params)
            assert receipt.rows_written == batch.row_count
            assert receipt.mode is write_spec.mode


def test_every_witness_has_a_builder() -> None:
    """
    Verify the registry and the runnable builders cannot drift apart.
    """
    # 只登记不实现，或只实现不登记，都会让 ADR-0007 的义务失效
    declared = set(witness_names())

    assert declared == set(witness_builders())


def test_every_mechanism_appears_in_two_witnesses() -> None:
    """
    Verify each mechanism is proven composable at least twice.
    """
    # 一个见证证明不了正交：它只说明和一两个伙伴合得来
    registry = load_registry()
    counts = dict.fromkeys(registry["mechanisms"], 0)

    for witness in registry["witnesses"]:
        for mechanism in witness["parts"].values():
            counts[mechanism] = counts.get(mechanism, 0) + 1

    assert all(count >= 2 for count in counts.values()), counts
