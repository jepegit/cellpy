"""`cellpy run`: journals, folders of journals and database batches.

The run commands use `cellpy.batch` directly. The end-to-end tests run a real
journal that points at a small cellpy (.h5) test file; the rest stub
``batch.load`` and check what it was asked for.
"""

from __future__ import annotations

import pathlib
import shutil

import polars as pl
import pytest
from typer.testing import CliRunner

from cellpy import batch, cli, cli_api
from cellpy.batch import LoadPolicy, SourcePreference, journal_from_frame, write_journal
from cellpy.batch.journal import FILENAME
from cellpy.parameters.internal_settings import get_headers_journal

CELL = "20160805_test001_45_cc"
CELLPY_FILE = pathlib.Path(__file__).parents[1] / "testdata" / "hdf5" / f"{CELL}.h5"


def _write_journal(folder: pathlib.Path, name: str) -> pathlib.Path:
    """A one-cell journal pointing at a copy of the tracked test cellpy (.h5) file."""
    hdr = get_headers_journal()
    cellpy_file = folder / f"{name}.h5"
    shutil.copy(CELLPY_FILE, cellpy_file)
    pages = pl.DataFrame(
        {
            FILENAME: [CELL],
            hdr.cellpy_file_name: [str(cellpy_file)],
            hdr.raw_file_names: [[]],
            hdr.mass: [0.5],
        }
    )
    journal = journal_from_frame(pages, name=name, project="p")
    return write_journal(journal, folder / f"cellpy_batch_{name}.json")


@pytest.fixture
def recorded_loads(monkeypatch):
    """Replace batch.load with a stub that records its arguments."""
    calls = []

    def fake_load(*args, **kwargs):
        calls.append((args, kwargs))
        return "loaded"

    monkeypatch.setattr(batch, "load", fake_load)
    return calls


# -- end to end -----------------------------------------------------------------


@pytest.mark.essential
def test_run_journal_loads_the_cells(tmp_path):
    journal = _write_journal(tmp_path, "one")

    b = cli_api.run_journal(journal, cellpyfile=True)

    assert isinstance(b, batch.Batch)
    assert list(b.cells) == [CELL]


@pytest.mark.essential
def test_run_journal_applies_nom_cap_to_every_cell(tmp_path):
    journal = _write_journal(tmp_path, "one")

    b = cli_api.run_journal(journal, cellpyfile=True, nom_cap=123.0)

    assert b.cells[CELL].data.meta_common.nom_cap == 123.0


@pytest.mark.essential
def test_run_journals_runs_every_journal_in_the_folder(tmp_path):
    first = _write_journal(tmp_path, "first")
    second = _write_journal(tmp_path, "second")

    results = cli_api.run_journals(tmp_path, cellpyfile=True)

    assert list(results) == [first, second]
    assert all(isinstance(b, batch.Batch) for b in results.values())


@pytest.mark.essential
def test_run_journals_keeps_going_after_a_bad_journal(tmp_path):
    (tmp_path / "cellpy_batch_broken.json").write_text("{not json", encoding="utf-8")
    good = _write_journal(tmp_path, "good")

    results = cli_api.run_journals(tmp_path, cellpyfile=True)

    assert isinstance(results[tmp_path / "cellpy_batch_broken.json"], Exception)
    assert isinstance(results[good], batch.Batch)


@pytest.mark.essential
def test_cli_run_folder_exits_0_when_all_journals_load(tmp_path):
    _write_journal(tmp_path, "first")

    result = CliRunner().invoke(cli.cli, ["run", "--folder", "--cellpyfile", str(tmp_path)])

    assert result.exit_code == 0, result.output


@pytest.mark.essential
def test_cli_run_folder_exits_1_when_a_journal_fails(tmp_path):
    (tmp_path / "cellpy_batch_broken.json").write_text("{not json", encoding="utf-8")

    result = CliRunner().invoke(cli.cli, ["run", "--folder", str(tmp_path)])

    assert result.exit_code == 1


# -- what batch.load is asked for -------------------------------------------------


@pytest.mark.essential
@pytest.mark.parametrize(
    ("raw", "cellpyfile", "source"),
    [
        (False, False, SourcePreference.AUTO),
        (True, False, SourcePreference.RAW_ONLY),
        (False, True, SourcePreference.CELLPY_ONLY),
    ],
)
def test_run_journal_maps_flags_to_a_load_policy(tmp_path, recorded_loads, raw, cellpyfile, source):
    journal = tmp_path / "cellpy_batch_x.json"
    journal.write_text("{}", encoding="utf-8")

    cli_api.run_journal(journal, raw=raw, cellpyfile=cellpyfile)

    (_, kwargs), = recorded_loads
    assert kwargs["journal_file"] == journal
    assert kwargs["policy"] == LoadPolicy(source=source)


@pytest.mark.essential
def test_raw_and_cellpyfile_together_are_rejected(tmp_path, recorded_loads):
    journal = tmp_path / "cellpy_batch_x.json"
    journal.write_text("{}", encoding="utf-8")

    with pytest.raises(ValueError, match="either"):
        cli_api.run_journal(journal, raw=True, cellpyfile=True)

    result = CliRunner().invoke(cli.cli, ["run", "-j", "--raw", "--cellpyfile", str(journal)])
    assert result.exit_code == 2
    assert recorded_loads == []


@pytest.mark.essential
def test_run_from_db_passes_name_project_and_batch_col(recorded_loads):
    cli_api.run_from_db("b01_exp", batch_col="b01", nom_cap=2.0)

    (args, kwargs), = recorded_loads
    assert args == ("b01_exp", "various")
    assert kwargs["batch_col"] == "b01"
    assert kwargs["policy"] == LoadPolicy(recalc=True, overrides={"nom_cap": 2.0})


@pytest.mark.essential
def test_run_journals_on_a_missing_or_empty_folder_returns_nothing(tmp_path, recorded_loads):
    assert cli_api.run_journals(tmp_path / "nope") == {}
    assert cli_api.run_journals(tmp_path) == {}
    assert recorded_loads == []
