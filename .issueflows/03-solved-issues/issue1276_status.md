# Issue #1276 status — opt-in SoC re-anchoring

- [x] Done

Branch: `1276-soc-reanchor` (worktree `../cellpy-1276`).
Plan: `issue1276_plan.md` (recorded; Jan answered the design questions on the
issue — "keep it flexible" — so build started without a separate Accept).
Design note: `.issueflows/04-designs-and-guides/soc-reanchor.md`.

## What's done

- `cellpy.utils.soc`: `reanchor=` on `add_soc_to_summary` — `"deep_discharge"`,
  `"full_charge"`, `(test_id, cycle)` pairs; knobs `reanchor_state`,
  `_fraction`, `_reference` (`nominal` / `previous` / `rolling` + `_window`),
  `_min_gap`; `ReanchorSettings` + `resolve_reanchor`. Piecewise offsets from
  the anchor row's start; `ah_balance_reanchor_offset` (count − target, NaN
  elsewhere). Default `None` unchanged (no new column).
- `CellpyCell.add_soc`: same knobs plus RPT (`ReferencePerformanceTest`,
  `"rpt"`, `"rpt:<name>"`, `reanchor_rpt_role`) via `find_rpt_blocks`; warns
  when a `nom_cap=` override differs from the cell's nominal.
- Meta `soc_reanchor` (JSON), `soc_cycle_order`, `soc_deep_discharge_fraction`;
  `_refresh_soc_columns_if_present` restores them.
- `refresh_after` rebuilds SoC after `_refresh_c_rates` (RPT re-matches on
  the new step `c_rate`).
- 16 new tests (17 cases) in `tests/test_soc.py` (synthetic drift, pairs incl. shared
  cycle numbers with/without carry, fade-aware references, min_gap,
  full_charge, charge_then_discharge, settings round trip, meta/refresh on
  the cell fixture, RPT path with shared nominal).
- Docs: `docs/reference/summary_columns.md`, `docs/agents/index.md`,
  `docs/fundamentals/glossary.md`, `AGENTS.md`.
- Tests: `tests/test_soc.py tests/test_rpt.py tests/test_refresh_after_meta.py`
  104 passed (incl. private PEC fixtures); `uv run pytest -m essential`: 1135 passed, 77 skipped (re-run after the fixes).

## Overlap with PR #1278 (#888 PR 3, `get_cap(rpt=)`)

- Shared files: `cellreader.py` (their `get_cap` / new `get_cycle_summary`
  hunks, far from mine), `AGENTS.md`, `docs/agents/index.md` (different
  bullets). `git apply --check` of their diff on this tree: clean.
- `find_rpt_blocks` / `RptBlock` API unchanged there (internal `_BlockMatch`).
- Their d46a6bb2 makes explicit that a block can carry the step-table
  `test_id` when the summary has no real ids. `_pair_anchor_rows` now uses
  the same rule (no real summary ids → match by cycle; `(None, c)` names
  NaN-id rows beside real ones). Test added.
- This branch's tests on top of #1278's `src/` changes: 38 passed; their
  `tests/test_rpt.py` (77) passes with their code. Whichever lands second
  needs only a rebase.

## Pre-existing bugs fixed here (follow-up commit, Jan asked)

- Numeric `anchor=` refresh: label is `explicit:<repr>` and the refresh path
  parses it back (was: rebuild failed, logged, stale columns).
- Missing `test_id` without carry: `groupby(..., dropna=False)`; NaN ids are
  their own window (was: all-NaN → no SoC; NaN rows dropped from the summary).
- Tests `test_missing_test_ids_are_not_dropped_without_carry`,
  `test_numeric_anchor_survives_refresh`; both fail without the fix.

## Not done / follow-ups

- Skipped the stale sweep of other `01-current-issues` groups (888, 1178,
  1256, 1266): other agents work on those; moving them here would conflict.
- New tests are not marked `essential` (SoC is opt-in, not the core pipeline).
