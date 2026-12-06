# Plan — #1276 opt-in SoC re-anchoring

## Goal

Let `add_soc()` / `add_soc_to_summary()` reset the coulomb-counted Ah balance
at more than one point (deep discharges, full charges, chosen `(test_id, cycle)`
pairs, or the capacity cycle of each RPT block), so long carried campaigns do
not drift, while keeping the drift visible. Default (`reanchor=None`) is
today's behaviour, byte for byte.

## Constraints

- Opt-in only. `reanchor=None` → no new column, same values, same attrs.
  All existing `tests/test_soc.py` tests keep passing untouched.
- Flexible knobs (Jan on the issue: "we do not know what are the best options
  until we have tried them out").
- Explicit anchors are `(test_id, cycle)` pairs only (no bare cycles, no row
  mask). `(None, cycle)` for a frame without `test_id`.
- RPT on `CellpyCell.add_soc` only (`find_rpt_blocks` needs the cell);
  `add_soc_to_summary` takes pairs.
- Built on #888 PR 2 (`find_rpt_blocks`), not PR 3 (#1278, `get_cap(rpt=)`).
- Column names stay in `cellpy.utils.soc` (not `HeadersSummary`, parity-locked).
- Run tests via `uv run pytest`.

### Prior art

- `cellpy.utils.soc._find_first_full_state_index` / `_soc_block` — today's
  single anchor; the re-anchor placement mirrors its mid-cycle "empty after
  the discharge block" (`cycle_order` aware). Extend, not replace.
- `cellpy.utils.rpt.find_rpt_blocks` / `resolve_rpt` / `RptBlock.roles` —
  RPT resolution; reuse as is.
- `CellpyCell._refresh_soc_columns_if_present` — refresh path restores
  `soc_anchor` / `soc_carry_across_tests` from meta; extend with re-anchor.
- `.issueflows/04-designs-and-guides/rpt-selection.md` — RPT decision record
  (block = last matching cycle per role, never crosses `test_id`).
- Toolbox (`.issueflows/00-tools/`): nothing relevant.

## Approach

### API

`add_soc_to_summary(..., reanchor=None, reanchor_state=None,
reanchor_fraction=0.85, reanchor_reference="nominal", reanchor_window=3,
reanchor_min_gap=1, cycle_col="cycle_num")`

`reanchor`:

| value | meaning |
| --- | --- |
| `None` / `False` / `"none"` | off (default, today) |
| `"deep_discharge"` | detector: discharge ≥ `fraction × reference` → empty after the discharge block |
| `"full_charge"` | detector: charge ≥ `fraction × reference` → full (= nominal) after the charge block |
| sequence of `(test_id, cycle)` | explicit anchors (empty by default) |

`CellpyCell.add_soc` takes the same knobs, plus RPT:
`reanchor=<ReferencePerformanceTest>` or `"rpt"` (config default recipe) or
`"rpt:<name>"`; `reanchor_rpt_role="capacity"`. It resolves with
`find_rpt_blocks(self, recipe)` and passes
`[(b.test_id, b.roles[role]) for b in blocks if role in b.roles]` as pairs.

Knobs:

- `reanchor_state`: `"empty"` / `"full"`; default per source (`full` for
  `full_charge`, else `empty`).
- `reanchor_fraction` (0.85): detector threshold fraction.
- `reanchor_reference`: `"nominal"` (fixed), `"previous"` (last detected
  capacity), `"rolling"` (median of the last `reanchor_window` detected
  capacities). Fade-aware ones use nominal for the first detection only.
  Detection history spans the whole frame in row order (fade belongs to the
  cell, not to one test window). Hits skipped by `min_gap` still update the
  reference.
- `reanchor_min_gap` (1): minimum distance in summary rows between two
  anchors (≥ 1). Full-depth ageing cycles + `min_gap=100` → at most one
  anchor per 100 cycles.

### Algorithm

1. `add_soc_to_summary` turns the spec into a per-row array of anchor states
   (`""` / `"empty"` / `"full"`) on the whole frame in row order (detector or
   pair lookup). Unmatched explicit pairs warn (`UserWarning`) naming them.
   `(None, c)` matches rows with no/NaN `test_id`, or any row when the frame
   has a single test; ambiguous across tests → `ValueError`.
2. Each window (`test_id` group, or the whole frame when carrying) gets its
   slice; `_soc_block` computes the initial offset as today, then walks the
   anchor rows: new offset = `target − relative_point`, applied from the
   anchor row's **start** onwards (each row stays self-consistent:
   `end − start = Qch − Qdis`, min/max come from the same offset; the jump is
   between the previous `ah_balance_end` and this `ah_balance_start`). This
   is how the first `first_full_state` anchor already back-fills its row.
3. New column `ah_balance_reanchor_offset` (Ah) on anchor rows: the running
   count at the anchor point minus the target (= old offset − new offset;
   positive when the count ran high). NaN elsewhere, and NaN at an anchor
   with no earlier absolute scale (the initial `first_full_state` row itself,
   or the first anchor after `anchor="none"`). Written only when re-anchoring
   is on; dropped if present when it is off.
4. Meta: `soc_reanchor` = JSON string of the settings (mode, pairs or recipe
   name / dict, knobs); `None` when off. Also store `soc_cycle_order` and
   `soc_deep_discharge_fraction` so the refresh path rebuilds with the same
   placement. `_refresh_soc_columns_if_present` restores them. A direct
   `add_soc()` call uses its own arguments (like `anchor` / `carry` today).
5. RPT + `nom_cap=` override that differs from the cell's nominal → warn
   (the step `c_rate` used by RPT matching comes from the cell's nominal).

## Files to touch

- `src/cellpy/utils/soc.py` — constants, spec parsing, detectors, pair
  lookup, piecewise `_soc_block`, docs.
- `src/cellpy/readers/cellreader.py` — `add_soc` args + RPT resolution +
  meta; `_refresh_soc_columns_if_present`; `refresh_after` registry list.
- `tests/test_soc.py` — new tests.
- `docs/reference/summary_columns.md`, `docs/agents/index.md`,
  `AGENTS.md` (SoC bullet), `docs/fundamentals/glossary.md` (one line).
- `HISTORY.md` — handled by `/iflow-close` changelog step.
- `.issueflows/04-designs-and-guides/soc-reanchor.md` — design record.

## Test strategy

`uv run pytest tests/test_soc.py tests/test_rpt.py`, then `uv run pytest -m essential`.

New tests:

- Linear drift: per-cycle surplus `s`, deep discharge every `k` cycles.
  Without re-anchor `ah_balance_min` at deep discharges grows by `s·k`; with
  `deep_discharge` it is 0 at each, offsets == `s·k` (first NaN).
- Explicit pairs incl. two tests sharing a cycle number (carry on): only the
  named `(test_id, cycle)` resets; also without carry.
- `(None, cycle)` on a frame without `test_id`; ambiguous `None` raises;
  unmatched pair warns.
- Fade: discharges fall to 0.7 × nominal; `"nominal"` stops anchoring,
  `"previous"` and `"rolling"` keep anchoring.
- `min_gap` limits anchors on full-depth cycling.
- `full_charge` detector: balance = nominal after the charge block.
- `charge_then_discharge` placement.
- Default unchanged: frame equality vs. explicit `reanchor=None`, no new column.
- Cell fixture: meta round trip through `refresh_after("nominal_capacity")`.
- RPT path on the cell fixture: a recipe matching a fixture cycle's step
  `c_rate` with the nominal set on the cell anchors there; the same recipe
  after changing the nominal (refresh) misses → no anchor (RPT and SoC share
  one nominal).

## Open questions

- None blocking (Jan: keep it flexible). Choices made are recorded in the
  design note and the PR.
