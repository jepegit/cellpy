"""Draw the traces from `collect_first_rest`.

Plotly is the default, same as the other collectors (``cellpy[batch]``).
``backend="matplotlib"`` draws with matplotlib and needs the
``plotting-mpl`` extra. Neither library is imported until that backend
is asked for.

This module lives under ``collect`` so a plotly plot does not import
``cellpy.plotting`` (that package imports matplotlib at import time).
"""

from __future__ import annotations

import importlib.util
from typing import Any

import pandas as pd

_X_LABELS = {
    "step_time": "Step time",
    "test_time": "Test time",
    "datapoint_num": "Data point",
}


def plot_first_rest(
    frame: Any,
    *,
    x: str = "step_time",
    y: str = "potential",
    color: str = "cell",
    backend: str = "plotly",
    height: float | None = None,
    width: float | None = None,
) -> Any:
    """Plot one line per collected step, coloured by cell.

    Args:
        frame: tidy frame from `collect_first_rest` (pandas or polars).
        x: horizontal column. Default ``step_time``.
        y: vertical column. Default ``potential``.
        color: column that sets the colours. Default ``cell``. With every
            step collected, ``cycle_num`` shows the change over the test.
        backend: ``plotly`` or ``matplotlib``. ``seaborn`` (the static
            backend of the other collectors) draws the matplotlib figure.
        height: figure height (pixels on plotly).
        width: figure width (pixels on plotly).

    Returns:
        A plotly or matplotlib figure.

    Raises:
        ValueError: the frame is empty, ``x``, ``y`` or ``color`` is
            missing, or ``backend`` is unknown.
        OptionalDependencyError: the chosen backend is not installed.
    """
    frame = _as_pandas(frame)
    if frame is None or len(frame) == 0:
        raise ValueError("first-rest frame is empty")
    needed = (x, y) if color == "cell" else (x, y, color)
    missing = [name for name in needed if name not in frame.columns]
    if missing:
        raise ValueError(f"first-rest frame has no column {missing[0]!r} (columns: {list(frame.columns)})")

    # A frame of one cell can come without a ``cell`` column; then there is one line.
    color_column = color if color in frame.columns else None
    frame = _break_line_between_steps(frame.reset_index(drop=True), y, color_column)

    key = (backend or "plotly").strip().lower()
    if key in ("matplotlib", "seaborn"):
        return _plot_matplotlib(frame, x=x, y=y, color=color_column)
    if key == "plotly":
        return _plot_plotly(frame, x=x, y=y, color=color_column, height=height, width=width)
    raise ValueError(f"unknown first-rest backend {backend!r} (known: plotly, matplotlib, seaborn)")


def _as_pandas(frame: Any) -> Any:
    if frame is None:
        return None
    if hasattr(frame, "to_pandas"):
        return frame.to_pandas()
    return frame


def _break_line_between_steps(frame, y: str, color: str | None):
    """Put a row without a ``y`` value before each step that continues a line.

    The line then has a gap between two steps. One line with gaps is much
    faster to draw than one line per step when a test has many steps. A
    tester loop can visit one step many times in a cycle; the step time then
    starts again, and there is a gap there too.
    """
    # Compare each row with the one above it; the first row starts a line anyway.
    above = frame.shift()
    new_cell = frame["cell"] != above["cell"] if "cell" in frame.columns else False
    starts = pd.Series(new_cell, index=frame.index)
    if "step_order" in frame.columns:
        starts |= frame["step_order"] != above["step_order"]
    if "step_time" in frame.columns:
        starts |= frame["step_time"] < above["step_time"]
    needs_gap = starts.copy()
    if color == "cell":
        # Each cell has its own line, so there is nothing to break at its first row.
        needs_gap &= ~new_cell
    needs_gap.iloc[0] = False
    if not needs_gap.any():
        return frame

    piece = starts.cumsum()
    gaps = frame.loc[needs_gap].assign(**{y: float("nan")})
    # The gap rows come first and the sort is stable, so each one ends up in
    # front of the piece it was copied from.
    combined = pd.concat([gaps, frame])
    pieces = pd.concat([piece.loc[needs_gap], piece]).to_numpy()
    return combined.iloc[pieces.argsort(kind="stable")].reset_index(drop=True)


def _axis_label(name: str) -> str:
    return _X_LABELS.get(name, name)


def _plot_plotly(frame, *, x: str, y: str, color: str | None, height, width):
    if importlib.util.find_spec("plotly") is None:
        from cellpy.exceptions import OptionalDependencyError

        raise OptionalDependencyError(
            "first-rest plot(backend='plotly') needs plotly, which is not "
            "installed. Install the extra with:  pip install cellpy[batch]"
        )
    import plotly.express as px

    kwargs = {
        "x": x,
        "y": y,
        "labels": {x: _axis_label(x), y: "Potential"},
    }
    if color is not None:
        kwargs["color"] = color
    kwargs["hover_data"] = [
        name for name in ("cell", "cycle_num", "step_num", "step_type") if name in frame.columns
    ]
    fig = px.line(frame, **kwargs)
    layout = {}
    if height is not None:
        layout["height"] = height
    if width is not None:
        layout["width"] = width
    if layout:
        fig.update_layout(**layout)
    return fig


def _require_matplotlib(context: str) -> None:
    if importlib.util.find_spec("matplotlib") is not None:
        return
    from cellpy.exceptions import OptionalDependencyError

    raise OptionalDependencyError(
        f"{context} needs matplotlib, which is not installed. "
        "Install the extra with:  pip install cellpy[plotting-mpl]"
    )


def _plot_matplotlib(frame, *, x: str, y: str, color: str | None):
    _require_matplotlib("first_rest plot(backend='matplotlib')")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots()
    if color is not None:
        for label, group in frame.groupby(color, sort=False):
            ax.plot(group[x], group[y], label=str(label))
        ax.legend(title=None if color == "cell" else color)
    else:
        ax.plot(frame[x], frame[y])
    ax.set_xlabel(_axis_label(x))
    ax.set_ylabel("Potential")
    return fig
