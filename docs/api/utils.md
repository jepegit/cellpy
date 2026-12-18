# Utils

Plotting and the analysis helpers. Batch and collection moved to their own
packages in 2.1 — see [Batch](batch.md) and [Collect](collect.md);
`cellpy.utils.batch` / `cellpy.utils.collectors` are thin re-export shims of
those; `cellpy.utils.batch` is deprecated and removed in 2.4,
`cellpy.utils.collectors` in 2.5.

## Plotting

The plotting functions moved to [`cellpy.plotting`](plotting.md) (#1331);
`cellpy.utils.plotutils` re-exports them so existing imports keep working.

## Analysis

Incremental capacity analysis lives at [`cellpy.ica`](ica.md) since 2.0;
`cellpy.utils.ica` is a deprecated re-export (removed in 2.5).

::: cellpy.utils.ocv_rlx

::: cellpy.utils.helpers
