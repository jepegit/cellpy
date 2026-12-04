# Rate-based check-up readings

**Context.** Multi-rate characterisation (e.g. LG25oC charact P1a) needs
`capacity_c4` / `capacity_c20` / `capacity_3c4` from measured step C-rates, not
fixed cycle indexes. Design: Project store `docs/rpt-rate-readings-scope.md`.
BatBase token grammar: `runs.rate_token` (PR #1276), mirrored in
`cellpy.utils.rate_token`.

**Decision.**

- Tokens: `cN` / `Nc` / `AcB` (reduced; zeros rejected). `3c4` = 0.75C.
- Matching uses **peak** step `c_rate` in `rate_direction` within absolute
  `rate_tolerance` (default `0.05` C), plus a single-regime guard so a second
  plateau (HPPC) does not match. Ramps within `max(tol, 0.1·peak)` of the peak
  are allowed.
- `checkup_readings(..., rates=)` is opt-in; default behaviour unchanged.
  Rated capacity omits anonymous `capacity` when any rate matched.

**Alternatives.** Any-step-within-tol (design sketch) picks HPPC for C/4 and
0.75C. Relative % tolerance rejected for MVP (same as the scope doc).

**API.** `cellpy.utils.rate_token`, `cellpy.utils.rate_match`,
`checkup_readings(..., rates=, rate_tolerance=, rate_direction=)`.
