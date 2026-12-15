# Capacity counters that never reset inside a cycle (#1297)

Design decision. Implemented as `CellpyCell.reset_counters_at` / `apply_counter_resets` (`cellpy.utils.counter_resets`). `update()` re-applies stored cuts to the cycles it re-reads (on by default, `reapply_counter_resets` turns it off).

## Context

Some schedules loop many steps inside one cycle and never reset the
cumulative capacity counter. The PEC file `SK05A30027` / `Test13311.csv`,
PEC cycle 4 (cellpy cycle 6), ends at 85.0 Ah discharge on a 64 Ah cell:
the running sum of 468 pulses and 39 discharges. The summary reads the
cycle's last point, so it reports gross throughput as the cycle's discharge
capacity. Each increment is correct; the cycle total is not what a user
means by "discharge capacity".

This is not #989 (a cycle that starts high, rebased automatically at the
boundary) and not #1290 (counters that reset every step, summed by
`cumulate_per_step`). It needs a choice about which increments belong to the
cycle, which is an interpretation of the schedule.

## Decision (Jan Petter, 2026-12-14)

**Opt-in cut, rewrite in place.** The answers to the six questions in #1297:

1. **Default.** Never runs unless the caller asks. No detector applies
   itself. A detector may later *propose* cuts (a list the caller can pass
   back), but it never edits data on its own.
2. **Where the result lives.** In place: the raw cumulative columns are
   rewritten, so `make_summary`, plots and exporters pick it up with no extra
   choice. The cuts are saved in the cell's metadata, so the correction is
   visible, survives `save()`, and can be re-applied after a reload from raw.
3. **Who decides the cut.** The caller names it. The unit is a step
   occurrence: `(test_id, cycle_num, step_num)`, optionally narrowed to the
   n-th visit when a step repeats inside the cycle.
4. **What "reset" means.** At the first row of each named step, the
   counters in that direction restart at 0: the value just before the cut is
   subtracted from that row to the end of the cycle. The cycle total is then
   the increments after the last cut, which is what the forgotten reset would
   have given. Reporting "the largest single visit" instead was not chosen:
   it is a different quantity and needs no counter edit.
5. **Relation to #1290.** Separate switch. `PER_STEP` / `cumulate_per_step`
   is a loader declaration for counters that reset too often; this is a
   caller action for counters that reset too seldom. They must not share a
   flag.
6. **Visibility.** Every call that changes values emits a warning naming
   the cycles, the steps cut, and the change in the cycle totals.
   `cellpy.get` already forwards `ResetGranularityWarning` from the
   harmonized read (#1290); this caller-side warning is raised directly, so
   it is never silenced.

## Sketch for the implementation issue

```python
c.reset_counters_at(
    cuts=[(1, 6, 269)],          # (test_id, cycle_num, step_num)
    columns=("discharge",),      # or ("charge", "discharge"); capacity and energy together
)
c.make_summary()                 # or refresh the summary inside the call
```

- Stored in meta as a list of cuts with the columns they applied to.
  Reloading from raw does not apply them automatically; a helper re-applies
  the stored list.
- Tests: the PEC shape (pulse loop then the real discharge) gives the real
  discharge as the cycle total; a cycle without a cut is unchanged bit for
  bit; the warning names the cycle; `save()` / reload keeps the cuts in meta.

## Alternatives not chosen

- Parallel corrected column, raw untouched: keeps the measured series but
  makes every consumer choose which column to read.
- No API, documentation only: leaves every user to write the same cleaning
  code.
