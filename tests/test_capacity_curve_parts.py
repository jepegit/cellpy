"""The parts that ``get_cap`` is made of (``readers/capacity_curves.py``)."""

from __future__ import annotations

import pandas as pd
import pytest

from cellpy.exceptions import NullData
from cellpy.readers import capacity_curves
from cellpy.readers.capacity_curves import _HalfCycle

pytestmark = pytest.mark.essential

MISSING = _HalfCycle(pd.DataFrame(), pd.DataFrame())


def half_cycle(*capacity):
    return _HalfCycle(pd.Series(capacity, dtype=float), pd.Series(range(len(capacity)), dtype=float))


@pytest.mark.parametrize(
    "method, inter_cycle_shift, first, last, end",
    [
        ("back-and-forth", True, [10, 15], [15, 11], 11),
        ("back-and-forth", False, [0, 5], [5, 1], 1),
        ("forth", True, [10, 15], [15, 19], 19),
        ("forth", False, [10, 15], [15, 19], 0),
        ("forth-and-forth", True, [2, 7], [2, 6], 10),
        ("forth-and-forth", False, [2, 7], [2, 6], 10),
    ],
)
def test_where_the_half_cycles_are_placed(method, inter_cycle_shift, first, last, end):
    """The first half-cycle is 5 long, the last one 4, and the cycle before ended at 10."""
    placed_first, placed_last, placed_end = capacity_curves._place_half_cycles(
        half_cycle(0, 5), half_cycle(0, 4), method=method, shift=2, prev_end=10, inter_cycle_shift=inter_cycle_shift
    )

    assert placed_first.capacity.tolist() == first
    assert placed_last.capacity.tolist() == last
    assert placed_end == end


def test_a_missing_first_half_cycle_has_no_length():
    _, last, end = capacity_curves._place_half_cycles(
        MISSING, half_cycle(0, 4), method="forth", shift=0, prev_end=10, inter_cycle_shift=True
    )

    assert last.capacity.tolist() == [10, 14]
    assert end == 14


class CellWithoutDischarge:
    def get_ccap(self, cycle, **kwargs):
        return half_cycle(0, 5)

    def get_dcap(self, cycle, **kwargs):
        raise NullData("no discharge")


def test_a_missing_half_cycle_is_empty_or_an_error():
    charge, discharge = capacity_curves._get_half_cycles(CellWithoutDischarge(), 1, ignore_errors=True)
    assert charge.capacity.tolist() == [0, 5]
    assert discharge.capacity.empty

    with pytest.raises(NullData):
        capacity_curves._get_half_cycles(CellWithoutDischarge(), 1, ignore_errors=False)
