"""Options of the collected ``summary_plotter`` that no other test covers."""

from __future__ import annotations

import pandas as pd
import pytest

pytest.importorskip("plotly", reason="plotting extras (batch) not installed")

from cellpy.plotting import theme  # noqa: E402
from cellpy.plotting.collected import summary_plotter  # noqa: E402

VARIABLES = ("charge_capacity_gravimetric", "coulombic_efficiency")


@pytest.fixture
def frame() -> pd.DataFrame:
    theme.make_collector_templates()
    return pd.DataFrame(
        [
            {"cycle": cycle, "cell": cell, "variable": variable, "value": 90.0 + cycle}
            for cell in ("a", "b")
            for variable in VARIABLES
            for cycle in (1, 2, 3)
        ]
    )


def panel_height(axis) -> float:
    bottom, top = axis.domain
    return top - bottom


def test_height_fractions_decide_the_height_of_the_rows(frame):
    plain = summary_plotter(frame, group_cells=False)
    fig = summary_plotter(frame, group_cells=False, height_fractions=[0.25, 0.75])

    assert panel_height(plain.layout.yaxis) == pytest.approx(panel_height(plain.layout.yaxis2))
    heights = sorted([panel_height(fig.layout.yaxis), panel_height(fig.layout.yaxis2)])
    assert heights[1] / heights[0] == pytest.approx(3)
    assert len(fig.data) == len(plain.data)


def test_height_fractions_for_another_number_of_rows_are_ignored(frame):
    plain = summary_plotter(frame, group_cells=False)
    fig = summary_plotter(frame, group_cells=False, height_fractions=[0.2, 0.3, 0.5])

    assert fig.to_dict() == plain.to_dict()


def test_y_ranges_warning_points_at_the_caller(frame):
    pytest.importorskip("seaborn", reason="plotting extras (batch) not installed")

    with pytest.warns(UserWarning, match="y_ranges is only applied") as caught:
        summary_plotter(frame, backend="seaborn", group_cells=False, y_ranges={VARIABLES[0]: [0, 1]})

    assert __file__ in [entry.filename for entry in caught if "y_ranges" in str(entry.message)]


@pytest.mark.parametrize("group_cells", [True, False])
def test_group_cells_makes_no_difference_for_averaged_groups(group_cells):
    """The cells are already averaged. ``group_cells`` used to give a TypeError here."""
    averaged = pd.DataFrame(
        {
            "group": [1, 1, 2, 2],
            "cycle": [1, 2, 1, 2],
            "variable": "charge_capacity_gravimetric",
            "mean": [10.0, 9.0, 8.0, 7.0],
            "std": [0.1, 0.2, 0.1, 0.2],
        }
    )

    figure = summary_plotter(averaged, group_cells=group_cells)

    assert figure.to_json() == summary_plotter(averaged).to_json()
