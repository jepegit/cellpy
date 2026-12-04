"""Step-table C-rate matching for rated check-up readings."""

import pandas as pd
import pytest

from cellpy.utils.rate_match import (
    DEFAULT_RATE_TOLERANCE,
    match_rate_cycle,
    match_rate_cycles,
    normalize_rate_specs,
)


def _steps(rows):
    return pd.DataFrame(rows)


def test_default_rate_tolerance_is_absolute_five_hundredths():
    assert DEFAULT_RATE_TOLERANCE == pytest.approx(0.05)


def test_match_last_single_regime_cycle():
    steps = _steps(
        [
            {"cycle_num": 2, "step_type": "discharge", "c_rate": 0.75},
            {"cycle_num": 2, "step_type": "charge", "c_rate": 0.75},
            {"cycle_num": 3, "step_type": "discharge", "c_rate": 0.25},
            {"cycle_num": 3, "step_type": "charge", "c_rate": 0.25},
            {"cycle_num": 4, "step_type": "discharge", "c_rate": 0.25},
            {"cycle_num": 4, "step_type": "charge", "c_rate": 0.25},
        ]
    )
    assert match_rate_cycle(steps, "c4") == 4
    assert match_rate_cycles(steps, "c4") == [3, 4]
    assert match_rate_cycle(steps, "3c4") == 2


def test_hppc_multi_regime_does_not_match():
    """Pulse block with 0.75C and C/4 plateaus must not match either token."""
    steps = _steps(
        [
            {"cycle_num": 2, "step_type": "discharge", "c_rate": 0.75},
            {"cycle_num": 5, "step_type": "discharge", "c_rate": 0.75},
            {"cycle_num": 5, "step_type": "discharge", "c_rate": 0.25},
            {"cycle_num": 5, "step_type": "charge", "c_rate": 0.75},
        ]
    )
    assert match_rate_cycle(steps, "3c4") == 2
    assert match_rate_cycle(steps, "c4") is None


def test_ramp_just_below_plateau_still_matches():
    steps = _steps(
        [
            {"cycle_num": 2, "step_type": "discharge", "c_rate": 0.69488},
            {"cycle_num": 2, "step_type": "discharge", "c_rate": 0.74995},
        ]
    )
    assert match_rate_cycle(steps, "3c4") == 2


def test_per_rate_tolerance_override():
    steps = _steps(
        [
            {"cycle_num": 1, "step_type": "discharge", "c_rate": 0.18},
        ]
    )
    assert match_rate_cycle(steps, "c4", rate_tolerance=0.05) is None
    assert match_rate_cycle(steps, "c4", rate_tolerance=0.08) == 1


def test_normalize_rate_specs_canonicalizes_and_overrides():
    specs = normalize_rate_specs(
        ["c4", {"rate": "3c4", "rate_tolerance": 0.02}, "1c4"],
        rate_tolerance=0.05,
    )
    assert specs == [
        ("c4", 0.25, 0.05),
        ("3c4", 0.75, 0.02),
        ("c4", 0.25, 0.05),
    ]


def test_normalize_rejects_bad_token():
    with pytest.raises(ValueError, match="Invalid rate token"):
        normalize_rate_specs(["0c75"])


def test_match_accepts_numeric_target():
    steps = _steps([{"cycle_num": 1, "step_type": "discharge", "c_rate": 0.05}])
    assert match_rate_cycle(steps, 1 / 20) == 1
