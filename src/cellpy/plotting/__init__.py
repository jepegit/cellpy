"""The single home for cellpy's plotting machinery.

Four generations of plotting code grew up in three modules
(``utils/plotutils.py``, ``utils/collectors.py``, and the retired
``utils/batch_tools/batch_plotters.py``), and the same figure could be produced
by paths that shared no layout logic. This package is where the shared parts
live; the plan is `architecture-plan/cellpy2-plotting-redesign-plan.md`.

| module | owns |
|---|---|
| [`cell`][cellpy.plotting.cell] | one-cell figures (``summary_plot``, ``raw_plot``, ...) |
| [`figures`][cellpy.plotting.figures] | loading and saving figures |
| [`labels`][cellpy.plotting.labels] | legend and marker post-processing |
| [`theme`][cellpy.plotting.theme] | plotly templates and colour/marker cycles |
| [`cycle_legend`][cellpy.plotting.cycle_legend] | shared legend-vs-colorbar policy for cycle colouring |
| [`spec`][cellpy.plotting.spec] | ``FigureSpec`` / ``PanelSpec`` / ``AxisSpec`` |
| [`registry`][cellpy.plotting.registry] | named ``PlotFamily`` records for ``summary_plot`` |
| [`backends`][cellpy.plotting.backends] | render protocol + plotly formation layout |
| [`prepare`][cellpy.plotting.prepare] | summary tidy-frame + ``FigureSpec`` |
| [`bundle`][cellpy.plotting.bundle] | ``save_bundle`` writes a ``.cfz`` from that pair |
| [`context`][cellpy.plotting.context] | ``CellContext`` / ``FrameContext`` |
| [`collected`][cellpy.plotting.collected] | multi-cell ``collected_plot`` (``layout=`` / ``kind=``) |
| [`batch_summary`][cellpy.plotting.batch_summary] | ``Batch.plot`` cycle-life summary |

The old locations re-export from here, so nothing that imported them breaks.

The one-cell figure functions (``summary_plot``, ``raw_plot``,
``cycle_info_plot``, ``cycles_plot``, ``ica_plot``, ``dva_plot``) are defined in
[`cell`][cellpy.plotting.cell] and are also reachable here, so
``from cellpy.plotting import summary_plot`` works. They load lazily, so that
``import cellpy.plotting`` does not pull in ``cellpy.utils.helpers`` (the
reader and batch machinery) or run ``cell``'s import-time
``logging.captureWarnings(True)``.
``cellpy.utils.plotutils`` is now a thin re-export of ``cell``.
"""

from __future__ import annotations

from cellpy.plotting.bundle import save_bundle
from cellpy.plotting.backends import (
    Backend,
    MatplotlibBackend,
    PlotlyBackend,
    get_backend,
)
from cellpy.plotting.batch_summary import batch_summary_plot
from cellpy.plotting.collected import collected_plot
from cellpy.plotting.context import CellContext, FrameContext, from_frame, from_source
from cellpy.plotting.cycle_legend import (
    DEFAULT_LEGEND_CYCLE_LIMIT,
    resolve_cycle_legend_mode,
)
from cellpy.plotting.figures import (
    IMAGE_FORMATS,
    image_media_type,
    load_figure,
    load_matplotlib_figure,
    load_plotly_figure,
    make_matplotlib_manager,
    save_matplotlib_figure,
    write_image,
)
from cellpy.plotting.labels import (
    legend_replacer,
    quantity_label,
    remove_markers,
    units_quantity_label,
)
from cellpy.plotting.prepare import prepare_summary
from cellpy.plotting.registry import (
    PlotFamily,
    _register_family as _register_family,
    families,
    get as get_family,
)
from cellpy.plotting.spec import AxisSpec, FigureSpec, PanelSpec
from cellpy.plotting.theme import make_plotly_template

__all__ = [
    "AxisSpec",
    "Backend",
    "CellContext",
    "DEFAULT_LEGEND_CYCLE_LIMIT",
    "FigureSpec",
    "FrameContext",
    "MatplotlibBackend",
    "PanelSpec",
    "PlotFamily",
    "PlotlyBackend",
    "batch_summary_plot",
    "collected_plot",
    "cycle_info_plot",
    "cycles_plot",
    "dva_plot",
    "families",
    "from_frame",
    "from_source",
    "get_backend",
    "get_family",
    "IMAGE_FORMATS",
    "ica_plot",
    "image_media_type",
    "legend_replacer",
    "load_figure",
    "load_matplotlib_figure",
    "load_plotly_figure",
    "make_matplotlib_manager",
    "make_plotly_template",
    "prepare_summary",
    "quantity_label",
    "raw_plot",
    "remove_markers",
    "resolve_cycle_legend_mode",
    "save_bundle",
    "save_matplotlib_figure",
    "summary_plot",
    "units_quantity_label",
    "write_image",
]

_CELL_FUNCTIONS = frozenset(
    {"summary_plot", "raw_plot", "cycle_info_plot", "cycles_plot", "ica_plot", "dva_plot"}
)


def __getattr__(name: str):
    if name in _CELL_FUNCTIONS:
        from cellpy.plotting import cell

        value = getattr(cell, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | _CELL_FUNCTIONS)
