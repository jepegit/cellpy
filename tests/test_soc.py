"""Tests for derived SOC / Ah-balance summary columns (opt-in add_soc)."""

from __future__ import annotations

import os
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from cellpy.utils import soc as soc_mod


def _synthetic_summary(rows, *, test_id=None):
    """Build a minimal summary DataFrame from (cycle, Qch, Qdis) rows."""
    data = {
        "cycle_num": [r[0] for r in rows],
        "charge_capacity": [r[1] for r in rows],
        "discharge_capacity": [r[2] for r in rows],
    }
    if test_id is not None:
        data["test_id"] = test_id
    return pd.DataFrame(data)


def test_add_soc_to_summary_exact_synthetic():
    """Known Qch/Qdis sequence + nom → exact Ah balance and SOC %."""
    # Cycle 1: charge 50 from unknown mid → then deep DCH 64 + CH 64 (capacity check)
    # With first_full_state + discharge_then_charge, empty after cycle-2 discharge.
    summary = _synthetic_summary(
        [
            (1, 50.0, 0.0),
            (2, 64.0, 64.0),
            (3, 32.0, 0.0),  # charge to ~50%
        ]
    )
    out = soc_mod.add_soc_to_summary(summary, nom_cap_ah=64.0)
    # After cycle 2 discharge: empty. Cycle 2 start = 64 Ah (full), end = 64.
    assert out[soc_mod.AH_BALANCE_MIN].iloc[1] == pytest.approx(0.0)
    assert out[soc_mod.AH_BALANCE_END].iloc[1] == pytest.approx(64.0)
    assert out[soc_mod.SOC_END].iloc[1] == pytest.approx(100.0)
    # Cycle 3: start full, +32 → 150% unclamped? start=64, +32-0=96 → 150%
    assert out[soc_mod.SOC_END].iloc[2] == pytest.approx(150.0)
    assert out[soc_mod.SOC_START].iloc[2] == pytest.approx(100.0)


def test_empty_at_start_anchor():
    summary = _synthetic_summary([(1, 32.0, 0.0), (2, 0.0, 32.0)])
    out = soc_mod.add_soc_to_summary(
        summary, nom_cap_ah=64.0, anchor="empty_at_start"
    )
    assert out[soc_mod.AH_BALANCE_START].iloc[0] == pytest.approx(0.0)
    assert out[soc_mod.SOC_END].iloc[0] == pytest.approx(50.0)
    assert out[soc_mod.SOC_END].iloc[1] == pytest.approx(0.0)


def test_unclamped_soc_can_exceed_bounds():
    summary = _synthetic_summary([(1, 80.0, 0.0)])
    out = soc_mod.add_soc_to_summary(
        summary, nom_cap_ah=64.0, anchor="empty_at_start"
    )
    assert out[soc_mod.SOC_END].iloc[0] == pytest.approx(125.0)


def test_campaign_resets_per_test_id():
    """Ah balance must not leak across test_id windows."""
    a = _synthetic_summary([(1, 32.0, 0.0), (2, 0.0, 32.0)], test_id=1)
    b = _synthetic_summary([(1, 16.0, 0.0)], test_id=2)
    summary = pd.concat([a, b], ignore_index=True)
    out = soc_mod.add_soc_to_summary(
        summary, nom_cap_ah=64.0, anchor="empty_at_start"
    )
    # Test 1 ends empty; test 2 must start its own window at 0, not continue.
    t2 = out[out["test_id"] == 2]
    assert t2[soc_mod.AH_BALANCE_START].iloc[0] == pytest.approx(0.0)
    assert t2[soc_mod.SOC_END].iloc[0] == pytest.approx(25.0)
    explicit = soc_mod.add_soc_to_summary(summary, nom_cap_ah=64.0, anchor="empty_at_start", carry_across_tests=False)
    pd.testing.assert_frame_equal(explicit, out)


def test_carry_across_tests_continues_ah_balance():
    """One window in row order: the next test starts where the previous ended."""
    a = _synthetic_summary([(1, 32.0, 0.0)], test_id=1)
    b = _synthetic_summary([(1, 16.0, 0.0)], test_id=2)
    summary = pd.concat([a, b], ignore_index=True)
    out = soc_mod.add_soc_to_summary(summary, nom_cap_ah=64.0, anchor="empty_at_start", carry_across_tests=True)
    assert out.attrs["soc_carry_across_tests"] is True
    assert out[soc_mod.AH_BALANCE_END].iloc[0] == pytest.approx(32.0)
    t2 = out[out["test_id"] == 2]
    assert t2[soc_mod.AH_BALANCE_START].iloc[0] == pytest.approx(32.0)
    assert t2[soc_mod.AH_BALANCE_END].iloc[0] == pytest.approx(48.0)
    assert t2[soc_mod.SOC_END].iloc[0] == pytest.approx(75.0)


def test_carry_does_not_rezero_on_later_capacity_check():
    """Anchor once. A deep discharge in a later test does not snap back to 0."""
    # Test 1: deep discharge then a 32 Ah charge, so the window ends at 32 Ah.
    # Test 2: its own deep discharge + recharge. Resetting would re-anchor
    # that test to empty (min 0, start 64). Carrying keeps the 32 Ah offset,
    # so the discharge walks to -32 Ah.
    a = _synthetic_summary([(1, 0.0, 64.0), (2, 32.0, 0.0)], test_id=1)
    b = _synthetic_summary([(1, 64.0, 64.0)], test_id=2)
    summary = pd.concat([a, b], ignore_index=True)
    carried = soc_mod.add_soc_to_summary(summary, nom_cap_ah=64.0, carry_across_tests=True)
    reset = soc_mod.add_soc_to_summary(summary, nom_cap_ah=64.0)
    t2_carried = carried[carried["test_id"] == 2]
    t2_reset = reset[reset["test_id"] == 2]
    assert t2_carried[soc_mod.AH_BALANCE_START].iloc[0] == pytest.approx(32.0)
    assert t2_carried[soc_mod.AH_BALANCE_MIN].iloc[0] == pytest.approx(-32.0)
    assert t2_carried[soc_mod.AH_BALANCE_END].iloc[0] == pytest.approx(32.0)
    assert t2_reset[soc_mod.AH_BALANCE_MIN].iloc[0] == pytest.approx(0.0)
    assert t2_reset[soc_mod.AH_BALANCE_START].iloc[0] == pytest.approx(64.0)


def test_numeric_anchor_is_the_start_of_the_carried_window():
    """A number is the first row's Ah, not reapplied at each test_id."""
    a = _synthetic_summary([(1, 32.0, 0.0)], test_id=1)
    b = _synthetic_summary([(1, 0.0, 16.0)], test_id=2)
    summary = pd.concat([a, b], ignore_index=True)
    out = soc_mod.add_soc_to_summary(summary, nom_cap_ah=64.0, anchor=10.0, carry_across_tests=True)
    assert out[soc_mod.AH_BALANCE_START].iloc[0] == pytest.approx(10.0)
    assert out[soc_mod.AH_BALANCE_END].iloc[0] == pytest.approx(42.0)
    assert out[soc_mod.AH_BALANCE_START].iloc[1] == pytest.approx(42.0)
    assert out[soc_mod.AH_BALANCE_END].iloc[1] == pytest.approx(26.0)
    # Same number without carry is each test's own start.
    reset = soc_mod.add_soc_to_summary(summary, nom_cap_ah=64.0, anchor=10.0)
    assert reset[reset["test_id"] == 2][soc_mod.AH_BALANCE_START].iloc[0] == pytest.approx(10.0)


def test_carry_follows_row_order_when_cycle_numbers_repeat():
    """Do not sort by cycle. Repeated cycle numbers stay in life order."""
    a = _synthetic_summary([(1, 32.0, 0.0), (2, 0.0, 0.0)], test_id=1)
    b = _synthetic_summary([(1, 16.0, 0.0)], test_id=2)
    summary = pd.concat([a, b], ignore_index=True)
    out = soc_mod.add_soc_to_summary(summary, nom_cap_ah=64.0, anchor="empty_at_start", carry_across_tests=True)
    # Life order: +32, +0, +16. A cycle sort would run the second cycle-1
    # before cycle 2 and leave the cycle-2 row at 48 Ah.
    assert out[soc_mod.AH_BALANCE_END].tolist() == pytest.approx([32.0, 32.0, 48.0])


def test_default_make_summary_has_no_soc(cell):
    """Opt-in: plain make_summary / fixture cell must not gain SOC columns."""
    summary = cell.data.summary
    for name in soc_mod.SOC_SUMMARY_COLUMNS:
        assert name not in summary.columns


def test_add_soc_on_cell_fixture(cell):
    """add_soc works on the standard cell fixture without crashing."""
    # Ensure a usable absolute nom_cap.
    cell.nom_cap_specifics = "absolute"
    cell.data.nom_cap = 1.0  # Ah-scale relative to fixture capacities
    before_cols = set(cell.data.summary.columns)
    cell.add_soc(anchor="empty_at_start", carry_across_tests=True)
    for name in soc_mod.SOC_SUMMARY_COLUMNS:
        assert name in cell.data.summary.columns
    meta = cell.data.meta_test_dependent
    assert getattr(meta, soc_mod.SOC_META_CARRY) is True
    cell.refresh_after("nominal_capacity")
    assert getattr(cell.data.meta_test_dependent, soc_mod.SOC_META_CARRY) is True
    assert soc_mod.SOC_END in cell.data.summary.columns
    # Existing columns unchanged.
    assert before_cols.issubset(cell.data.summary.columns)
    # Anode cycle_mode must not break (MVP: no sign flip, still runs).
    cell.cycle_mode = "anode"
    cell.add_soc(anchor="empty_at_start")
    assert soc_mod.SOC_END in cell.data.summary.columns


def test_soc_column_names_are_stable():
    """Names live in cellpy.utils.soc until cellpy-core CycleCols adopts them.

    They are intentionally *not* on HeadersSummary yet — that class is
    parity-locked to cellpycore.legacy (test_core_settings_parity).
    """
    names = soc_mod.soc_column_names()
    assert names["soc_start"] == "soc_start"
    assert names["ah_balance_max"] == "ah_balance_max"
    assert set(names.values()) == set(soc_mod.SOC_SUMMARY_COLUMNS)


# --- Optional private PEC fixtures ------------------------------------------

_FIXTURE_CANDIDATES = [
    Path(os.environ["CELLPY_PEC_FIXTURES"])
    if os.environ.get("CELLPY_PEC_FIXTURES")
    else None,
    Path("/agent/repos/cellpy-pec-fixtures"),
    Path(__file__).resolve().parents[2] / "cellpy-pec-fixtures",
]
_PEC_ROOT = next(
    (
        p
        for p in _FIXTURE_CANDIDATES
        if p is not None and (p / "LGV_JP3_SK05A30027" / "pec01").is_dir()
    ),
    None,
)
_PEC01 = _PEC_ROOT / "LGV_JP3_SK05A30027" / "pec01" if _PEC_ROOT else None

needs_pec = pytest.mark.skipif(
    _PEC01 is None,
    reason="private cellpy-pec-fixtures not available "
    "(set CELLPY_PEC_FIXTURES or clone beside the repo)",
)


def _unzip_pec(name: str, dest: Path) -> Path:
    zpath = _PEC01 / f"{name}.csv.zip"
    assert zpath.is_file(), zpath
    csv_name = f"{name}.csv"
    out = dest / csv_name
    if not out.is_file():
        with zipfile.ZipFile(zpath) as zf:
            zf.extract(csv_name, path=dest)
    return out


@needs_pec
def test_pec_charact_13311_soc_sensible(tmp_path):
    """SK05A30027 characterisation: capacity checks near full; ends ~50% SOC."""
    import cellpy

    path = _unzip_pec("Test13311", tmp_path)
    c = cellpy.get(
        path,
        instrument="pec_csv",
        cycle_mode="full_cell",
        nominal_capacity="64.0 Ah",
        nom_cap_specifics="absolute",
        passthrough_columns=[],
    )
    assert "soc_end" not in c.data.summary.columns
    c.add_soc()
    s = c.data.summary.reset_index()
    # Cycles 2–4: capacity checks end near full after recharge.
    for i in (1, 2, 3):
        assert 90.0 <= s[soc_mod.SOC_END].iloc[i] <= 110.0
    # Cycle 2 min hits empty (anchor).
    assert s[soc_mod.AH_BALANCE_MIN].iloc[1] == pytest.approx(0.0, abs=0.05)
    # HPPC cycle ends near empty; final top-up ~50% SOC.
    assert -15.0 <= s[soc_mod.SOC_END].iloc[4] <= 15.0
    assert 40.0 <= s[soc_mod.SOC_END].iloc[5] <= 60.0


@needs_pec
def test_pec_cycling_13971_ends_near_half_soc(tmp_path):
    """Cycling file that stops mid-charge: last soc_end ≈ 50%."""
    import cellpy

    path = _unzip_pec("Test13971", tmp_path)
    c = cellpy.get(
        path,
        instrument="pec_csv",
        cycle_mode="full_cell",
        nominal_capacity="64.0 Ah",
        nom_cap_specifics="absolute",
        passthrough_columns=[],
    )
    c.add_soc()
    s = c.data.summary.reset_index()
    assert 40.0 <= float(s[soc_mod.SOC_END].iloc[-1]) <= 60.0


@needs_pec
def test_pec_campaign_merge_resets_per_test(tmp_path):
    """Campaign merge of two characterisation files: balance resets per test_id."""
    import cellpy
    from cellpy.readers.cellreader import merge_cells

    p1 = _unzip_pec("Test13311", tmp_path)
    p2 = _unzip_pec("Test13851", tmp_path)
    kwargs = dict(
        instrument="pec_csv",
        cycle_mode="full_cell",
        nominal_capacity="64.0 Ah",
        nom_cap_specifics="absolute",
        passthrough_columns=[],
    )
    c1 = cellpy.get(p1, **kwargs)
    c2 = cellpy.get(p2, **kwargs)
    merged = merge_cells([c1, c2], mode="campaign")
    if not getattr(merged.data, "has_summary", True) or merged.data.summary is None:
        merged.make_summary()
    # Campaign merge can leave an incomplete summary; rebuild to be safe.
    if soc_mod.SOC_END not in getattr(merged.data, "summary", pd.DataFrame()).columns:
        if "charge_capacity" not in merged.data.summary.columns:
            merged.make_summary()
    merged.add_soc()
    s = merged.data.summary.reset_index()
    assert "test_id" in s.columns
    by_test = list(s.groupby("test_id", sort=True))
    assert len(by_test) >= 2
    # Each test re-anchors independently: first capacity-check cycle has
    # mid-cycle empty ≈ 0 and ends near full.
    for _tid, g in by_test[:2]:
        assert g[soc_mod.AH_BALANCE_MIN].iloc[1] == pytest.approx(0.0, abs=0.1)
        assert 90.0 <= float(g[soc_mod.SOC_END].iloc[1]) <= 110.0
    # Explicit no-leak proof on synthetic data is in test_campaign_resets_per_test_id;
    # here both real characterisation files also keep their own last-cycle ~50% end.
    for _tid, g in by_test[:2]:
        assert 40.0 <= float(g[soc_mod.SOC_END].iloc[-1]) <= 60.0


@needs_pec
def test_pec_chunk_aligned_soc_matches_whole_file(tmp_path):
    """Chunked PEC read (cycle-aligned) yields the same SOC as whole-file."""
    import cellpy

    path = _unzip_pec("Test13311", tmp_path)
    kwargs = dict(
        instrument="pec_csv",
        cycle_mode="full_cell",
        nominal_capacity="64.0 Ah",
        nom_cap_specifics="absolute",
        passthrough_columns=[],
    )
    whole = cellpy.get(path, **kwargs)
    whole.add_soc()
    chunked = cellpy.get(path, chunk_rows=50_000, **kwargs)
    chunked.add_soc()
    cols = list(soc_mod.SOC_SUMMARY_COLUMNS)
    a = whole.data.summary.reset_index()[cols].to_numpy(dtype=float)
    b = chunked.data.summary.reset_index()[cols].to_numpy(dtype=float)
    np.testing.assert_allclose(a, b, rtol=0, atol=1e-9)
