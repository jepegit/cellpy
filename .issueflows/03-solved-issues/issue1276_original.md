# Issue #1276: Opt-in SoC re-anchoring: reset the Ah balance at deep discharges or chosen cycles (RPTs)

Source: https://github.com/jepegit/cellpy/issues/1276

## Original issue text

## Problem

`add_soc()` anchors each window once. With `carry_across_tests=True` (#1268) the whole campaign is one window, so the coulomb count runs from the first deep discharge to the last cycle with no correction. Small per-cycle errors add up.

Seen on a commercial 64 Ah cell, campaign file with about 3,900 cycles (`nom_cap="64.0 Ah"`, absolute, default `first_full_state` anchor, carry on):

- A full charge reads about 98 % early on and about 110 % by the end.
- That is about 7.7 Ah in total, or about 2 mAh per cycle: roughly 0.0015 % of the charge moved per cycle. That is well inside tester current accuracy, so the count alone cannot say which cause dominates.
- Likely causes, all upward: coulombic efficiency below 1 (side reactions counted as stored charge), self-discharge in rests and between files (not logged), a small current offset/gain bias, missing data.

Carried SoC is good over a few hundred cycles. Over the whole campaign the absolute value is not a true SoC, and "the same SoC" early and late is not the same state.

#1268 left this out on purpose ("re-anchoring every file would hide drift; that is a different feature"). This is that feature, opt-in.

## Proposal

Add an opt-in re-anchor to `add_soc()` / `add_soc_to_summary()`: reset the Ah balance at chosen cycles, not only at the first anchor. The window becomes piecewise: one offset per stretch between anchors.

The option takes the cycles to reset at, so it does not depend on #888:

1. **Default detector:** every deep discharge resets to 0 Ah after the discharge block (same placement as `first_full_state` today, `cycle_order` aware).
2. **Explicit cycles:** a list of `(test_id, cycle)` pairs. Covers RPTs now, when the user knows them. Bare cycle numbers are not enough: in a carried campaign merged with `renumber_cycles=False`, cycle numbers repeat across `test_id`s (and #888's RPT blocks never cross a `test_id`).
3. **Later:** the cycles an RPT filter from #888 selects (e.g. `reanchor_at=rpt_filter`). Same argument, no API change.

Sketch (names open):

```python
c.add_soc(
    nom_cap="64.0 Ah",
    nom_cap_specifics="absolute",
    carry_across_tests=True,
    reanchor="deep_discharge",   # or [(test_id, cycle), ...] / (later) an RPT filter
)
```

Default stays as today (`reanchor=None`: anchor once).

## Details to settle

- **Fade-aware threshold.** `DEFAULT_DEEP_DISCHARGE_FRACTION = 0.85` is measured against the fixed nominal capacity. A faded cell (below about 54 Ah for a 64 Ah cell) stops producing "deep" discharges, so re-anchoring silently stops late in life. Option: threshold relative to the previous detected deep discharge (or a rolling capacity), with nominal only for the first one.
- **Full-depth cycling.** If the ageing cycles themselves are full depth, every cycle re-anchors. Not wrong, but effectively per-cycle SoC. Document it; explicit cycles / RPT filter avoid it.
- **Keep the drift visible.** Re-anchoring hides drift, which is useful information. Store the correction at each anchor (e.g. an `ah_balance_reanchor_offset` column, or the jump in `ah_balance_start` vs the previous `ah_balance_end`) so the per-stretch drift can still be plotted.
- **Meta.** Store the re-anchor mode next to `soc_anchor` / `soc_carry_across_tests`, so `refresh_after("nominal_capacity")` and a later `add_soc()` from meta keep it.
- **Anchor at full instead of empty?** A charge to full (CV end) is another known state. Summary rows only give cycle totals, so "full after the charge block" is the natural mirror of today's mid-cycle empty point. Probably a second detector, not the default.

## Tests

- Synthetic frame with a known per-cycle surplus: without re-anchor the balance drifts linearly; with `deep_discharge` it returns to 0 after each deep discharge, and the stored offsets equal the drift per stretch.
- Explicit `(test_id, cycle)` pairs: resets only at those cycles, including a campaign frame where two tests share a cycle number.
- Fade: a frame whose deep discharges fall below 0.85 × nominal still re-anchors with the fade-aware threshold.
- Default (`reanchor=None`) unchanged; `test_campaign_resets_per_test_id` and the carry tests keep passing.

Related: #1268 (carry across tests), #888 (RPT filters).

## Comments (curated summary)

- **Additional tasks**:
  - Build `reanchor=<rpt recipe>` on #888 PR 2 (`find_rpt_blocks`), not PR 3 (`get_cap(rpt=)`).
  - Add one test that sets RPT rate matching and the SoC scale from the same nominal capacity (both use `nom_cap_abs`).
- **Clarifications / constraints**:
  - Explicit anchors carry the test: `(test_id, cycle)` pairs (or a row mask), never bare cycle numbers, since `renumber_cycles=False` repeats cycle numbers across tests and RPT blocks never cross a `test_id`. (Session brief narrows this to pairs only; `(None, cycle)` when there is no `test_id` column.)
  - Anchor on the last `capacity` cycle of each RPT block; place the reset inside that cycle as `first_full_state` does (empty after the discharge block, `cycle_order` aware).
  - Design should be flexible (knobs, parameters): the best options are not known until tried.
- **Superseded / retracted**:
  - "A list of cycle numbers" as the explicit-anchor form (body) → `(test_id, cycle)` pairs.
  - RPT hook "later, after #888 PR 3" → PR 2 is enough.

_Note: this section is an interpretive summary of the comment thread, not a verbatim dump. Source comments: 2, last comment by @jepegit on 2026-12._
