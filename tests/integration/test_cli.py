################################################################################
# @Project: datainfra
# @File Path: tests/integration/test_cli.py
# @Description: Integration test for the command line: it loads a registry from
#               a user module, then lists, fetches and describes tools.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-16
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import json
from pathlib import Path

# Third-Party Libraries
import pytest

# Local Modules
from datainfra.__main__ import main

################################################################################
# Module Constants
################################################################################
CSV_TEXT = (
    "symbol,ts,open,high,low,close,volume\n"
    "AAA,2026-12-01T09:30:00+00:00,1.0,1.2,0.9,1.1,1000\n"
)

# 用户侧模块模板：登记一个 CSV 源，CLI 只按名字调用它
REGISTRY_MODULE = """
from datainfra.catalogs import SourceRegistry
from datainfra.sources import CsvFileSource


def build_registry():
    return SourceRegistry().register("files", lambda: CsvFileSource({root!r}))
"""


################################################################################
# Module Functions
################################################################################
@pytest.fixture()
def registry_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """
    Write a registry module into a temporary directory and make it importable.

    :param tmp_path: Pytest supplied temporary directory.
    :param monkeypatch: Fixture used to extend ``sys.path``.
    :return: Module name the CLI should import.
    """
    # 数据目录与模块目录分开，避免把代码当数据读
    data = tmp_path / "data"
    data.mkdir()
    (data / "bars.csv").write_text(CSV_TEXT, encoding="utf-8")

    module = tmp_path / "demo_registry.py"
    module.write_text(REGISTRY_MODULE.format(root=str(data)), encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    return "demo_registry"


def test_catalog_lists_sources_and_datasets(
    registry_module: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """
    Verify ``catalog`` prints the declared datasets as JSON.

    :param registry_module: Module name exposing the registry factory.
    :param capsys: Pytest capture fixture.
    """
    # 目录是机器可读的：CLI 不做二次加工，直接输出结构
    assert main(["--module", registry_module, "catalog"]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["name"] == "files"
    assert payload[0]["datasets"][0]["name"] == "file.bars"
    # file.bars 声明了 append 写入，目录必须如实报告，否则调用方无法判断能不能写
    assert payload[0]["datasets"][0]["writable"] is True


def test_catalog_can_filter_one_source(
    registry_module: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """
    Verify ``--source`` narrows the output.

    :param registry_module: Module name exposing the registry factory.
    :param capsys: Pytest capture fixture.
    """
    # 源多起来之后按名字过滤是基本需求
    assert main(["--module", registry_module, "catalog", "--source", "files"]) == 0

    assert len(json.loads(capsys.readouterr().out)) == 1


def test_tools_prints_mcp_descriptions(
    registry_module: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """
    Verify ``tools`` prints one MCP tool description per dataset.

    :param registry_module: Module name exposing the registry factory.
    :param capsys: Pytest capture fixture.
    """
    # 这个输出可以直接贴给任何支持 MCP 的宿主
    assert main(["--module", registry_module, "tools"]) == 0

    tools = json.loads(capsys.readouterr().out)
    assert tools[0]["name"] == "file_bars"
    assert tools[0]["inputSchema"]["type"] == "object"


def test_fetch_prints_a_table(
    registry_module: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """
    Verify ``fetch`` renders rows and a row count.

    :param registry_module: Module name exposing the registry factory.
    :param capsys: Pytest capture fixture.
    """
    # 默认给人看：表头 + 分隔线 + 行，末尾附来源与行数
    code = main(
        [
            "--module",
            registry_module,
            "fetch",
            "--source",
            "files",
            "--dataset",
            "file.bars",
        ]
    )

    output = capsys.readouterr().out
    assert code == 0
    assert "symbol" in output
    assert "AAA" in output
    assert "1 rows from csv_file" in output


def test_fetch_can_write_jsonl(
    registry_module: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """
    Verify ``--out`` writes the batch to disk.

    :param registry_module: Module name exposing the registry factory.
    :param tmp_path: Temporary directory.
    :param capsys: Pytest capture fixture.
    """
    # 落盘走的是同一个导出函数，CLI 只负责传路径
    target = tmp_path / "out.jsonl"

    code = main(
        [
            "--module",
            registry_module,
            "fetch",
            "--source",
            "files",
            "--dataset",
            "file.bars",
            "--out",
            str(target),
        ]
    )

    assert code == 0
    assert len(target.read_text(encoding="utf-8").splitlines()) == 1
    assert "wrote 1 rows" in capsys.readouterr().out


def test_unknown_source_exits_with_a_library_error(
    registry_module: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """
    Verify a wrong source name exits with the library error code.

    :param registry_module: Module name exposing the registry factory.
    :param capsys: Pytest capture fixture.
    """
    # 退出码让 shell 与 CI 能判断失败类型，不必解析文案
    code = main(
        [
            "--module",
            registry_module,
            "fetch",
            "--source",
            "nope",
            "--dataset",
            "file.bars",
        ]
    )

    assert code == 2
    assert "not registered" in capsys.readouterr().err


def test_missing_module_exits_with_a_wiring_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """
    Verify an unimportable module exits with the wiring error code.

    :param capsys: Pytest capture fixture.
    """
    # 装配错误与库错误分开，排障时一眼能分辨是配置还是数据问题
    code = main(["--module", "definitely_not_a_module", "catalog"])

    assert code == 3
    assert "cannot load registry" in capsys.readouterr().err


def test_invalid_params_json_exits_with_library_error(
    registry_module: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """
    Verify malformed or non-object ``--params`` exits cleanly without traceback.

    :param registry_module: Module name exposing the registry factory.
    :param capsys: Pytest capture fixture.
    """
    # CLI 参数出错应收敛成结构化错误并给退出码 2，而不是直接打印堆栈
    bad_json = main(
        [
            "--module",
            registry_module,
            "fetch",
            "--source",
            "files",
            "--dataset",
            "file.bars",
            "--params",
            "{not-json",
        ]
    )
    assert bad_json == 2
    assert "valid JSON" in capsys.readouterr().err

    bad_type = main(
        [
            "--module",
            registry_module,
            "fetch",
            "--source",
            "files",
            "--dataset",
            "file.bars",
            "--params",
            "[1, 2]",
        ]
    )
    assert bad_type == 2
    assert "JSON object" in capsys.readouterr().err


def test_non_registry_factory_return_exits_with_wiring_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """
    Verify a factory returning the wrong type exits with the wiring error code.

    :param tmp_path: Pytest supplied temporary directory.
    :param monkeypatch: Fixture used to extend ``sys.path``.
    :param capsys: Pytest capture fixture.
    """
    # 工厂返回非 SourceRegistry 时属于装配错误，退出码应为 3 而非未捕获 TypeError
    module = tmp_path / "broken_registry.py"
    module.write_text("def build_registry():\n    return {}\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))

    code = main(["--module", "broken_registry", "catalog"])

    assert code == 3
    assert "SourceRegistry" in capsys.readouterr().err


def test_fetch_parses_iso_date_params_via_json_boundary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """
    Verify CLI ``--params`` can invoke datasets declaring ``DATE`` parameters.

    :param tmp_path: Pytest supplied temporary directory.
    :param monkeypatch: Fixture used to extend ``sys.path``.
    :param capsys: Pytest capture fixture.
    """
    # 含 DATE 参数的数据集经 JSON 边界桥接后，CLI 直接传 ISO 字符串即可跑通
    module = tmp_path / "date_registry.py"
    module.write_text(
        """
from datainfra import (
    DatasetSpec,
    Field,
    FieldType,
    Kind,
    ParamSpec,
    Schema,
    Source,
    SourceSpec,
    TransportResponse,
)
from datainfra.catalogs import SourceRegistry
from datainfra.reader import RecordsReader
from datainfra.transport import MemoryTransport

SCHEMA = Schema(fields=(Field(name="symbol", type=FieldType.STRING, nullable=False),))
SPEC = DatasetSpec(
    name="demo.daily",
    kind=Kind.SERIES,
    output=SCHEMA,
    params=(ParamSpec(name="day", type=FieldType.DATE, required=True),),
)


class DemoSource(Source):
    spec = SourceSpec(id="demo")
    datasets = (SPEC,)


def build_registry():
    transport = MemoryTransport(pages=[TransportResponse(payload=[{"symbol": "NG"}])])
    return SourceRegistry().register(
        "demo", lambda: DemoSource(transport=transport, reader=RecordsReader(SCHEMA))
    )
""",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    code = main(
        [
            "--module",
            "date_registry",
            "fetch",
            "--source",
            "demo",
            "--dataset",
            "demo.daily",
            "--params",
            '{"day": "2026-12-16"}',
            "--format",
            "jsonl",
        ]
    )

    assert code == 0
    assert json.loads(capsys.readouterr().out.strip()) == {"symbol": "NG"}
