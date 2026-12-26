"""``cycle_opening``: renumber cycles of discharge-first cells (#359, Stage 5 S3).

``neware_uio.csv`` is a test that starts with a discharge, and the tester counts
``[D ... C]`` as one cycle (4 cycles). With ``cycle_opening="charge"`` the cycles
become ``[D] [C D] [C D] [C D] [C D] [C]``. ``pec.csv`` already opens every
cycle with a charge, so renumbering it is a no-op.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pandas as pd
import pytest

import cellpy
from cellpy.readers import streaming
from cellpy.readers.cellreader import CellpyCell
from tests.incremental_support import (
    NEWARE_KWARGS,
    NEWARE_UIO,
    assert_cell_frames_equal,
    truncate_text_file,
)

pytestmark = pytest.mark.essential

PEC = Path(__file__).resolve().parents[1] / "testdata" / "data" / "pec.csv"
KWARGS = dict(testing=True, cycle_mode="full_cell", **NEWARE_KWARGS)


def _directions(cell) -> list:
    """Charge / discharge letters of each cycle, e.g. ``["D", "CD", ...]``."""
    s = cell.schema.steps
    letters = {"charge": "C", "discharge": "D"}
    return [
        "".join(letters[t] for t in group[s.step_type] if t in letters)
        for _, group in cell.data.steps.groupby(s.cycle_num)
    ]


def _assert_frames_identical(cell, other, frames=("raw", "steps", "summary")):
    for name in frames:
        pd.testing.assert_frame_equal(
            getattr(cell.data, name).reset_index(drop=True),
            getattr(other.data, name).reset_index(drop=True),
            obj=name,
        )


@pytest.fixture(scope="module")
def tester_cell():
    return cellpy.get(NEWARE_UIO, **KWARGS)


@pytest.fixture(scope="module")
def renumbered():
    return cellpy.get(NEWARE_UIO, cycle_opening="charge", **KWARGS)


def test_default_is_off_and_keeps_the_tester_counter(tester_cell):
    explicit = cellpy.get(NEWARE_UIO, cycle_opening=None, **KWARGS)
    assert tester_cell.cycle_opening is None
    _assert_frames_identical(explicit, tester_cell)
    assert _directions(tester_cell) == ["DDDC", "DDDC", "DDDCDC", "DC"]


def test_charge_opening_regroups_a_discharge_first_test(renumbered):
    assert renumbered.cycle_opening == "charge"
    assert _directions(renumbered) == ["DDD", "CDDD", "CDDD", "CD", "CD", "C"]
    c = renumbered.schema.raw
    raw_cycles = sorted(renumbered.data.raw[c.cycle_num].unique())
    assert raw_cycles == [1, 2, 3, 4, 5, 6]


def test_capacities_follow_the_new_cycles(tester_cell, renumbered):
    """Each charge now pairs with the discharge after it; totals are conserved."""
    m = tester_cell.schema.summary
    old = tester_cell.data.summary.set_index(m.cycle_num)
    new = renumbered.data.summary.set_index(m.cycle_num)
    for col in (m.charge_capacity, m.discharge_capacity):
        assert new[col].sum() == pytest.approx(old[col].sum(), rel=1e-9)
    assert new.loc[1, m.charge_capacity] == 0.0
    assert new.loc[1, m.discharge_capacity] == pytest.approx(old.loc[1, m.discharge_capacity])
    # old cycle 1 = [D D D C]: its charge opens new cycle 2
    assert new.loc[2, m.charge_capacity] == pytest.approx(old.loc[1, m.charge_capacity])
    ce = 100 * new.loc[2, m.discharge_capacity] / new.loc[2, m.charge_capacity]
    assert new.loc[2, m.coulombic_efficiency] == pytest.approx(ce)


def test_raw_cumulative_capacity_restarts_each_new_cycle(renumbered):
    r = renumbered.schema.raw
    raw = renumbered.data.raw
    first_rows = raw.groupby(r.cycle_num).head(1)
    # cycle 2 opens with the charge that the tester counted inside cycle 1
    assert first_rows.set_index(r.cycle_num).loc[2, r.cumulative_charge_capacity] < 1e-6
    cycle_1 = raw[raw[r.cycle_num] == 1]
    assert cycle_1[r.cumulative_charge_capacity].max() == 0.0


def test_already_charge_first_test_is_unchanged():
    kwargs = dict(instrument="pec_csv", testing=True)
    plain = cellpy.get(PEC, **kwargs)
    opened = cellpy.get(PEC, cycle_opening="charge", **kwargs)
    _assert_frames_identical(opened, plain)


def test_make_step_table_again_is_a_noop(renumbered):
    c = cellpy.get(NEWARE_UIO, cycle_opening="charge", **KWARGS)
    c.make_step_table()
    c.make_summary(find_ir=True)
    _assert_frames_identical(c, renumbered)


def test_cellpy_file_round_trip(renumbered, tmp_path):
    path = tmp_path / "renumbered.cellpy"
    renumbered.save(path)
    assert cellpy.read_meta(path)["cycle_opening"] == "charge"
    loaded = cellpy.get(path)
    assert loaded.cycle_opening == "charge"
    _assert_frames_identical(loaded, renumbered, frames=("steps", "summary"))


def test_files_without_the_setting_load_as_off(tester_cell, tmp_path):
    path = tmp_path / "plain.cellpy"
    tester_cell.save(path)
    assert "cycle_opening" not in cellpy.read_meta(path)
    assert cellpy.get(path).cycle_opening is None


def test_get_cellpy_file_with_new_opening_renumbers(tester_cell, renumbered, tmp_path):
    path = tmp_path / "plain.cellpy"
    tester_cell.save(path)
    loaded = cellpy.get(path, cycle_opening="charge")
    assert _directions(loaded) == _directions(renumbered)
    _assert_frames_identical(loaded, renumbered, frames=("steps", "summary"))


def test_get_cellpy_file_without_raw_refuses_renumbering(tester_cell, tmp_path):
    path = tmp_path / "plain.cellpy"
    tester_cell.save(path)
    with pytest.raises(ValueError, match="no raw rows"):
        cellpy.get(path, cycle_opening="charge", load_raw=False)


def test_update_keeps_the_renumbering(renumbered, tmp_path):
    live = truncate_text_file(NEWARE_UIO, tmp_path / "live.csv", 6000)
    c = cellpy.get(live, cycle_opening="charge", **KWARGS)
    shutil.copyfile(NEWARE_UIO, live)
    assert c.update() is True
    assert c.cycle_opening == "charge"
    assert_cell_frames_equal(c, renumbered)


def _split(tmp_path, cuts=(3000, 6000)) -> list:
    lines = NEWARE_UIO.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    header, rows = lines[:1], lines[1:]
    bounds = [0, *cuts, len(rows)]
    parts = []
    for i, (start, stop) in enumerate(zip(bounds, bounds[1:])):
        part = tmp_path / f"part{i}.csv"
        part.write_text("".join(header + rows[start:stop]), encoding="utf-8")
        parts.append(part)
    return parts


def test_append_raw_renumbers_the_new_rows(tmp_path):
    parts = _split(tmp_path)
    full = cellpy.get(parts, cycle_opening="charge", **KWARGS)
    c = cellpy.get(parts[:2], cycle_opening="charge", **KWARGS)
    assert c.append_raw(parts[2:]) == [parts[2].name]
    _assert_frames_identical(c, full)
    assert _directions(full)[0] == "DDD"


def test_append_raw_keeps_step_ir(tmp_path):
    parts = _split(tmp_path)
    full = cellpy.get(parts, cycle_opening="charge", **KWARGS).add_step_ir()
    c = cellpy.get(parts[:2], cycle_opening="charge", **KWARGS).add_step_ir()
    c.append_raw(parts[2:])
    _assert_frames_identical(c, full)


def test_batch_load_forwards_cycle_opening(renumbered, tmp_path, monkeypatch):
    import polars as pl

    from cellpy.batch import load
    from cellpy.batch.journal import FILENAME

    monkeypatch.chdir(tmp_path)
    frame = pl.DataFrame(
        {
            FILENAME: ["nw"],
            "raw_file_names": [str(NEWARE_UIO)],
            "instrument": ["neware_txt"],
            "model": ["UIO"],
            "cycle_mode": ["full_cell"],
        }
    )
    b = load(name="n", project="p", frame=frame, journal_dir=tmp_path, save_cellpy=False, cycle_opening="charge")
    cell = b.cells["nw"]
    assert cell.cycle_opening == "charge"
    assert _directions(cell) == _directions(renumbered)


def test_invalid_value_raises():
    c = CellpyCell()
    with pytest.raises(ValueError, match="cycle_opening must be"):
        c.cycle_opening = "rest"
    c.cycle_opening = " Discharge "
    assert c.cycle_opening == "discharge"


def test_legacy_schema_cell_refuses(tester_cell):
    c = CellpyCell(native_schema=False)
    c.set_instrument(instrument="neware_txt", model="UIO")
    c.from_raw(NEWARE_UIO)
    c.cycle_opening = "charge"
    with pytest.raises(ValueError, match="native-schema"):
        c.make_step_table()


def test_usteps_refuses_and_keeps_the_step_table(renumbered):
    steps = renumbered.data.steps.copy()
    with pytest.raises(ValueError, match="usteps"):
        renumbered.make_step_table(usteps=True)
    pd.testing.assert_frame_equal(renumbered.data.steps, steps)


def test_streaming_continuation_refuses(tmp_path):
    parts = _split(tmp_path)
    with pytest.raises(ValueError, match="cycle_opening"):
        streaming.build_cellpy_file(parts, tmp_path / "out.cellpy", cycle_opening="charge", **KWARGS)


def test_streaming_append_to_renumbered_file_refuses(renumbered, tmp_path):
    path = tmp_path / "renumbered.cellpy"
    renumbered.save(path)
    with pytest.raises(ValueError, match="cycle_opening"):
        streaming.append_to_cellpy_file(path, _split(tmp_path)[:1])


def test_streaming_append_of_recorded_files_is_a_noop(renumbered, tmp_path):
    path = tmp_path / "renumbered.cellpy"
    renumbered.save(path)
    assert streaming.append_to_cellpy_file(path, [NEWARE_UIO]) == []
