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

Re-anchoring (opt-in, #1276): ``reanchor=`` resets the balance at more
than one point, so a long carried campaign does not drift. Sources are a
deep-discharge detector, a full-charge detector, explicit
``(test_id, cycle)`` pairs, or (on ``CellpyCell.add_soc``) the capacity
cycle of each block of a reference performance test. Each re-anchor
writes the size of the correction to ``ah_balance_reanchor_offset``. The
default ``reanchor=None`` anchors once, as before.
"""

from __future__ import annotations

import json
import logging
import math
import warnings
from dataclasses import dataclass
from typing import Any, Mapping, Optional, Sequence, Union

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
SOC_META_REANCHOR = "soc_reanchor"
SOC_META_CYCLE_ORDER = "soc_cycle_order"
SOC_META_DEEP_FRACTION = "soc_deep_discharge_fraction"

# Written only when re-anchoring is on (#1276).
AH_BALANCE_REANCHOR_OFFSET = "ah_balance_reanchor_offset"
SOC_REANCHOR_COLUMNS: tuple[str, ...] = (AH_BALANCE_REANCHOR_OFFSET,)

ANCHOR_FIRST_FULL_STATE = "first_full_state"
ANCHOR_EMPTY_AT_START = "empty_at_start"
ANCHOR_FULL_AT_START = "full_at_start"
ANCHOR_FIRST_EMPTY = "first_empty"
ANCHOR_NONE = "none"
# Label prefix of a numeric anchor in the stored ``soc_anchor`` meta.
ANCHOR_EXPLICIT_PREFIX = "explicit"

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

# Re-anchor sources.
REANCHOR_DEEP_DISCHARGE = "deep_discharge"
REANCHOR_FULL_CHARGE = "full_charge"
REANCHOR_EXPLICIT = "explicit"
REANCHOR_RPT = "rpt"
_REANCHOR_MODES = frozenset(
    {REANCHOR_DEEP_DISCHARGE, REANCHOR_FULL_CHARGE, REANCHOR_EXPLICIT, REANCHOR_RPT}
)
_REANCHOR_OFF = frozenset({"", "none", "off"})

# State the balance is set to at a re-anchor.
REANCHOR_STATE_EMPTY = "empty"
REANCHOR_STATE_FULL = "full"
_REANCHOR_STATES = frozenset({REANCHOR_STATE_EMPTY, REANCHOR_STATE_FULL})

# Detector threshold reference.
REANCHOR_REFERENCE_NOMINAL = "nominal"
REANCHOR_REFERENCE_PREVIOUS = "previous"
REANCHOR_REFERENCE_ROLLING = "rolling"
_REANCHOR_REFERENCES = frozenset(
    {
        REANCHOR_REFERENCE_NOMINAL,
        REANCHOR_REFERENCE_PREVIOUS,
        REANCHOR_REFERENCE_ROLLING,
    }
)
DEFAULT_REANCHOR_WINDOW = 3
DEFAULT_REANCHOR_MIN_GAP = 1
DEFAULT_REANCHOR_RPT_ROLE = "capacity"

_STATE_COLUMN = "__soc_reanchor_state__"


def _as_pair_part(value: Any, what: str, *, allow_none: bool) -> Optional[int]:
    if value is None and allow_none:
        return None
    if isinstance(value, bool):
        raise TypeError(f"reanchor pair {what} must be a whole number, got {value!r}")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise TypeError(
            f"reanchor pair {what} must be a whole number, got {value!r}"
        ) from None
    if not math.isfinite(number) or number != int(number):
        raise TypeError(f"reanchor pair {what} must be a whole number, got {value!r}")
    return int(number)


def _as_pairs(values: Any) -> tuple[tuple[Optional[int], int], ...]:
    """Normalise explicit anchors to ``((test_id, cycle), ...)``."""
    if isinstance(values, (str, bytes)) or not isinstance(
        values, (Sequence, np.ndarray, pd.Index, set, frozenset)
    ):
        raise TypeError(
            f"reanchor pairs must be a sequence of (test_id, cycle), got {type(values).__name__}"
        )
    pairs: list[tuple[Optional[int], int]] = []
    for item in values:
        if (
            isinstance(item, (str, bytes))
            or not isinstance(item, (Sequence, np.ndarray))
            or len(item) != 2
        ):
            raise TypeError(
                "reanchor takes (test_id, cycle) pairs, not bare cycle numbers "
                f"(got {item!r}). Use (None, cycle) when the summary has no "
                "test_id; wrap a single pair in a list."
            )
        test_id = _as_pair_part(item[0], "test_id", allow_none=True)
        cycle: Any = _as_pair_part(item[1], "cycle", allow_none=False)
        pairs.append((test_id, cycle))
    return tuple(pairs)


@dataclass(frozen=True)
class ReanchorSettings:
    """How ``add_soc`` re-anchors the Ah balance (#1276).

    Build it with `resolve_reanchor` or pass one as ``reanchor=``.
    A passed instance is used as is; the ``reanchor_*`` keyword knobs only
    shape the string and pair forms.

    Attributes:
        mode: ``"deep_discharge"``, ``"full_charge"``, ``"explicit"`` or
            ``"rpt"`` (``rpt`` needs the cell, so only
            ``CellpyCell.add_soc`` takes it).
        pairs: ``(test_id, cycle)`` anchors for ``explicit``.
        state: ``"empty"`` or ``"full"``. ``None`` means ``full`` for
            ``full_charge`` and ``empty`` otherwise.
        fraction: Detector threshold as a fraction of the reference.
        reference: ``"nominal"`` (fixed nominal capacity), ``"previous"``
            (the last detected capacity) or ``"rolling"`` (median of the
            last ``window`` detected capacities). The fade-aware ones use
            nominal for the first detection.
        window: Number of detected capacities in the ``rolling`` median.
        min_gap: Minimum distance in summary rows from one detected anchor
            to the next (1 allows every row).
        rpt: Recipe name or recipe dict for ``rpt``.
        rpt_role: The recipe role whose chosen cycle is the anchor.
    """

    mode: str
    pairs: tuple[tuple[Optional[int], int], ...] = ()
    state: Optional[str] = None
    fraction: float = DEFAULT_DEEP_DISCHARGE_FRACTION
    reference: str = REANCHOR_REFERENCE_NOMINAL
    window: int = DEFAULT_REANCHOR_WINDOW
    min_gap: int = DEFAULT_REANCHOR_MIN_GAP
    rpt: Union[str, Mapping[str, Any], None] = None
    rpt_role: str = DEFAULT_REANCHOR_RPT_ROLE

    def __post_init__(self) -> None:
        mode = str(self.mode).strip().lower()
        if mode not in _REANCHOR_MODES:
            raise ValueError(
                f"Unknown reanchor mode {self.mode!r}; expected one of {sorted(_REANCHOR_MODES)}"
            )
        object.__setattr__(self, "mode", mode)
        object.__setattr__(self, "pairs", _as_pairs(self.pairs))
        if self.state is not None:
            state = str(self.state).strip().lower()
            if state not in _REANCHOR_STATES:
                raise ValueError(
                    f"Unknown reanchor state {self.state!r}; expected 'empty' or 'full'"
                )
            object.__setattr__(self, "state", state)
        fraction = float(self.fraction)
        if not math.isfinite(fraction) or fraction <= 0:
            raise ValueError(
                f"reanchor fraction must be a positive number, got {self.fraction!r}"
            )
        object.__setattr__(self, "fraction", fraction)
        reference = str(self.reference).strip().lower()
        if reference not in _REANCHOR_REFERENCES:
            raise ValueError(
                f"Unknown reanchor reference {self.reference!r}; expected one of {sorted(_REANCHOR_REFERENCES)}"
            )
        object.__setattr__(self, "reference", reference)
        for name in ("window", "min_gap"):
            value = getattr(self, name)
            if isinstance(value, bool) or int(value) != value or int(value) < 1:
                raise ValueError(
                    f"reanchor {name} must be a whole number >= 1, got {value!r}"
                )
            object.__setattr__(self, name, int(value))
        if mode == REANCHOR_RPT:
            if self.rpt is None:
                object.__setattr__(self, "rpt", "default")
            if not str(self.rpt_role).strip():
                raise ValueError("reanchor rpt_role is empty")

    @property
    def resolved_state(self) -> str:
        """The state set at each anchor."""
        if self.state is not None:
            return self.state
        return (
            REANCHOR_STATE_FULL
            if self.mode == REANCHOR_FULL_CHARGE
            else REANCHOR_STATE_EMPTY
        )

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe settings (what ``add_soc`` stores in the cell meta)."""
        data: dict[str, Any] = {
            "mode": self.mode,
            "state": self.state,
            "fraction": self.fraction,
            "reference": self.reference,
            "window": self.window,
            "min_gap": self.min_gap,
        }
        if self.mode == REANCHOR_EXPLICIT:
            data["pairs"] = [list(pair) for pair in self.pairs]
        if self.mode == REANCHOR_RPT:
            data["rpt"] = self.rpt if isinstance(self.rpt, str) else dict(self.rpt)  # type: ignore[arg-type]
            data["rpt_role"] = self.rpt_role
        return data

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ReanchorSettings":
        known = {
            "mode",
            "pairs",
            "state",
            "fraction",
            "reference",
            "window",
            "min_gap",
            "rpt",
            "rpt_role",
        }
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"Unknown reanchor setting(s): {sorted(unknown)}")
        kwargs = dict(data)
        kwargs["pairs"] = tuple(tuple(pair) for pair in kwargs.get("pairs") or ())
        return cls(**kwargs)

    @classmethod
    def from_json(cls, text: str) -> "ReanchorSettings":
        return cls.from_dict(json.loads(text))


def resolve_reanchor(
    reanchor: Any,
    *,
    state: Optional[str] = None,
    fraction: float = DEFAULT_DEEP_DISCHARGE_FRACTION,
    reference: str = REANCHOR_REFERENCE_NOMINAL,
    window: int = DEFAULT_REANCHOR_WINDOW,
    min_gap: int = DEFAULT_REANCHOR_MIN_GAP,
    rpt_role: str = DEFAULT_REANCHOR_RPT_ROLE,
) -> Optional[ReanchorSettings]:
    """Turn a ``reanchor=`` value into settings, or ``None`` for off.

    Accepted: ``None`` / ``False`` / ``"none"`` (off), ``"deep_discharge"``,
    ``"full_charge"``, a sequence of ``(test_id, cycle)`` pairs,
    ``"rpt"`` (config default recipe), ``"rpt:<name>"``, a
    ``ReferencePerformanceTest``, a ``ReanchorSettings`` (used as is), or
    its JSON text (what the cell meta stores).
    """
    if reanchor is None or reanchor is False:
        return None
    if isinstance(reanchor, ReanchorSettings):
        return reanchor
    knobs: dict[str, Any] = dict(
        state=state,
        fraction=fraction,
        reference=reference,
        window=window,
        min_gap=min_gap,
    )
    if isinstance(reanchor, str):
        text = reanchor.strip()
        if text.startswith("{"):
            return ReanchorSettings.from_json(text)
        name = text.lower()
        if name in _REANCHOR_OFF:
            return None
        if name in (REANCHOR_DEEP_DISCHARGE, REANCHOR_FULL_CHARGE):
            return ReanchorSettings(mode=name, **knobs)
        if name == REANCHOR_RPT:
            return ReanchorSettings(
                mode=REANCHOR_RPT, rpt="default", rpt_role=rpt_role, **knobs
            )
        if name.startswith(REANCHOR_RPT + ":"):
            recipe = text.split(":", 1)[1].strip()
            if not recipe:
                raise ValueError("reanchor='rpt:' needs a recipe name")
            return ReanchorSettings(
                mode=REANCHOR_RPT, rpt=recipe, rpt_role=rpt_role, **knobs
            )
        raise ValueError(
            f"Unknown reanchor {reanchor!r}; expected 'deep_discharge', 'full_charge', "
            "'rpt', 'rpt:<name>', (test_id, cycle) pairs, or None"
        )
    if type(reanchor).__name__ == "ReferencePerformanceTest" and hasattr(
        reanchor, "to_dict"
    ):
        return ReanchorSettings(
            mode=REANCHOR_RPT, rpt=reanchor.to_dict(), rpt_role=rpt_role, **knobs
        )
    if isinstance(reanchor, Mapping):
        return ReanchorSettings.from_dict(reanchor)
    return ReanchorSettings(mode=REANCHOR_EXPLICIT, pairs=_as_pairs(reanchor), **knobs)


def _detect_anchor_rows(
    q_charge: np.ndarray,
    q_discharge: np.ndarray,
    nom_cap_ah: float,
    settings: ReanchorSettings,
) -> np.ndarray:
    """Boolean mask of detector anchors over the whole frame in row order.

    ``deep_discharge`` tests the discharge, ``full_charge`` the charge. The
    threshold is ``fraction × reference``. Hits that ``min_gap`` skips still
    update the fade-aware reference: they are real capacity readings.
    """
    values = q_discharge if settings.mode == REANCHOR_DEEP_DISCHARGE else q_charge
    hits = np.zeros(len(values), dtype=bool)
    history: list[float] = []
    last: Optional[int] = None
    for i, value in enumerate(values):
        if not np.isfinite(value) or value <= 0:
            continue
        if not history or settings.reference == REANCHOR_REFERENCE_NOMINAL:
            ref = nom_cap_ah
        elif settings.reference == REANCHOR_REFERENCE_PREVIOUS:
            ref = history[-1]
        else:
            ref = float(np.median(history[-settings.window :]))
        if value < settings.fraction * ref:
            continue
        history.append(float(value))
        if last is None or i - last >= settings.min_gap:
            hits[i] = True
            last = i
    return hits


def _pair_anchor_rows(
    frame: pd.DataFrame,
    pairs: Sequence[tuple[Optional[int], int]],
    *,
    test_id_col: str,
    cycle_col: str,
) -> np.ndarray:
    """Boolean mask of rows named by ``(test_id, cycle)`` pairs.

    Same test-id rule as ``cellpy.utils.rpt``: a summary with no whole-number
    ``test_id`` (no column, or all missing) is one test, so the pair's
    test_id is not checked (an RPT block may carry the step-table id then).
    With real ids, ``(None, cycle)`` names rows whose id is missing, or any
    row when the summary has exactly one test; otherwise it is ambiguous.
    """
    mask = np.zeros(len(frame), dtype=bool)
    if not pairs:
        return mask
    if cycle_col not in frame.columns:
        raise ValueError(
            f"reanchor pairs need the cycle column {cycle_col!r} in the summary"
        )
    cycles = pd.to_numeric(frame[cycle_col], errors="coerce").to_numpy(dtype=float)
    if test_id_col in frame.columns:
        tests = pd.to_numeric(frame[test_id_col], errors="coerce").to_numpy(dtype=float)
    else:
        tests = np.full(len(frame), np.nan)
    real = np.isfinite(tests)
    distinct = set(np.unique(tests[real]).tolist())
    missing = []
    for test_id, cycle in pairs:
        rows = cycles == float(cycle)
        if not distinct:
            pass  # one test without ids: the cycle is enough
        elif test_id is not None:
            rows &= tests == float(test_id)
        elif (~real).any():
            rows &= ~real
        elif len(distinct) > 1:
            raise ValueError(
                f"reanchor pair (None, {cycle}) is ambiguous: the summary has "
                f"{len(distinct)} test_ids. Give the test_id."
            )
        if not rows.any():
            missing.append((test_id, cycle))
        mask |= rows
    if missing:
        warnings.warn(
            f"add_soc: reanchor pair(s) not found in the summary: {missing}",
            UserWarning,
            stacklevel=3,
        )
    return mask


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
    # Look only at the cycles that have both.
    n = min(len(q_charge), len(q_discharge))
    for i, qd in enumerate(q_discharge.to_numpy()[:n]):
        if qd >= threshold:
            return i, 0.0  # empty at end of this cycle
    for i, qc in enumerate(q_charge.to_numpy()[:n]):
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


def _piecewise_offsets(
    offset: float,
    scale_row: Optional[int],
    states: np.ndarray,
    relative_start: np.ndarray,
    q_charge: np.ndarray,
    q_discharge: np.ndarray,
    *,
    nom_cap_ah: float,
    cycle_order: str,
) -> tuple[np.ndarray, np.ndarray]:
    """Per-row offsets and the correction at each re-anchor.

    Returns ``(offsets, reanchor_offset)``. ``reanchor_offset`` is the
    running count at the anchor point minus the target (positive when the
    count ran high), NaN on other rows and at an anchor with no earlier
    absolute scale.
    """
    n = len(states)
    offsets = np.full(n, float(offset))
    drift = np.full(n, np.nan)
    current = float(offset)
    for i in np.flatnonzero(states != ""):
        qc = q_charge[i]
        qd = q_discharge[i]
        start = relative_start[i]
        if states[i] == REANCHOR_STATE_FULL:
            target = nom_cap_ah
            point = (
                start + qc
                if cycle_order == CYCLE_ORDER_CHARGE_THEN_DISCHARGE
                else start - qd + qc
            )
        else:
            target = 0.0
            point = (
                start + qc - qd
                if cycle_order == CYCLE_ORDER_CHARGE_THEN_DISCHARGE
                else start - qd
            )
        new = target - point
        if scale_row is not None and i > scale_row:
            drift[i] = current - new
        current = new
        scale_row = int(i)
        offsets[i:] = new
    return offsets, drift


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
    reanchor_states: Optional[np.ndarray] = None,
) -> pd.DataFrame:
    """Compute SOC / Ah-balance columns for one already-sorted test window.

    ``reanchor_states`` (one entry per row: ``""``, ``"empty"`` or
    ``"full"``) turns the window piecewise. At each anchor row the offset
    is reset so the balance hits the state at the anchor point (after the
    discharge block for ``empty``, after the charge block for ``full``,
    both ``cycle_order`` aware). The new offset applies from that row's
    start, so each row stays self-consistent and the jump sits between the
    previous ``ah_balance_end`` and this ``ah_balance_start``.
    """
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
    if reanchor_states is not None:
        empty[AH_BALANCE_REANCHOR_OFFSET] = np.full(n, np.nan)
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

    # Row where the balance first has an absolute scale (-1: from the
    # window start; None: never, a relative count). A re-anchor reports its
    # correction only after that row.
    scale_row: Optional[int] = -1
    if isinstance(anchor, float):
        offset = float(anchor) - float(relative_start.iloc[0])
        # Shortest exact repr, so the refresh path reads the same number back.
        anchor_label = f"{ANCHOR_EXPLICIT_PREFIX}:{float(anchor)!r}"
    elif anchor in (ANCHOR_NONE,):
        offset = 0.0
        anchor_label = ANCHOR_NONE
        scale_row = None
    elif anchor == ANCHOR_EMPTY_AT_START:
        offset = 0.0 - float(relative_start.iloc[0])
        anchor_label = ANCHOR_EMPTY_AT_START
    elif anchor == ANCHOR_FULL_AT_START:
        offset = float(nom_cap_ah) - float(relative_start.iloc[0])
        anchor_label = ANCHOR_FULL_AT_START
    elif anchor in (ANCHOR_FIRST_EMPTY, ANCHOR_FIRST_FULL_STATE):
        # Design: after the first deep discharge ≈ nom, set SOC ≈ 0 at that
        # empty point (mid-cycle for discharge-then-charge capacity checks).
        charge_for_search = q_charge * 0.0 if anchor == ANCHOR_FIRST_EMPTY else q_charge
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
            scale_row = None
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
            scale_row = idx
        else:
            # Full at end of first near-nominal charge (no deep discharge).
            offset = float(target) - float(relative_end.iloc[idx])
            anchor_label = f"{anchor}:cycle_row={idx}:target_ah={target:g}"
            scale_row = idx
    else:
        raise ValueError(f"Unhandled SOC anchor {anchor!r}")

    reanchor_offset = None
    if reanchor_states is None:
        ah_start = relative_start + offset
        ah_end = relative_end + offset
    else:
        offsets, reanchor_offset = _piecewise_offsets(
            offset,
            scale_row,
            reanchor_states,
            relative_start.to_numpy(dtype=float),
            q_charge.to_numpy(dtype=float),
            q_discharge.to_numpy(dtype=float),
            nom_cap_ah=float(nom_cap_ah),
            cycle_order=cycle_order,
        )
        ah_start = relative_start + offsets
        ah_end = relative_end + offsets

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
    if reanchor_offset is not None:
        out[AH_BALANCE_REANCHOR_OFFSET] = reanchor_offset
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
    reanchor: Any = None,
    reanchor_state: Optional[str] = None,
    reanchor_fraction: float = DEFAULT_DEEP_DISCHARGE_FRACTION,
    reanchor_reference: str = REANCHOR_REFERENCE_NOMINAL,
    reanchor_window: int = DEFAULT_REANCHOR_WINDOW,
    reanchor_min_gap: int = DEFAULT_REANCHOR_MIN_GAP,
    cycle_col: str = "cycle_num",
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
        reanchor: Opt-in re-anchoring (#1276). Default ``None`` anchors once
            per window (today's behaviour). ``"deep_discharge"`` resets the
            balance to empty after the discharge block of every cycle whose
            discharge is at least ``reanchor_fraction`` of the reference;
            ``"full_charge"`` sets it to nominal (full) after the charge
            block of every cycle whose charge passes the same test. A
            sequence of ``(test_id, cycle)`` pairs resets at those cycles
            only (``(None, cycle)`` when the summary has no ``test_id``; a
            bare cycle number is refused because campaign merges with
            ``renumber_cycles=False`` repeat cycle numbers). A
            ``ReanchorSettings`` is used as is. RPT recipes need the cell:
            use ``CellpyCell.add_soc``. Re-anchoring works with and without
            ``carry_across_tests``; detection runs over the whole frame in
            row order. With full-depth ageing cycles every cycle re-anchors;
            use ``reanchor_min_gap`` or explicit pairs to thin that out.
        reanchor_state: ``"empty"`` or ``"full"`` at each anchor. Default:
            ``full`` for ``full_charge``, ``empty`` otherwise.
        reanchor_fraction: Detector threshold fraction (default 0.85).
        reanchor_reference: Detector reference: ``"nominal"`` (fixed),
            ``"previous"`` (last detected capacity) or ``"rolling"`` (median
            of the last ``reanchor_window`` detected capacities). The
            fade-aware ones use nominal only for the first detection, so a
            faded cell keeps re-anchoring.
        reanchor_window: Size of the ``rolling`` median (default 3).
        reanchor_min_gap: Minimum distance in summary rows between two
            detected anchors (default 1: every hit).
        cycle_col: Cycle column used to look up ``(test_id, cycle)`` pairs.

    Each re-anchor writes ``ah_balance_reanchor_offset`` (Ah): the running
    count at the anchor point minus the target, so positive when the count
    ran high. It is NaN on other rows and at an anchor with no earlier
    absolute scale (the first ``first_full_state`` anchor itself). The
    offset changes at the anchor row's start, so ``ah_balance_start`` of
    that row is the previous ``ah_balance_end`` minus this value.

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
    settings = resolve_reanchor(
        reanchor,
        state=reanchor_state,
        fraction=reanchor_fraction,
        reference=reanchor_reference,
        window=reanchor_window,
        min_gap=reanchor_min_gap,
    )
    if settings is not None and settings.mode == REANCHOR_RPT:
        raise ValueError(
            "add_soc_to_summary: an RPT recipe needs the cell (steps and summary); "
            "use CellpyCell.add_soc(reanchor=...) or pass (test_id, cycle) pairs"
        )
    if settings is None:
        # Off: a stale correction column from an earlier call must not stay.
        summary = summary.drop(columns=list(SOC_REANCHOR_COLUMNS), errors="ignore")
    else:
        summary = summary.copy()
        summary[_STATE_COLUMN] = _reanchor_state_column(
            summary,
            settings,
            nom_cap_ah=float(nom_cap_ah),
            to_ah_factor=float(to_ah_factor),
            charge_col=charge_col,
            discharge_col=discharge_col,
            test_id_col=test_id_col,
            cycle_col=cycle_col,
        )
    block_kwargs: dict[str, Any] = dict(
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
        result = _soc_block(summary, **block_kwargs, **_states_of(summary, settings))
    else:
        parts = [
            _soc_block(group, **block_kwargs, **_states_of(group, settings))
            # dropna=False: rows with a missing test_id are their own window
            # (same rule as cellpy.utils.rpt), not dropped from the result.
            for _, group in summary.groupby(test_id_col, sort=False, dropna=False)
        ]
        result = pd.concat(parts).sort_index() if parts else summary.copy()
    result.attrs["soc_carry_across_tests"] = bool(carry_across_tests)
    if settings is not None:
        result = result.drop(columns=[_STATE_COLUMN], errors="ignore")
        result.attrs["soc_reanchor"] = settings.to_dict()
        result.attrs["soc_reanchor_rows"] = int((summary[_STATE_COLUMN] != "").sum())
    return result


def _states_of(
    frame: pd.DataFrame, settings: Optional[ReanchorSettings]
) -> dict[str, Any]:
    if settings is None:
        return {}
    return {"reanchor_states": frame[_STATE_COLUMN].to_numpy(dtype=object)}


def _reanchor_state_column(
    summary: pd.DataFrame,
    settings: ReanchorSettings,
    *,
    nom_cap_ah: float,
    to_ah_factor: float,
    charge_col: str,
    discharge_col: str,
    test_id_col: str,
    cycle_col: str,
) -> np.ndarray:
    """Anchor state per row (``""`` / ``"empty"`` / ``"full"``) over the whole frame."""
    if settings.mode == REANCHOR_EXPLICIT:
        mask = _pair_anchor_rows(
            summary, settings.pairs, test_id_col=test_id_col, cycle_col=cycle_col
        )
    else:
        q_charge = (
            _as_float_series(summary[charge_col]).to_numpy(dtype=float) * to_ah_factor
        )
        q_discharge = (
            _as_float_series(summary[discharge_col]).to_numpy(dtype=float)
            * to_ah_factor
        )
        mask = _detect_anchor_rows(q_charge, q_discharge, nom_cap_ah, settings)
    states = np.full(len(summary), "", dtype=object)
    states[mask] = settings.resolved_state
    return states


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
