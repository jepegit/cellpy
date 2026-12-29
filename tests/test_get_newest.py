"""``cellpy.get(raw, cellpy_file=...)`` opens the ``.cellpy`` file when the raw file is unchanged."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

import cellpy
from cellpy.batch.policy import CellSpec, LoadPolicy, SourcePreference
from cellpy.batch.runner import load_cell
from cellpy.readers.cellpy_file.fids import read_fid_table
from cellpy.readers.metadata_sources import MetaRecord
from cellpy.readers.metadata_sources.testing import DictMetadataSource

pytestmark = pytest.mark.essential

PEC_FILE = Path(__file__).resolve().parents[1] / "testdata" / "data" / "pec.csv"
OPTIONS = dict(instrument="pec_csv", testing=True)


@pytest.fixture(params=[".cellpy", ".h5"])
def files(request, tmp_path):
    """A raw file, and a cellpy file made from it with a mark in the comment."""
    raw_file = tmp_path / "pec.csv"
    shutil.copy2(PEC_FILE, raw_file)
    cellpy_file = tmp_path / f"saved{request.param}"
    cell = cellpy.get(raw_file, mass=2.0, **OPTIONS)
    cell.data.meta_common.comment = "from the cellpy file"
    cell.save(cellpy_file)
    return raw_file, cellpy_file


def came_from_the_cellpy_file(cell):
    return cell.data.meta_common.comment == "from the cellpy file"


def test_raw_file_list_is_read_from_the_cellpy_file(files):
    raw_file, cellpy_file = files

    fids, lengths = read_fid_table(cellpy_file)

    assert [fid.name for fid in fids] == [raw_file.name]
    assert len(lengths) == 1


@pytest.mark.parametrize("as_given", [lambda raw_file: raw_file, lambda raw_file: [str(raw_file)]])
def test_unchanged_raw_file_is_not_read_again(files, as_given):
    raw_file, cellpy_file = files

    cell = cellpy.get(as_given(raw_file), cellpy_file=cellpy_file, **OPTIONS)

    assert came_from_the_cellpy_file(cell)


def test_changed_raw_file_is_read(files):
    raw_file, cellpy_file = files
    lines = raw_file.read_text(encoding="utf-8").splitlines(keepends=True)
    raw_file.write_text("".join(lines[:-5]), encoding="utf-8")

    cell = cellpy.get(raw_file, cellpy_file=cellpy_file, **OPTIONS)

    assert not came_from_the_cellpy_file(cell)


@pytest.mark.parametrize("files", [".cellpy"], indirect=True)
@pytest.mark.parametrize(
    "setting",
    [
        dict(mass=4.0),
        dict(area=3.0),
        dict(nominal_capacity=5.0),
        dict(cycle_mode="anode"),
        dict(mass=4.0, units={"mass": "ug"}),
        dict(summary_kwargs={"calculate_energy": True}),
        dict(summary_kwargs={"nom_cap_specifics": "gravimetric"}, nominal_capacity=5.0),
    ],
)
def test_new_settings_give_the_same_summary_as_reading_the_raw_file(files, setting):
    """The saved summary was made with other settings, so it has to be made again."""
    raw_file, cellpy_file = files
    setting = {"mass": 2.0, **setting}

    from_cellpy_file = cellpy.get(raw_file, cellpy_file=cellpy_file, **setting, **OPTIONS)
    from_raw_file = cellpy.get(raw_file, **setting, **OPTIONS)

    assert came_from_the_cellpy_file(from_cellpy_file)
    actual, expected = from_cellpy_file.data.summary, from_raw_file.data.summary
    assert set(actual.columns) == set(expected.columns)
    for column in expected.select_dtypes("number"):
        assert actual[column].tolist() == pytest.approx(expected[column].tolist(), nan_ok=True), column


def test_same_settings_keep_the_saved_summary(files, monkeypatch):
    raw_file, cellpy_file = files
    monkeypatch.setattr(cellpy.cellreader.CellpyCell, "make_summary", lambda *_, **__: pytest.fail("made again"))

    cell = cellpy.get(raw_file, cellpy_file=cellpy_file, mass=2.0, **OPTIONS)

    assert came_from_the_cellpy_file(cell)


def test_no_new_summary_when_it_is_switched_off(files, monkeypatch):
    raw_file, cellpy_file = files
    monkeypatch.setattr(cellpy.cellreader.CellpyCell, "make_summary", lambda *_, **__: pytest.fail("made again"))

    cell = cellpy.get(raw_file, cellpy_file=cellpy_file, mass=4.0, auto_summary=False, **OPTIONS)

    assert cell.mass == 4.0


def test_batch_newest_opens_the_cellpy_file(files):
    raw_file, cellpy_file = files
    spec = CellSpec("pec", raw_files=[str(raw_file)], cellpy_file=str(cellpy_file), instrument="pec_csv")

    result = load_cell(spec, LoadPolicy(source=SourcePreference.NEWEST, accept_errors=False))

    assert came_from_the_cellpy_file(result.cell)


@pytest.mark.parametrize("files", [".cellpy"], indirect=True)
def test_missing_tables_are_made(files):
    """A cellpy file saved without steps and summary gets them, as a raw file does."""
    raw_file, cellpy_file = files
    cellpy.get(raw_file, auto_summary=False, **OPTIONS).save(cellpy_file, overwrite=True, force=True)

    cell = cellpy.get(raw_file, cellpy_file=cellpy_file, **OPTIONS)

    assert not cell.data.steps.empty
    assert not cell.data.summary.empty


@pytest.mark.parametrize("files", [".cellpy"], indirect=True)
def test_new_mass_without_the_raw_rows(files):
    raw_file, cellpy_file = files

    cell = cellpy.get(raw_file, cellpy_file=cellpy_file, mass=4.0, load_raw=False, **OPTIONS)

    expected = cellpy.get(raw_file, mass=4.0, **OPTIONS).data.summary
    column = "discharge_capacity_gravimetric"
    assert cell.data.raw.empty
    assert cell.data.summary[column].tolist() == pytest.approx(expected[column].tolist())


@pytest.mark.parametrize("files", [".h5"], indirect=True)
def test_old_summary_is_kept_with_a_warning_when_the_units_are_not_stored(files):
    """An HDF5 file does not store the units, so this cell cannot make a new summary."""
    raw_file, cellpy_file = files

    with pytest.warns(UserWarning, match="made with the old settings"):
        cell = cellpy.get(raw_file, cellpy_file=cellpy_file, mass=4.0, **OPTIONS)

    assert came_from_the_cellpy_file(cell)


def test_chunk_rows_is_not_needed_when_the_raw_file_is_unchanged(files):
    """``chunk_rows`` only says how to read the raw file, so it must not stop ``get``."""
    raw_file, cellpy_file = files

    cell = cellpy.get(raw_file, cellpy_file=cellpy_file, chunk_rows=10_000, **OPTIONS)

    assert came_from_the_cellpy_file(cell)


@pytest.mark.parametrize("files", [".cellpy"], indirect=True)
@pytest.mark.parametrize("setting", [dict(), dict(mass=2.0), dict(mass=4.0)])
def test_mass_from_a_source_gives_the_same_summary_as_reading_the_raw_file(files, setting):
    """An explicit mass wins over the source, also when it is the saved mass (2.0)."""
    raw_file, cellpy_file = files
    record = MetaRecord("labdb", cell={"mass": 5.0}, test={"cell_name": "pec"})
    labdb = DictMetadataSource({("cell_name", "pec"): record}, name="labdb")
    setting = {"source": labdb, "key": "pec", **setting}

    from_cellpy_file = cellpy.get(raw_file, cellpy_file=cellpy_file, **setting, **OPTIONS)
    from_raw_file = cellpy.get(raw_file, **setting, **OPTIONS)

    assert came_from_the_cellpy_file(from_cellpy_file)
    column = "discharge_capacity_gravimetric"
    actual, expected = from_cellpy_file.data.summary[column], from_raw_file.data.summary[column]
    assert actual.tolist() == pytest.approx(expected.tolist())
