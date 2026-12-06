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
    out = soc_mod.add_soc_to_summary(summary, nom_cap_ah=64.0, anchor="empty_at_start")
    assert out[soc_mod.AH_BALANCE_START].iloc[0] == pytest.approx(0.0)
    assert out[soc_mod.SOC_END].iloc[0] == pytest.approx(50.0)
    assert out[soc_mod.SOC_END].iloc[1] == pytest.approx(0.0)


def test_unclamped_soc_can_exceed_bounds():
    summary = _synthetic_summary([(1, 80.0, 0.0)])
    out = soc_mod.add_soc_to_summary(summary, nom_cap_ah=64.0, anchor="empty_at_start")
    assert out[soc_mod.SOC_END].iloc[0] == pytest.approx(125.0)


def test_campaign_resets_per_test_id():
    """Ah balance must not leak across test_id windows."""
    a = _synthetic_summary([(1, 32.0, 0.0), (2, 0.0, 32.0)], test_id=1)
    b = _synthetic_summary([(1, 16.0, 0.0)], test_id=2)
    summary = pd.concat([a, b], ignore_index=True)
    out = soc_mod.add_soc_to_summary(summary, nom_cap_ah=64.0, anchor="empty_at_start")
    # Test 1 ends empty; test 2 must start its own window at 0, not continue.
    t2 = out[out["test_id"] == 2]
    assert t2[soc_mod.AH_BALANCE_START].iloc[0] == pytest.approx(0.0)
    assert t2[soc_mod.SOC_END].iloc[0] == pytest.approx(25.0)
    explicit = soc_mod.add_soc_to_summary(
        summary, nom_cap_ah=64.0, anchor="empty_at_start", carry_across_tests=False
    )
    pd.testing.assert_frame_equal(explicit, out)


def test_carry_across_tests_continues_ah_balance():
    """One window in row order: the next test starts where the previous ended."""
    a = _synthetic_summary([(1, 32.0, 0.0)], test_id=1)
    b = _synthetic_summary([(1, 16.0, 0.0)], test_id=2)
    summary = pd.concat([a, b], ignore_index=True)
    out = soc_mod.add_soc_to_summary(
        summary, nom_cap_ah=64.0, anchor="empty_at_start", carry_across_tests=True
    )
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
    carried = soc_mod.add_soc_to_summary(
        summary, nom_cap_ah=64.0, carry_across_tests=True
    )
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
    out = soc_mod.add_soc_to_summary(
        summary, nom_cap_ah=64.0, anchor=10.0, carry_across_tests=True
    )
    assert out[soc_mod.AH_BALANCE_START].iloc[0] == pytest.approx(10.0)
    assert out[soc_mod.AH_BALANCE_END].iloc[0] == pytest.approx(42.0)
    assert out[soc_mod.AH_BALANCE_START].iloc[1] == pytest.approx(42.0)
    assert out[soc_mod.AH_BALANCE_END].iloc[1] == pytest.approx(26.0)
    # Same number without carry is each test's own start.
    reset = soc_mod.add_soc_to_summary(summary, nom_cap_ah=64.0, anchor=10.0)
    assert reset[reset["test_id"] == 2][soc_mod.AH_BALANCE_START].iloc[
        0
    ] == pytest.approx(10.0)


def test_carry_follows_row_order_when_cycle_numbers_repeat():
    """Do not sort by cycle. Repeated cycle numbers stay in life order."""
    a = _synthetic_summary([(1, 32.0, 0.0), (2, 0.0, 0.0)], test_id=1)
    b = _synthetic_summary([(1, 16.0, 0.0)], test_id=2)
    summary = pd.concat([a, b], ignore_index=True)
    out = soc_mod.add_soc_to_summary(
        summary, nom_cap_ah=64.0, anchor="empty_at_start", carry_across_tests=True
    )
    # Life order: +32, +0, +16. A cycle sort would run the second cycle-1
    # before cycle 2 and leave the cycle-2 row at 48 Ah.
    assert out[soc_mod.AH_BALANCE_END].tolist() == pytest.approx([32.0, 32.0, 48.0])


def test_missing_test_ids_are_not_dropped_without_carry():
    """A NaN test_id is its own window; rows are never lost from the summary."""
    rows = [(1, 32.0, 0.0), (2, 0.0, 16.0)]
    plain = _synthetic_summary(rows)
    all_nan = _synthetic_summary(rows, test_id=np.nan)
    out = soc_mod.add_soc_to_summary(all_nan, nom_cap_ah=64.0, anchor="empty_at_start")
    ref = soc_mod.add_soc_to_summary(plain, nom_cap_ah=64.0, anchor="empty_at_start")
    assert len(out) == len(all_nan)
    np.testing.assert_allclose(
        out[list(soc_mod.SOC_SUMMARY_COLUMNS)].to_numpy(dtype=float),
        ref[list(soc_mod.SOC_SUMMARY_COLUMNS)].to_numpy(dtype=float),
    )

    # Mixed: the NaN-id rows are a third window beside tests 1 and 2.
    a = _synthetic_summary(rows, test_id=1.0)
    b = _synthetic_summary([(1, 8.0, 0.0)], test_id=np.nan)
    c = _synthetic_summary([(1, 4.0, 0.0)], test_id=2.0)
    mixed = pd.concat([a, b, c], ignore_index=True)
    out = soc_mod.add_soc_to_summary(mixed, nom_cap_ah=64.0, anchor="empty_at_start")
    assert out.index.tolist() == mixed.index.tolist()
    assert out[soc_mod.AH_BALANCE_START].tolist() == pytest.approx(
        [0.0, 32.0, 0.0, 0.0]
    )
    assert out[soc_mod.AH_BALANCE_END].tolist() == pytest.approx([32.0, 16.0, 8.0, 4.0])


def test_numeric_anchor_survives_refresh(cell):
    """refresh_after rebuilds a numeric anchor at full precision."""
    cell.nom_cap_specifics = "absolute"
    cell.data.nom_cap = 0.0016
    cell.refresh_after("nominal_capacity")
    start_ah = 0.00123456789012345
    cell.add_soc(anchor=start_ah)
    stored = getattr(cell.data.meta_test_dependent, soc_mod.SOC_META_ANCHOR)
    assert stored.startswith("explicit:")
    assert float(stored.split(":", 1)[1]) == start_ah
    nom_before = getattr(cell.data.meta_test_dependent, soc_mod.SOC_META_NOM_CAP_AH)

    cell.data.nom_cap = 0.0032
    cell.refresh_after("nominal_capacity")
    summary = cell.data.summary
    assert summary[soc_mod.AH_BALANCE_START].iloc[0] == pytest.approx(
        start_ah, rel=1e-12
    )
    # Rebuilt with the new nominal (twice the old one), not left stale.
    nom_ah = getattr(cell.data.meta_test_dependent, soc_mod.SOC_META_NOM_CAP_AH)
    assert nom_ah == pytest.approx(2 * nom_before)
    assert summary[soc_mod.SOC_START].iloc[0] == pytest.approx(
        100.0 * start_ah / nom_ah, rel=1e-9
    )
    assert getattr(cell.data.meta_test_dependent, soc_mod.SOC_META_ANCHOR) == stored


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


# --- Re-anchoring (#1276) ----------------------------------------------------

NOM = 64.0
SURPLUS = 0.1  # Ah counted in per cycle that the cell did not keep


def _drifting(
    n_cycles=12, every=4, deep=60.0, partial=20.0, surplus=SURPLUS, deep_values=None
):
    """Deep discharge every ``every`` cycles (from cycle 1), a constant surplus per cycle."""
    rows = []
    k = 0
    for cycle in range(1, n_cycles + 1):
        if (cycle - 1) % every == 0:
            qd = deep_values[k] if deep_values is not None else deep
            k += 1
        else:
            qd = partial
        rows.append((cycle, qd + surplus, qd))
    return _synthetic_summary(rows)


def test_reanchor_deep_discharge_removes_linear_drift():
    summary = _drifting()
    plain = soc_mod.add_soc_to_summary(summary, nom_cap_ah=NOM)
    out = soc_mod.add_soc_to_summary(summary, nom_cap_ah=NOM, reanchor="deep_discharge")
    deep_rows = [0, 4, 8]
    # Without re-anchoring the empty point drifts up by the surplus of each stretch.
    assert plain[soc_mod.AH_BALANCE_MIN].iloc[deep_rows].tolist() == pytest.approx(
        [0.0, 0.4, 0.8]
    )
    assert soc_mod.AH_BALANCE_REANCHOR_OFFSET not in plain.columns
    # With it, every deep discharge lands on empty again.
    assert out[soc_mod.AH_BALANCE_MIN].iloc[deep_rows].tolist() == pytest.approx(
        [0.0, 0.0, 0.0]
    )
    offsets = out[soc_mod.AH_BALANCE_REANCHOR_OFFSET]
    # The first anchor is the initial first_full_state anchor: no correction.
    assert np.isnan(offsets.iloc[0])
    assert offsets.iloc[[4, 8]].tolist() == pytest.approx([4 * SURPLUS, 4 * SURPLUS])
    assert offsets.drop(index=deep_rows).isna().all()
    # The jump sits between the previous end and this start.
    start = out[soc_mod.AH_BALANCE_START]
    end = out[soc_mod.AH_BALANCE_END]
    assert start.iloc[4] == pytest.approx(end.iloc[3] - offsets.iloc[4])
    # Each row stays self-consistent.
    delta = summary["charge_capacity"] - summary["discharge_capacity"]
    np.testing.assert_allclose(end - start, delta)
    assert out.attrs["soc_reanchor"]["mode"] == "deep_discharge"
    assert out.attrs["soc_reanchor_rows"] == 3


def test_reanchor_none_is_unchanged():
    summary = _drifting()
    default = soc_mod.add_soc_to_summary(summary, nom_cap_ah=NOM)
    for off in (None, False, "none"):
        pd.testing.assert_frame_equal(
            soc_mod.add_soc_to_summary(summary, nom_cap_ah=NOM, reanchor=off), default
        )
    assert "soc_reanchor" not in default.attrs
    # A stale correction column from an earlier re-anchored run is dropped.
    reanchored = soc_mod.add_soc_to_summary(
        summary, nom_cap_ah=NOM, reanchor="deep_discharge"
    )
    again = soc_mod.add_soc_to_summary(reanchored, nom_cap_ah=NOM)
    assert soc_mod.AH_BALANCE_REANCHOR_OFFSET not in again.columns


def test_reanchor_after_relative_anchor_has_no_first_offset():
    summary = _drifting()
    out = soc_mod.add_soc_to_summary(
        summary, nom_cap_ah=NOM, anchor="none", reanchor="deep_discharge"
    )
    offsets = out[soc_mod.AH_BALANCE_REANCHOR_OFFSET]
    assert np.isnan(offsets.iloc[0])
    assert offsets.iloc[4] == pytest.approx(4 * SURPLUS)


def test_reanchor_with_start_anchor_reports_the_first_stretch():
    summary = _drifting()
    out = soc_mod.add_soc_to_summary(
        summary, nom_cap_ah=NOM, anchor=60.0, reanchor="deep_discharge"
    )
    # The numeric start sets 60 Ah at row 0's start; its discharge of 60 Ah
    # reaches 0, so the first re-anchor needs no correction.
    assert out[soc_mod.AH_BALANCE_REANCHOR_OFFSET].iloc[0] == pytest.approx(0.0)


def _campaign_sharing_cycle_numbers():
    """Two tests, cycles 1-4 each, deep discharge at cycle 3 of both."""
    rows = [(1, 20.1, 20.0), (2, 20.1, 20.0), (3, 60.1, 60.0), (4, 20.1, 20.0)]
    a = _synthetic_summary(rows, test_id=1)
    b = _synthetic_summary(rows, test_id=2)
    return pd.concat([a, b], ignore_index=True)


@pytest.mark.parametrize("carry", [True, False])
def test_reanchor_explicit_pairs_follow_the_test(carry):
    summary = _campaign_sharing_cycle_numbers()
    out = soc_mod.add_soc_to_summary(
        summary,
        nom_cap_ah=NOM,
        anchor="empty_at_start",
        carry_across_tests=carry,
        reanchor=[(2, 3)],
    )
    offsets = out[soc_mod.AH_BALANCE_REANCHOR_OFFSET]
    anchored = out.index[offsets.notna()].tolist()
    assert anchored == [6]  # test 2, cycle 3, not test 1, cycle 3 (row 2)
    assert out[soc_mod.AH_BALANCE_MIN].iloc[6] == pytest.approx(0.0)
    assert out[soc_mod.AH_BALANCE_MIN].iloc[2] != pytest.approx(0.0)
    # empty_at_start puts 0 Ah at the window start, so the count reads
    # (surplus so far - 60 Ah) at the anchor point; the offset is that value.
    if carry:
        assert offsets.iloc[6] == pytest.approx(6 * 0.1 - 60.0)
    else:
        # Test 2 starts its own window at 0 Ah.
        assert offsets.iloc[6] == pytest.approx(2 * 0.1 - 60.0)


def test_reanchor_none_pair_on_a_frame_without_test_id():
    summary = _drifting()
    out = soc_mod.add_soc_to_summary(summary, nom_cap_ah=NOM, reanchor=[(None, 5)])
    assert out[soc_mod.AH_BALANCE_REANCHOR_OFFSET].notna().tolist() == [
        i == 4 for i in range(12)
    ]
    assert out[soc_mod.AH_BALANCE_MIN].iloc[4] == pytest.approx(0.0)
    # Without test ids the frame is one test: a test_id is not checked
    # (an RPT block can carry the step-table id; same rule as cellpy.utils.rpt).
    same = soc_mod.add_soc_to_summary(summary, nom_cap_ah=NOM, reanchor=[(7, 5)])
    pd.testing.assert_series_equal(
        same[soc_mod.AH_BALANCE_REANCHOR_OFFSET],
        out[soc_mod.AH_BALANCE_REANCHOR_OFFSET],
    )
    # All-NaN ids: one test, with or without carry.
    summary["test_id"] = np.nan
    for carry in (True, False):
        same = soc_mod.add_soc_to_summary(
            summary, nom_cap_ah=NOM, carry_across_tests=carry, reanchor=[(7, 5)]
        )
        assert same[soc_mod.AH_BALANCE_MIN].iloc[4] == pytest.approx(0.0)


def test_reanchor_none_pair_names_the_test_without_an_id():
    """A missing test_id beside a real one is its own test (as in RPT blocks)."""
    rows = [(1, 20.1, 20.0), (2, 60.1, 60.0), (3, 20.1, 20.0)]
    a = _synthetic_summary(rows, test_id=1.0)
    b = _synthetic_summary(rows, test_id=np.nan)
    summary = pd.concat([a, b], ignore_index=True)
    out = soc_mod.add_soc_to_summary(
        summary, nom_cap_ah=NOM, carry_across_tests=True, reanchor=[(None, 2)]
    )
    anchored = out.index[out[soc_mod.AH_BALANCE_REANCHOR_OFFSET].notna()].tolist()
    assert anchored == [4]
    out = soc_mod.add_soc_to_summary(
        summary, nom_cap_ah=NOM, carry_across_tests=True, reanchor=[(1, 2), (None, 2)]
    )
    assert out[soc_mod.AH_BALANCE_MIN].iloc[[1, 4]].tolist() == pytest.approx(
        [0.0, 0.0]
    )


def test_reanchor_pairs_are_checked():
    campaign = _campaign_sharing_cycle_numbers()
    with pytest.raises(ValueError, match="ambiguous"):
        soc_mod.add_soc_to_summary(campaign, nom_cap_ah=NOM, reanchor=[(None, 3)])
    with pytest.raises(TypeError, match="bare cycle"):
        soc_mod.add_soc_to_summary(campaign, nom_cap_ah=NOM, reanchor=[3, 7])
    with pytest.raises(TypeError, match="bare cycle"):
        soc_mod.add_soc_to_summary(campaign, nom_cap_ah=NOM, reanchor=(2, 3))
    with pytest.warns(UserWarning, match=r"\(2, 9\)"):
        soc_mod.add_soc_to_summary(campaign, nom_cap_ah=NOM, reanchor=[(2, 3), (2, 9)])
    with pytest.raises(ValueError, match="needs the cell"):
        soc_mod.add_soc_to_summary(campaign, nom_cap_ah=NOM, reanchor="rpt")
    with pytest.raises(ValueError, match="Unknown reanchor"):
        soc_mod.add_soc_to_summary(campaign, nom_cap_ah=NOM, reanchor="every_cycle")
    with pytest.raises(ValueError, match="reference"):
        soc_mod.add_soc_to_summary(
            campaign,
            nom_cap_ah=NOM,
            reanchor="deep_discharge",
            reanchor_reference="best",
        )


def test_reanchor_fade_aware_reference_keeps_anchoring():
    # Deep discharges fade from 60 Ah to 42 Ah, below 0.85 * 64 = 54.4 Ah.
    fade = [60.0, 57.0, 54.0, 51.0, 48.0, 45.0, 42.0]
    summary = _drifting(n_cycles=28, every=4, deep_values=fade, partial=10.0)
    deep_rows = [0, 4, 8, 12, 16, 20, 24]

    def anchored(**kwargs):
        out = soc_mod.add_soc_to_summary(
            summary, nom_cap_ah=NOM, anchor="empty_at_start", **kwargs
        )
        return out.index[out[soc_mod.AH_BALANCE_REANCHOR_OFFSET].notna()].tolist(), out

    rows, _ = anchored(reanchor="deep_discharge")
    assert rows == [0, 4]  # nominal reference: stops once the cell fades
    for reference in ("previous", "rolling"):
        rows, out = anchored(reanchor="deep_discharge", reanchor_reference=reference)
        assert rows == deep_rows, reference
        assert out[soc_mod.AH_BALANCE_MIN].iloc[deep_rows].tolist() == pytest.approx(
            [0.0] * 7
        )
    # A partial cycle is never mistaken for a deep one.
    rows, _ = anchored(
        reanchor="deep_discharge", reanchor_reference="rolling", reanchor_window=2
    )
    assert rows == deep_rows
    # The fraction is a knob too: 0.6 of nominal reaches 42 Ah.
    rows, _ = anchored(reanchor="deep_discharge", reanchor_fraction=0.6)
    assert rows == deep_rows


def test_reanchor_min_gap_thins_full_depth_cycling():
    summary = _drifting(n_cycles=10, every=1)
    every = soc_mod.add_soc_to_summary(
        summary, nom_cap_ah=NOM, reanchor="deep_discharge"
    )
    assert every[soc_mod.AH_BALANCE_MIN].tolist() == pytest.approx([0.0] * 10)
    out = soc_mod.add_soc_to_summary(
        summary, nom_cap_ah=NOM, reanchor="deep_discharge", reanchor_min_gap=3
    )
    rows = out.index[out[soc_mod.AH_BALANCE_REANCHOR_OFFSET].notna()].tolist()
    assert rows == [3, 6, 9]  # row 0 is the initial anchor (NaN offset)
    assert out[soc_mod.AH_BALANCE_REANCHOR_OFFSET].iloc[rows].tolist() == pytest.approx(
        [0.3] * 3
    )


def test_reanchor_full_charge_sets_nominal_after_the_charge():
    summary = _drifting()
    out = soc_mod.add_soc_to_summary(summary, nom_cap_ah=NOM, reanchor="full_charge")
    deep_rows = [0, 4, 8]
    # discharge_then_charge: the charge block ends the cycle.
    assert out[soc_mod.AH_BALANCE_END].iloc[deep_rows].tolist() == pytest.approx(
        [NOM] * 3
    )
    assert out[soc_mod.SOC_END].iloc[deep_rows].tolist() == pytest.approx([100.0] * 3)
    # Row 0 is also the initial first_full_state anchor: no earlier scale,
    # so no correction there. Later stretches gain 4 x 0.1 Ah each.
    offsets = out[soc_mod.AH_BALANCE_REANCHOR_OFFSET]
    assert np.isnan(offsets.iloc[0])
    assert offsets.iloc[[4, 8]].tolist() == pytest.approx([0.4, 0.4])
    # Explicit pairs can target full as well.
    out = soc_mod.add_soc_to_summary(
        summary, nom_cap_ah=NOM, reanchor=[(None, 5)], reanchor_state="full"
    )
    assert out[soc_mod.AH_BALANCE_END].iloc[4] == pytest.approx(NOM)


def test_reanchor_charge_then_discharge_places_empty_at_cycle_end():
    rows = [(1, 60.1, 60.0), (2, 20.1, 20.0), (3, 60.1, 60.0)]
    summary = _synthetic_summary(rows)
    out = soc_mod.add_soc_to_summary(
        summary,
        nom_cap_ah=NOM,
        cycle_order="charge_then_discharge",
        reanchor="deep_discharge",
    )
    assert out[soc_mod.AH_BALANCE_END].iloc[[0, 2]].tolist() == pytest.approx(
        [0.0, 0.0]
    )
    # Cycle 1 ends empty; cycles 2 and 3 each add 0.1 Ah before the next empty point.
    assert out[soc_mod.AH_BALANCE_REANCHOR_OFFSET].iloc[2] == pytest.approx(0.2)


def test_reanchor_settings_round_trip():
    settings = soc_mod.resolve_reanchor(
        [(1, 5), (None, 7)],
        state="full",
        fraction=0.8,
        reference="rolling",
        window=4,
        min_gap=2,
    )
    assert settings.mode == "explicit"
    assert soc_mod.ReanchorSettings.from_json(settings.to_json()) == settings
    assert soc_mod.resolve_reanchor(settings.to_json()) == settings
    assert soc_mod.resolve_reanchor(settings) is settings
    rpt = soc_mod.resolve_reanchor("rpt:lab_45c", rpt_role="pulse")
    assert (rpt.mode, rpt.rpt, rpt.rpt_role) == ("rpt", "lab_45c", "pulse")
    assert soc_mod.resolve_reanchor("rpt").rpt == "default"
    assert soc_mod.ReanchorSettings.from_json(rpt.to_json()) == rpt
    with pytest.raises(ValueError, match="min_gap"):
        soc_mod.resolve_reanchor("deep_discharge", min_gap=0)


def _absolute_cell(cell):
    cell.nom_cap_specifics = "absolute"
    cell.data.nom_cap = 0.0016  # Ah, about one fixture cycle
    cell.refresh_after("nominal_capacity")
    return cell


def test_add_soc_reanchor_is_kept_by_refresh(cell):
    cell = _absolute_cell(cell)
    cell.add_soc(
        anchor="empty_at_start",
        carry_across_tests=True,
        reanchor="deep_discharge",
        reanchor_min_gap=4,
    )
    meta = cell.data.meta_test_dependent
    stored = soc_mod.ReanchorSettings.from_json(
        getattr(meta, soc_mod.SOC_META_REANCHOR)
    )
    assert (stored.mode, stored.min_gap) == ("deep_discharge", 4)
    assert getattr(meta, soc_mod.SOC_META_CYCLE_ORDER) == "discharge_then_charge"
    summary = cell.data.summary
    assert soc_mod.AH_BALANCE_REANCHOR_OFFSET in summary.columns
    assert summary[soc_mod.AH_BALANCE_REANCHOR_OFFSET].notna().any()
    before = summary[soc_mod.AH_BALANCE_REANCHOR_OFFSET].notna().tolist()
    cell.data.nom_cap = 0.0017
    cell.refresh_after("nominal_capacity")
    summary = cell.data.summary
    assert soc_mod.AH_BALANCE_REANCHOR_OFFSET in summary.columns
    assert summary[soc_mod.AH_BALANCE_REANCHOR_OFFSET].notna().tolist() == before
    assert getattr(cell.data.meta_test_dependent, soc_mod.SOC_META_CARRY) is True
    # A direct call without reanchor turns it off and clears the column.
    cell.add_soc()
    assert soc_mod.AH_BALANCE_REANCHOR_OFFSET not in cell.data.summary.columns
    assert getattr(cell.data.meta_test_dependent, soc_mod.SOC_META_REANCHOR) is None


def _fixture_rpt():
    """The fixture runs cycles 1-3 at 0.043 C and the rest at 0.085 C."""
    from cellpy.utils.rpt import ReferencePerformanceTest, RptRole

    return ReferencePerformanceTest(
        name="fixture_slow",
        temperature=None,
        rate_tolerance=0.002,
        roles=(RptRole(name="capacity", charge_rate=0.043, discharge_rate=0.043),),
    )


def test_add_soc_reanchor_on_rpt_blocks(cell):
    """RPT matching and the SoC scale come from the same nominal capacity."""
    from cellpy.utils.rpt import find_rpt_blocks

    recipe = _fixture_rpt()
    blocks = find_rpt_blocks(cell, recipe)
    assert [(b.test_id, b.roles["capacity"]) for b in blocks] == [(0, 3)]
    cell.add_soc(anchor="none", reanchor=recipe)
    summary = cell.data.summary
    row = summary.index[summary[cell.schema.summary.cycle_num] == 3][0]
    assert summary.loc[row, soc_mod.AH_BALANCE_MIN] == pytest.approx(0.0)
    assert (
        summary[soc_mod.AH_BALANCE_REANCHOR_OFFSET].isna().all()
    )  # first anchor after "none"
    stored = soc_mod.ReanchorSettings.from_json(
        getattr(cell.data.meta_test_dependent, soc_mod.SOC_META_REANCHOR)
    )
    assert stored.mode == "rpt" and stored.rpt["name"] == "fixture_slow"

    # Doubling the nominal halves step c_rate: cycles 1-3 now run at about
    # 0.021 C and cycles 4-17 at about 0.043 C. The refresh re-resolves the
    # recipe on the new c_rate, so the anchor moves to the last cycle of the
    # new block (17) with the SoC scale.
    cell.data.nom_cap = 2 * cell.data.nom_cap
    cell.refresh_after("nominal_capacity")
    assert [
        (b.test_id, b.roles["capacity"]) for b in find_rpt_blocks(cell, recipe)
    ] == [(0, 17)]
    summary = cell.data.summary
    row_17 = summary.index[summary[cell.schema.summary.cycle_num] == 17][0]
    assert summary.loc[row, soc_mod.AH_BALANCE_MIN] != pytest.approx(0.0)
    assert summary.loc[row_17, soc_mod.AH_BALANCE_MIN] == pytest.approx(0.0)

    # Tripled, nothing runs near 0.043 C: no block, no anchor.
    cell.data.nom_cap = 1.5 * cell.data.nom_cap
    with pytest.warns(UserWarning, match="matched no blocks"):
        cell.refresh_after("nominal_capacity")
    summary = cell.data.summary
    assert summary.loc[row_17, soc_mod.AH_BALANCE_MIN] != pytest.approx(0.0)


def test_add_soc_rpt_with_a_different_nom_cap_warns(cell):
    cell = _absolute_cell(cell)
    with pytest.warns(UserWarning, match="same value"):
        cell.add_soc(
            reanchor=_fixture_rpt(), nom_cap=0.003, nom_cap_specifics="absolute"
        )
    with pytest.raises(ValueError, match="no role"):
        cell.add_soc(reanchor=_fixture_rpt(), reanchor_rpt_role="pulse")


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
