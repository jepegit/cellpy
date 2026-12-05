"""Derived state-of-charge (SOC) and Ah-balance summary columns.

Coulomb-count SOC from per-cycle charge/discharge Ah and a nominal reference.
Opt-in only — call `CellpyCell.add_soc` (or `add_soc_to_summary`) after
`make_summary`. Default `make_summary` output is unchanged.

MVP rules (see Project ``docs/cellpy-soc-column-scope.md``):

* Columns: ``soc_start``, ``soc_end``, ``ah_balance_start``, ``ah_balance_end``,
  ``ah_balance_max``, ``ah_balance_min``.
* Balance window resets per ``test_id`` (campaign merge) unless
  ``carry_across_tests=True``, which uses one window in summary row order
  and anchors once (a later capacity check does not re-zero).
* Reference: absolute nominal capacity only (``nom_cap_abs``), in Ah.
* SOC is unclamped percent (``100 * Ah_balance / nom_cap_abs``); can be <0 or >100.
* Ah-balance columns are always in Ah.
* Default anchor: ``first_full_state`` — first cycle whose discharge is about
  one nominal capacity (capacity-check deep discharge) sets the Ah balance
  to empty (0 Ah) **after that discharge** (mid-cycle), then the following
  charge continues the count. Explicit ``anchor=`` overrides.
* No half-cell / ``cycle_mode`` sign flip in this MVP (full-cell sign:
  charge increases balance, discharge decreases).
* Intra-cycle max/min use a discharge-then-charge walk on the summary
  capacities by default (common commercial full-cell capacity-check order;
  pulse-block extrema are still only approximate).
"""

from __future__ import annotations

import logging
from typing import Mapping, Optional, Union

import numpy as np
import pandas as pd

_logger = logging.getLogger(__name__)

# Cellpy-only summary column names (core CycleCols adoption comes later).
SOC_START = "soc_start"
SOC_END = "soc_end"
AH_BALANCE_START = "ah_balance_start"
AH_BALANCE_END = "ah_balance_end"
AH_BALANCE_MAX = "ah_balance_max"
AH_BALANCE_MIN = "ah_balance_min"

SOC_SUMMARY_COLUMNS: tuple[str, ...] = (
    SOC_START,
    SOC_END,
    AH_BALANCE_START,
    AH_BALANCE_END,
    AH_BALANCE_MAX,
    AH_BALANCE_MIN,
)

# Meta keys recorded on the cell when SOC is added.
SOC_META_REFERENCE = "soc_reference"
SOC_META_ANCHOR = "soc_anchor"
SOC_META_NOM_CAP_AH = "soc_nom_cap_ah"
SOC_META_CARRY = "soc_carry_across_tests"

ANCHOR_FIRST_FULL_STATE = "first_full_state"
ANCHOR_EMPTY_AT_START = "empty_at_start"
ANCHOR_FULL_AT_START = "full_at_start"
ANCHOR_FIRST_EMPTY = "first_empty"
ANCHOR_NONE = "none"

_KNOWN_ANCHORS = frozenset(
    {
        ANCHOR_FIRST_FULL_STATE,
        ANCHOR_EMPTY_AT_START,
        ANCHOR_FULL_AT_START,
        ANCHOR_FIRST_EMPTY,
        ANCHOR_NONE,
        "relative",  # alias of none
    }
)

# Fraction of nom_cap that counts as a deep / capacity-check discharge.
DEFAULT_DEEP_DISCHARGE_FRACTION = 0.85


def _as_float_series(values) -> pd.Series:
    return pd.to_numeric(values, errors="coerce").astype(float).fillna(0.0)


def _resolve_anchor_name(anchor: Union[str, float, int, None]) -> Union[str, float]:
    if anchor is None:
        return ANCHOR_FIRST_FULL_STATE
    if isinstance(anchor, (int, float)) and not isinstance(anchor, bool):
        return float(anchor)
    name = str(anchor).strip().lower()
    if name == "relative":
        return ANCHOR_NONE
    if name in _KNOWN_ANCHORS:
        return name
    raise ValueError(
        f"Unknown SOC anchor {anchor!r}; expected one of "
        f"{sorted(_KNOWN_ANCHORS)} or a numeric start Ah-balance"
    )


def _find_first_full_state_index(
    q_charge: pd.Series,
    q_discharge: pd.Series,
    nom_cap_ah: float,
    *,
    deep_fraction: float = DEFAULT_DEEP_DISCHARGE_FRACTION,
) -> tuple[Optional[int], float]:
    """Locate the first known empty/full state in a test window.

    Design wording: after the first deep discharge that looks like a capacity
    check (discharge ≈ nominal), set SOC ≈ 0. If no such discharge exists,
    fall back to the first charge ≈ nominal and treat that cycle end as full.
    """
    if not np.isfinite(nom_cap_ah) or nom_cap_ah <= 0:
        return None, 0.0
    threshold = deep_fraction * nom_cap_ah
    for i, (qc, qd) in enumerate(zip(q_charge.to_numpy(), q_discharge.to_numpy())):
        if qd >= threshold:
            return i, 0.0  # empty at end of this cycle
    for i, (qc, qd) in enumerate(zip(q_charge.to_numpy(), q_discharge.to_numpy())):
        if qc >= threshold:
            return i, float(nom_cap_ah)  # full at end of this cycle
    return None, 0.0


CYCLE_ORDER_DISCHARGE_THEN_CHARGE = "discharge_then_charge"
CYCLE_ORDER_CHARGE_THEN_DISCHARGE = "charge_then_discharge"


def _mid_and_extrema(
    start: float,
    q_charge: float,
    q_discharge: float,
    end: float,
    cycle_order: str,
) -> tuple[float, float, float]:
    """Return (mid_point_ah, max_ah, min_ah) for one cycle.

    ``mid_point_ah`` is the Ah balance after the first directional block
    (after discharge for ``discharge_then_charge``, after charge otherwise).
    """
    if cycle_order == CYCLE_ORDER_CHARGE_THEN_DISCHARGE:
        mid = start + q_charge
    else:
        mid = start - q_discharge
    points = (start, mid, end)
    return float(mid), float(np.nanmax(points)), float(np.nanmin(points))


def _soc_block(
    frame: pd.DataFrame,
    *,
    charge_col: str,
    discharge_col: str,
    nom_cap_ah: float,
    to_ah_factor: float,
    anchor: Union[str, float],
    deep_fraction: float,
    cycle_order: str,
) -> pd.DataFrame:
    """Compute SOC / Ah-balance columns for one already-sorted test window."""
    out = frame.copy()
    n = len(out)
    empty = {
        SOC_START: np.full(n, np.nan),
        SOC_END: np.full(n, np.nan),
        AH_BALANCE_START: np.full(n, np.nan),
        AH_BALANCE_END: np.full(n, np.nan),
        AH_BALANCE_MAX: np.full(n, np.nan),
        AH_BALANCE_MIN: np.full(n, np.nan),
    }
    if n == 0 or not np.isfinite(nom_cap_ah) or nom_cap_ah <= 0:
        for key, values in empty.items():
            out[key] = values
        return out

    q_charge = _as_float_series(out[charge_col]) * float(to_ah_factor)
    q_discharge = _as_float_series(out[discharge_col]) * float(to_ah_factor)
    delta = q_charge - q_discharge

    # Relative running balance assuming start-of-window Ah = 0.
    relative_end = delta.cumsum()
    relative_start = relative_end.shift(1)
    relative_start.iloc[0] = 0.0

    if isinstance(anchor, float):
        offset = float(anchor) - float(relative_start.iloc[0])
        anchor_label = f"explicit:{anchor:g}"
    elif anchor in (ANCHOR_NONE,):
        offset = 0.0
        anchor_label = ANCHOR_NONE
    elif anchor == ANCHOR_EMPTY_AT_START:
        offset = 0.0 - float(relative_start.iloc[0])
        anchor_label = ANCHOR_EMPTY_AT_START
    elif anchor == ANCHOR_FULL_AT_START:
        offset = float(nom_cap_ah) - float(relative_start.iloc[0])
        anchor_label = ANCHOR_FULL_AT_START
    elif anchor in (ANCHOR_FIRST_EMPTY, ANCHOR_FIRST_FULL_STATE):
        # Design: after the first deep discharge ≈ nom, set SOC ≈ 0 at that
        # empty point (mid-cycle for discharge-then-charge capacity checks).
        charge_for_search = (
            q_charge * 0.0 if anchor == ANCHOR_FIRST_EMPTY else q_charge
        )
        idx, target = _find_first_full_state_index(
            charge_for_search,
            q_discharge,
            nom_cap_ah,
            deep_fraction=deep_fraction,
        )
        # Prefer empty (deep discharge) for first_full_state; full-charge
        # fallback only when no deep discharge exists.
        if idx is None:
            _logger.info(
                "SOC: no %s found (nom_cap_ah=%s); using relative Ah-balance from 0",
                anchor,
                nom_cap_ah,
            )
            offset = 0.0
            anchor_label = ANCHOR_NONE
        elif target == 0.0:
            # Empty after the discharge block of this cycle.
            rel_start = float(relative_start.iloc[idx])
            qd = float(q_discharge.iloc[idx])
            qc = float(q_charge.iloc[idx])
            if cycle_order == CYCLE_ORDER_CHARGE_THEN_DISCHARGE:
                # empty at cycle end if discharge finishes the cycle
                rel_empty = rel_start + qc - qd
            else:
                rel_empty = rel_start - qd
            offset = float(target) - rel_empty
            anchor_label = f"{anchor}:cycle_row={idx}:target_ah={target:g}"
        else:
            # Full at end of first near-nominal charge (no deep discharge).
            offset = float(target) - float(relative_end.iloc[idx])
            anchor_label = f"{anchor}:cycle_row={idx}:target_ah={target:g}"
    else:
        raise ValueError(f"Unhandled SOC anchor {anchor!r}")

    ah_start = relative_start + offset
    ah_end = relative_end + offset

    ah_max = np.empty(n, dtype=float)
    ah_min = np.empty(n, dtype=float)
    for i in range(n):
        _mid, mx, mn = _mid_and_extrema(
            float(ah_start.iloc[i]),
            float(q_charge.iloc[i]),
            float(q_discharge.iloc[i]),
            float(ah_end.iloc[i]),
            cycle_order,
        )
        ah_max[i] = mx
        ah_min[i] = mn

    scale = 100.0 / float(nom_cap_ah)
    out[AH_BALANCE_START] = ah_start.to_numpy()
    out[AH_BALANCE_END] = ah_end.to_numpy()
    out[AH_BALANCE_MAX] = ah_max
    out[AH_BALANCE_MIN] = ah_min
    out[SOC_START] = ah_start.to_numpy() * scale
    out[SOC_END] = ah_end.to_numpy() * scale
    out.attrs["soc_anchor_resolved"] = anchor_label
    return out


def add_soc_to_summary(
    summary: pd.DataFrame,
    nom_cap_ah: float,
    *,
    charge_col: str = "charge_capacity",
    discharge_col: str = "discharge_capacity",
    test_id_col: str = "test_id",
    anchor: Union[str, float, None] = None,
    deep_discharge_fraction: float = DEFAULT_DEEP_DISCHARGE_FRACTION,
    to_ah_factor: float = 1.0,
    cycle_order: str = CYCLE_ORDER_DISCHARGE_THEN_CHARGE,
    carry_across_tests: bool = False,
) -> pd.DataFrame:
    """Add SOC / Ah-balance columns to a summary DataFrame.

    Args:
        summary: One row per cycle (already built by ``make_summary``).
        nom_cap_ah: Absolute nominal capacity in Ah.
        charge_col / discharge_col: Summary capacity column names (tester units
            unless ``to_ah_factor`` converts them).
        test_id_col: When present, balance resets per test (campaign merge)
            unless ``carry_across_tests`` is true.
        anchor: ``first_full_state`` (default), ``empty_at_start``,
            ``full_at_start``, ``first_empty``, ``none``/``relative``, or a
            numeric start-of-window Ah balance. A number is the Ah balance of
            the first row of the window (the whole frame when carrying, each
            test when not). It is the manual override for a known starting
            state of charge. A later capacity check does not re-zero when
            carrying: the anchor runs once.
        carry_across_tests: Default false. When true, ignore ``test_id``
            splits and cumulate in the frame's current row order, anchoring
            once. Continuation of one test is already a single ``test_id``;
            the flag does not change that path. Does not touch raw capacity.
        deep_discharge_fraction: Fraction of ``nom_cap_ah`` that counts as the
            first deep / capacity-check discharge for ``first_full_state``.
        to_ah_factor: Multiply summary capacities by this to get Ah
            (1.0 when capacities are already Ah).
        cycle_order: ``discharge_then_charge`` (default) or
            ``charge_then_discharge`` — used for mid-cycle empty anchoring and
            Ah max/min within a cycle.

    Returns:
        Copy of ``summary`` with the SOC columns filled.
    """
    if summary is None or getattr(summary, "empty", True):
        raise ValueError("add_soc_to_summary: summary is empty")
    for col in (charge_col, discharge_col):
        if col not in summary.columns:
            raise ValueError(
                f"add_soc_to_summary: missing {col!r} in summary columns "
                f"{list(summary.columns)}"
            )
    if cycle_order not in (
        CYCLE_ORDER_DISCHARGE_THEN_CHARGE,
        CYCLE_ORDER_CHARGE_THEN_DISCHARGE,
    ):
        raise ValueError(
            f"add_soc_to_summary: unknown cycle_order {cycle_order!r}; "
            f"expected {CYCLE_ORDER_DISCHARGE_THEN_CHARGE!r} or "
            f"{CYCLE_ORDER_CHARGE_THEN_DISCHARGE!r}"
        )

    resolved = _resolve_anchor_name(anchor)
    block_kwargs = dict(
        charge_col=charge_col,
        discharge_col=discharge_col,
        nom_cap_ah=float(nom_cap_ah),
        to_ah_factor=float(to_ah_factor),
        anchor=resolved,
        deep_fraction=float(deep_discharge_fraction),
        cycle_order=cycle_order,
    )
    # One window in the frame's row order. Do not sort by cycle: campaign
    # merges with renumber_cycles=False repeat cycle numbers across tests.
    if carry_across_tests or test_id_col not in summary.columns:
        result = _soc_block(summary, **block_kwargs)
    else:
        parts = [
            _soc_block(group, **block_kwargs)
            for _, group in summary.groupby(test_id_col, sort=False)
        ]
        result = pd.concat(parts).sort_index() if parts else summary.copy()
    result.attrs["soc_carry_across_tests"] = bool(carry_across_tests)
    return result


def soc_column_names() -> Mapping[str, str]:
    """Stable mapping of logical names → on-frame summary column strings."""
    return {
        "soc_start": SOC_START,
        "soc_end": SOC_END,
        "ah_balance_start": AH_BALANCE_START,
        "ah_balance_end": AH_BALANCE_END,
        "ah_balance_max": AH_BALANCE_MAX,
        "ah_balance_min": AH_BALANCE_MIN,
    }
