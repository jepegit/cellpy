"""Deprecated compatibility re-export of [`cellpy.ica`][cellpy.ica].

Incremental capacity analysis moved from ``cellpy.utils.ica`` to ``cellpy.ica``
in 2.0: it is a first-class analysis, not a utility, and it now has a
sibling in ``dvdq`` (differential voltage analysis).

```python
from cellpy import ica          # use this
from cellpy.utils import ica    # deprecated: warns once, removed in 2.5
```

Both names refer to the same objects. Importing this module emits a
``DeprecationWarning`` (once per process); it is **removed in 2.5**. This
module carries no logic of its own — see [`cellpy.ica`][cellpy.ica] for the API. The 1.x helpers
(`Converter`, `dqdv_cycle`, …) were removed in 2.1; see the migration guide.
"""

from __future__ import annotations

from cellpy._deprecation import warn_once

from cellpy.ica import (  # noqa: F401
    CHARGE,
    DISCHARGE,
    BOTH,
    DVA_DEFAULTS,
    GaussianOptions,
    HalfCycleResult,
    IcaCols,
    IcaOptions,
    ICA_COLS,
    dqdv,
    dvdq,
    index_bounds,
    to_wide,
    transform_half_cycle,
    value_bounds,
)

__all__ = [
    "BOTH",
    "CHARGE",
    "DISCHARGE",
    "DVA_DEFAULTS",
    "GaussianOptions",
    "HalfCycleResult",
    "ICA_COLS",
    "IcaCols",
    "IcaOptions",
    "dqdv",
    "dvdq",
    "index_bounds",
    "to_wide",
    "transform_half_cycle",
    "value_bounds",
]

# Module-level: the body runs once per process, so this warns once, pointing at
# the importing line (importlib's own frames are skipped by ``warnings``).
warn_once("cellpy.utils.ica", "cellpy.ica", removal="2.5", introduced="2.3")
