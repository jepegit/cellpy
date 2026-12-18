"""``collected_plot`` backends on a collected frame (#925, #1372).

``backend="matplotlib"`` used to alias to the seaborn path with a deprecation
warning; the alias was removed in 2.4 and now raises. ``backend="seaborn"``
is the best-effort static path.
"""

from __future__ import annotations

import pandas as pd
import pytest


def _grouped_summary_frame() -> pd.DataFrame:
    """A group-averaged summary frame (the ``group_it=True`` long shape)."""
    rows = []
    for group in (1, 2):
        for cycle in (1, 2, 3):
            for variable in ("cap_charge", "cap_discharge", "ce"):
                rows.append(
                    {
                        "group": group,
                        "cycle": cycle,
                        "variable": variable,
                        "mean": 100.0 + cycle + group,
                        "std": 1.0,
                    }
                )
    return pd.DataFrame(rows)


@pytest.mark.essential
def test_collected_summary_seaborn_backend_returns_a_figure():
    pytest.importorskip("seaborn", reason="plotting extras (batch) not installed")
    import matplotlib

    matplotlib.use("Agg")

    from cellpy.plotting.collected import collected_plot

    figure = collected_plot(
        _grouped_summary_frame(),
        family_kind="summary",
        backend="seaborn",
        height=600,
    )
    assert figure is not None


@pytest.mark.essential
def test_collected_matplotlib_backend_was_removed():
    from cellpy.plotting.collected import collected_plot

    with pytest.raises(ValueError, match=r'backend="matplotlib"\) was removed'):
        collected_plot(_grouped_summary_frame(), family_kind="summary", backend="matplotlib")
