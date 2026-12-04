"""Match cycles to a target C-rate from the step table.

Uses step ``c_rate`` (absolute C-rate = ``|current_mean| / nom_cap_abs``).
Tolerance is **absolute** in C-rate units (default ``0.05``): C/4 ± 0.05 is
0.20–0.30. Per-call override via ``rate_tolerance``; per-target override when
the caller passes a richer rates list into ``checkup_readings``.

A cycle matches when:

1. The **peak** ``c_rate`` among steps of the match direction is within
   ``rate_tolerance`` of the target (not merely any pulse step — that would
   pick HPPC blocks that briefly visit C/4 while peaking near 0.75C).
2. The cycle is **single-regime**: every significant step rate in that
   direction stays within ``max(rate_tolerance, 0.1 * peak)`` of the peak.
   Ramps just below the plateau (e.g. 0.69 vs 0.75) are allowed; a second
   plateau (0.25 alongside 0.75) is not.

When several cycles match, the **last** wins (same as ``checkup_readings``).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from fractions import Fraction
from typing import Any

from cellpy.utils.rate_token import format_rate_token, parse_rate_token

__all__ = [
    "DEFAULT_RATE_TOLERANCE",
    "normalize_rate_specs",
    "match_rate_cycle",
    "match_rate_cycles",
]

DEFAULT_RATE_TOLERANCE = 0.05
# Steps at or below this absolute C-rate are ignored for regime checks.
_RATE_NOISE_FLOOR = 1e-3
# Secondary plateaus may sit this far (relative to peak) beyond rate_tolerance.
_REGIME_RELATIVE_SLACK = 0.1


def _finite(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def normalize_rate_specs(
    rates: Sequence[Any],
    *,
    rate_tolerance: float = DEFAULT_RATE_TOLERANCE,
) -> list[tuple[str, float, float]]:
    """Normalize ``rates`` to ``(canonical_token, target_c_rate, tolerance)``.

    Accepts plain tokens (``\"c4\"``) or mappings with ``rate`` /
    ``rate_tolerance`` (and optional ``token`` alias for ``rate``).
    """
    if rate_tolerance < 0:
        raise ValueError(f"rate_tolerance must be >= 0, got {rate_tolerance!r}")
    specs: list[tuple[str, float, float]] = []
    for item in rates:
        if isinstance(item, Mapping):
            raw = item.get("rate", item.get("token"))
            tol = item.get("rate_tolerance", rate_tolerance)
            try:
                tol_f = float(tol)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid rate_tolerance in rate spec: {item!r}") from exc
            if tol_f < 0:
                raise ValueError(f"rate_tolerance must be >= 0, got {tol_f!r}")
        else:
            raw = item
            tol_f = rate_tolerance
        frac = parse_rate_token(raw)
        if frac is None:
            raise ValueError(f"Invalid rate token: {raw!r}")
        token = format_rate_token(frac)
        specs.append((token, float(frac), tol_f))
    return specs


def _step_rates(steps, cycle: int, step_type: str) -> list[float]:
    if steps is None or getattr(steps, "empty", True):
        return []
    needed = {"cycle_num", "step_type", "c_rate"}
    if not needed <= set(steps.columns):
        return []
    rows = steps[(steps["cycle_num"] == cycle) & (steps["step_type"] == step_type)]
    rates: list[float] = []
    for value in rows["c_rate"]:
        number = _finite(value)
        if number is not None and number > _RATE_NOISE_FLOOR:
            rates.append(abs(number))
    return rates


def _peak_matches(rates: list[float], target: float, tolerance: float) -> bool:
    if not rates:
        return False
    peak = max(rates)
    if abs(peak - target) > tolerance:
        return False
    # Allow short ramps under the plateau; reject a second distinct plateau.
    regime_tol = max(tolerance, _REGIME_RELATIVE_SLACK * peak)
    return all(abs(rate - peak) <= regime_tol for rate in rates)


def cycle_matches_rate(
    steps,
    cycle: int,
    target: float | Fraction,
    *,
    rate_tolerance: float = DEFAULT_RATE_TOLERANCE,
    direction: str = "discharge",
) -> bool:
    """True when ``cycle``'s peak step C-rate matches ``target`` within tolerance."""
    target_f = float(target)
    if rate_tolerance < 0:
        raise ValueError(f"rate_tolerance must be >= 0, got {rate_tolerance!r}")
    rates = _step_rates(steps, cycle, direction)
    return _peak_matches(rates, target_f, rate_tolerance)


def match_rate_cycle(
    steps,
    target: str | float | Fraction,
    *,
    rate_tolerance: float = DEFAULT_RATE_TOLERANCE,
    direction: str = "discharge",
    cycles: Sequence[int] | None = None,
) -> int | None:
    """Return the last cycle whose peak ``direction`` C-rate matches ``target``.

    ``target`` may be a rate token (``\"c4\"``, ``\"3c4\"``) or a numeric
    absolute C-rate. ``None`` when nothing matches.
    """
    matched = match_rate_cycles(
        steps,
        target,
        rate_tolerance=rate_tolerance,
        direction=direction,
        cycles=cycles,
    )
    return matched[-1] if matched else None


def match_rate_cycles(
    steps,
    target: str | float | Fraction,
    *,
    rate_tolerance: float = DEFAULT_RATE_TOLERANCE,
    direction: str = "discharge",
    cycles: Sequence[int] | None = None,
) -> list[int]:
    """All matching cycles in ascending order (last element = preferred)."""
    if isinstance(target, str):
        frac = parse_rate_token(target)
        if frac is None:
            raise ValueError(f"Invalid rate token: {target!r}")
        target_f = float(frac)
    else:
        target_f = float(target)
        if not math.isfinite(target_f) or target_f <= 0:
            raise ValueError(f"target C-rate must be positive and finite, got {target!r}")

    if cycles is None:
        if steps is None or getattr(steps, "empty", True) or "cycle_num" not in getattr(steps, "columns", []):
            return []
        type_rows = steps[steps["step_type"] == direction] if "step_type" in steps.columns else steps
        cycles = sorted(int(c) for c in type_rows["cycle_num"].unique())

    return [
        int(cycle)
        for cycle in cycles
        if cycle_matches_rate(
            steps,
            int(cycle),
            target_f,
            rate_tolerance=rate_tolerance,
            direction=direction,
        )
    ]
