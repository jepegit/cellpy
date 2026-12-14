"""Turn per-step capacity and energy counters into cycle totals (#1290).

Some testers restart their capacity and energy counters at 0 at the start
of every step. cellpy's summary needs them cumulative per cycle, per
direction: it reads each cycle's total from the cycle's last datapoint.

`cumulate_per_step` is the one place that does this conversion. Both load
paths call it: ``harmonize`` for counters declared
``ResetGranularity.PER_STEP``, and the ``cumulate_capacity_within_cycle``
post-processor used by the legacy ``loader()`` path.

The rule, for one counter column within one cycle:

* A step *counts* when its counter moves away from the value the previous
  step ended at. Each counting step adds its final value to the cycle total.
* A step whose every reading equals the previous step's final value is a
  *hold*: the tester carried the last value through a rest or through a step
  in the other direction. It adds nothing.
* Each row of a counting step reads its own value plus the totals of the
  earlier counting steps in the same cycle. A row of a hold step reads the
  running total.

Steps are contiguous runs of the same ``(test, cycle, step)``, so a small
dip inside a step never splits it in two, and a step whose first logged
value is not 0 keeps its full value. A cycle with one step in a direction
is unchanged.

Example, one cycle (true charge total 874.3)::

    step  type    per-step counter   held through rests   ->  result
    1     charge  0 .. 860           0 .. 860                 0 .. 860
    2     rest    0                  860                      860
    3     charge  0 .. 14.3          0 .. 14.3                860 .. 874.3
    4     rest    0                  14.3                     874.3
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def cumulate_per_step(values, cycles, steps, tests=None) -> np.ndarray:
    """Make one per-step counter cumulative within each cycle.

    The rows must be in time order.

    Args:
        values: The counter, one value per row. NaN is kept as NaN.
        cycles: Cycle number per row.
        steps: Step number per row.
        tests: Optional test id per row. A new test starts a new cycle
            total, even when the cycle number is the same.

    Returns:
        A new float array, cumulative within each cycle.
    """
    values = np.asarray(values, dtype=float)
    n = len(values)
    if n == 0:
        return values.copy()
    cycles = np.asarray(cycles)
    steps = np.asarray(steps)
    tests = np.zeros(n, dtype=int) if tests is None else np.asarray(tests)

    # Blocks: contiguous runs of the same (test, cycle, step).
    new_test = np.r_[True, tests[1:] != tests[:-1]]
    new_cycle = new_test | np.r_[True, cycles[1:] != cycles[:-1]]
    new_block = new_cycle | np.r_[True, steps[1:] != steps[:-1]]
    block = np.cumsum(new_block) - 1
    block_starts_test = new_test[new_block]
    block_starts_cycle = new_cycle[new_block]

    # Final value of each block (last non-NaN reading; NaN if none).
    final = pd.Series(values).groupby(block).last().to_numpy()

    # The value a hold would show: the previous block's final value in the
    # same test (0 at the start of a test).
    previous = np.r_[0.0, final[:-1]]
    previous[block_starts_test] = 0.0
    previous = np.nan_to_num(previous)

    # A block is a hold when every reading equals `previous`.
    same = np.isclose(values, previous[block], rtol=1e-12, atol=0.0) | np.isnan(values)
    hold = pd.Series(same).groupby(block).all().to_numpy()

    contribution = np.where(hold, 0.0, np.nan_to_num(final))

    # Offset of each block: sum of earlier contributions in the same cycle.
    cycle_id = np.cumsum(block_starts_cycle) - 1
    running = pd.Series(contribution).groupby(cycle_id).cumsum().to_numpy()
    offset = running - contribution

    own = np.where(hold[block], 0.0, values)
    return own + offset[block]
