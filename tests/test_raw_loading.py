"""Raw files are loaded by ``readers/raw_loading.py`` (#1430)."""

from __future__ import annotations

import ast
import copy
from pathlib import Path

import pytest

import cellpy
import cellpy.config as config
from cellpy.exceptions import EmptyRawFile
from cellpy.readers import cellreader, raw_loading
from cellpy.readers.cellreader import CellpyCell

SRC = Path(cellpy.__file__).parent
PEC_FILE = Path(__file__).resolve().parents[1] / "testdata" / "data" / "pec.csv"

#: What the cell knows about its loader. Only raw_loading.py writes these.
LOADER_STATE = {"loader", "loader_class", "tester", "_instrument_raw_limits", "raw_limits"}


def _written_attributes(tree: ast.AST) -> set[str]:
    """Names of the attributes that are assigned to anywhere in ``tree``."""
    return {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store)}


@pytest.mark.essential
@pytest.mark.parametrize("module", ["readers/cellreader.py", "readers/streaming.py", "__init__.py"])
def test_only_raw_loading_writes_the_loader_state(module):
    tree = ast.parse((SRC / module).read_text(encoding="utf-8"))
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name != "__init__"]

    writers = {function.name for function in functions if LOADER_STATE & _written_attributes(function)}
    writers.discard("vacant")  # copies the metadata of one Data object to another

    assert not writers, f"move the assignments in {module} to readers/raw_loading.py"


class ShellLoader:
    """Stands in for a loader built on the deprecated ``BaseLoader``: it returns legacy-named ``Data``."""

    instrument_name = "shell"

    def __init__(self, data, ported_loader):
        self.data = data
        self.get_raw_units = ported_loader.get_raw_units
        self.get_raw_limits = ported_loader.get_raw_limits

    def loader_executor(self, file_name, **kwargs):
        return copy.deepcopy(self.data)


@pytest.fixture(scope="module")
def pec_cell():
    cell = CellpyCell(native_schema=False)
    cell.set_instrument("pec_csv")
    return cell.from_raw(str(PEC_FILE))


@pytest.fixture(params=[True, False], ids=["native", "legacy"])
def shell_cell(request, pec_cell, monkeypatch):
    """A cell set up to read through the old file loop."""
    monkeypatch.setattr(config.reader, "use_harmonized_raw", False)
    cell = CellpyCell(native_schema=request.param)
    cell.loader_class = ShellLoader(pec_cell.data, pec_cell.loader_class)
    cell.loader = cell.loader_class.loader_executor
    return cell


@pytest.mark.essential
def test_a_shell_loader_is_read_by_the_old_loop(shell_cell):
    shell_cell.from_raw([str(PEC_FILE)] * 2)

    cols = shell_cell.schema.raw
    raw = shell_cell.data.raw
    n_rows = len(raw) // 2
    first, second = raw.iloc[:n_rows], raw.iloc[n_rows:]
    assert list(second[cols.datapoint_num]) == list(first[cols.datapoint_num] + first[cols.datapoint_num].max())
    assert list(second[cols.cycle_num]) == list(first[cols.cycle_num] + first[cols.cycle_num].max())
    assert len(shell_cell.data.raw_data_files) == 2
    assert shell_cell.tester == "shell"
    assert shell_cell.data._provenance["source_type"] == "shell"


def test_the_old_loop_refuses_a_loader_that_gives_nothing(shell_cell):
    shell_cell.loader_class.data = None

    with pytest.raises(EmptyRawFile, match="Loader returned None"):
        shell_cell.from_raw(str(PEC_FILE))


def test_a_missing_loader_is_restored_from_the_provenance(tmp_path):
    saved = tmp_path / "pec.cellpy"
    cellpy.get(PEC_FILE, instrument="pec_csv", mass=1.0, testing=True).save(saved)
    cell = cellpy.get(saved, testing=True)
    assert cell.tester != "pec_csv"

    raw_loading.ensure_loader(cell)

    assert cell.tester == "pec_csv"
    assert cell.loader_class.instrument_name == "pec_csv"


def test_db_readers_can_still_be_imported_from_cellreader():
    assert cellreader.DB_READER_INSTRUMENTS is raw_loading.DB_READER_INSTRUMENTS
