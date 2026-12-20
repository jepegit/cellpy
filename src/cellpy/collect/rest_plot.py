"""Draw a collected first-rest trace.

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
    backend: str = "plotly",
    height: float | None = None,
    width: float | None = None,
) -> Any:
    """Plot one first-rest line per cell.

    Args:
        frame: tidy frame from `collect_first_rest` (pandas or polars).
        x: horizontal column. Default ``step_time``.
        y: vertical column. Default ``potential``.
        backend: ``plotly`` or ``matplotlib``. ``seaborn`` (the static
            backend of the other collectors) draws the matplotlib figure.
        height: figure height (pixels on plotly).
        width: figure width (pixels on plotly).

    Returns:
        A plotly or matplotlib figure.

    Raises:
        ValueError: the frame is empty, ``x`` or ``y`` is missing, or
            ``backend`` is unknown.
        OptionalDependencyError: the chosen backend is not installed.
    """
    frame = _as_pandas(frame)
    if frame is None or len(frame) == 0:
        raise ValueError("first-rest frame is empty")
    missing = [name for name in (x, y) if name not in frame.columns]
    if missing:
        raise ValueError(f"first-rest frame has no column {missing[0]!r} (columns: {list(frame.columns)})")

    key = (backend or "plotly").strip().lower()
    if key in ("matplotlib", "seaborn"):
        return _plot_matplotlib(frame, x=x, y=y)
    if key == "plotly":
        return _plot_plotly(frame, x=x, y=y, height=height, width=width)
    raise ValueError(f"unknown first-rest backend {backend!r} (known: plotly, matplotlib, seaborn)")


def _as_pandas(frame: Any) -> Any:
    if frame is None:
        return None
    if hasattr(frame, "to_pandas"):
        return frame.to_pandas()
    return frame


def _axis_label(name: str) -> str:
    return _X_LABELS.get(name, name)


def _plot_plotly(frame, *, x: str, y: str, height, width):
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
    if "cell" in frame.columns:
        kwargs["color"] = "cell"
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


def _plot_matplotlib(frame, *, x: str, y: str):
    _require_matplotlib("first_rest plot(backend='matplotlib')")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots()
    if "cell" in frame.columns:
        for label, group in frame.groupby("cell", sort=False):
            ax.plot(group[x], group[y], label=str(label))
        ax.legend()
    else:
        ax.plot(frame[x], frame[y])
    ax.set_xlabel(_axis_label(x))
    ax.set_ylabel("Potential")
    return fig
