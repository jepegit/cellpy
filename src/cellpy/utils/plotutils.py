# -*- coding: utf-8 -*-
"""
Utilities for helping to plot cellpy-data.

The implementations live in [`cellpy.plotting`][cellpy.plotting] (the one-cell
figure functions in [`cellpy.plotting.cell`][cellpy.plotting.cell]). This
module re-exports them so existing ``from cellpy.utils.plotutils import ...``
code keeps working. New code should import from ``cellpy.plotting``.
"""

from cellpy.plotting import cell as _cell
from cellpy.plotting.cell import (  # noqa: F401
    COLOR_DICT,
    IMAGE_TO_FILE_TIMEOUT,
    PLOTLY_BASE_TEMPLATE,
    PLOTLY_BLANK_LABEL,
    SYMBOL_DICT,
    SummaryPlotConfig,
    SummaryPlotInfo,
    _MAPPING_FRAME,
    _NORMALIZED_CYCLE_INDEX,
    _cell_and_output_path,
    _check_cycles_plotter_matplotlib,
    _check_cycles_plotter_plotly,
    _check_plotter_matplotlib,
    _check_plotter_plotly,
    _check_summary_plotter_plotly,
    _check_summary_plotter_seaborn,
    _get_capacity_unit,
    _has_special_top_row,
    _hdr_journal,
    _image_exporter_plotly,
    _plotly_label_dict,
    _plotly_top_row_label,
    _resolve_plot_backend,
    _resolve_summary_column,
    _resolve_summary_columns,
    _seaborn_top_row_label,
    create_colormarkerlist,
    create_colormarkerlist_for_journal,
    create_plotly_default_template,
    cycle_info_plot,
    cycles_plot,
    dva_plot,
    ica_plot,
    load_figure,
    load_matplotlib_figure,
    load_plotly_figure,
    make_matplotlib_manager,
    notebook_docstring_printer,
    partition_summary_cv_steps,
    plot_registry,
    plotly_available,
    raw_plot,
    save_image_files,
    save_matplotlib_figure,
    seaborn_available,
    set_plotly_template,
    summary_plot,
    supported_backends,
)
from cellpy.plotting.headers import LiveHeaders as _LiveHeaders  # noqa: F401
from cellpy.plotting.labels import legend_replacer as _plotly_legend_replacer  # noqa: F401
from cellpy.plotting.labels import remove_markers as _plotly_remove_markers  # noqa: F401
from cellpy.plotting.theme import make_plotly_template as _make_plotly_template  # noqa: F401


def __getattr__(name: str):
    # Anything else that used to be a module attribute here (``plt``, ``pd``,
    # ``helpers``, ``logger``, ...) is looked up on the implementation module.
    try:
        return getattr(_cell, name)
    except AttributeError:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from None
