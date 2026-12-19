"""Deprecation helper: once-per-call-site warnings and DEPRECATIONS.md registry."""

from __future__ import annotations

import inspect
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Set, Tuple

CallSite = Tuple[str, str, int]


@dataclass(frozen=True)
class DeprecationEntry:
    name: str
    replacement: str
    removal: str
    introduced: str = "2.0"


_REGISTRY: Dict[str, DeprecationEntry] = {}
_WARNED_SITES: Set[CallSite] = set()


def _register(name: str, replacement: str, *, removal: str = "2.1", introduced: str = "2.0") -> None:
    if name not in _REGISTRY:
        _REGISTRY[name] = DeprecationEntry(
            name=name,
            replacement=replacement,
            removal=removal,
            introduced=introduced,
        )


def warn_once(
    name: str,
    replacement: str,
    *,
    removal: str = "2.1",
    introduced: str = "2.0",
    stacklevel: int = 2,
) -> None:
    """Emit a DeprecationWarning once per call site and register in the table."""
    _register(name, replacement, removal=removal, introduced=introduced)

    frame = inspect.currentframe()
    if frame is None or frame.f_back is None:
        site: CallSite = (name, "<unknown>", 0)
    else:
        caller = frame.f_back
        site = (name, caller.f_code.co_filename, caller.f_lineno)

    if site in _WARNED_SITES:
        return
    _WARNED_SITES.add(site)

    message = f"{name} is deprecated; use {replacement} instead (removed in {removal})"
    warnings.warn(message, DeprecationWarning, stacklevel=stacklevel + 1)


def get_registry() -> Dict[str, DeprecationEntry]:
    """Return a copy of the registered deprecations (for tests and rendering)."""
    return dict(_REGISTRY)


def render_deprecations_md() -> str:
    """Render the deprecation table as markdown."""
    lines = [
        "# Deprecations",
        "",
        "Auto-generated table of registered deprecations. Regenerate with:",
        "",
        "```shell",
        "uv run python -m cellpy._deprecation",
        "```",
        "",
        "| Name | Replacement | Introduced | Removal |",
        "| --- | --- | --- | --- |",
    ]
    for entry in sorted(_REGISTRY.values(), key=lambda item: item.name):
        lines.append(
            f"| `{entry.name}` | `{entry.replacement}` | {entry.introduced} | {entry.removal} |"
        )
    lines.append("")
    return "\n".join(lines)


def write_deprecations_md(path: str | Path) -> None:
    """Write the rendered deprecation table to *path*."""
    Path(path).write_text(render_deprecations_md(), encoding="utf-8")


def _seed_known_deprecations() -> None:
    """Register deprecations that exist before any runtime call (for doc generation)."""
    # make_new_cell was removed in 2.1 (E3, #715) -- use CellpyCell.vacant.
    # Legacy header attribute access (headers_normal / _summary / _step_table,
    # the legacy_header_shim) was removed in 2.1 (E3, #715) -- use c.schema.raw /
    # c.schema.steps / c.schema.summary. No longer registered here.

    # cellpy.utils.easyplot was removed in 2.0 (#544); it is no longer a
    # pending deprecation, so it is dropped from the registry / DEPRECATIONS.md.

    # ICA 1.x shims (Converter, dqdv_cycle/cycles/np, dqdv split=/tidy=/cycle=/
    # label_direction=, the duplicate 'dq' column) were removed in 2.1 (E2, #714)
    # -- no longer registered here.

    # Plotting shims (interactive=, xlim/ylim, backend="seaborn", summary_plot_legacy)
    # were removed in 2.1 (E1, #713) -- no longer registered here.

    # The prms.* global-mutation shim (prms.Paths/Reader/... -> cellpy.config.*)
    # was removed in 2.1 (E5, #717) -- use cellpy.config (e.g. config.paths.x = y)
    # or cellpy.config.override(...). Not a pending deprecation, so not listed.

    # KEPT past 2.1 (E5, #717): the CellpyCell.mass / .nom_cap / .nom_cap_specifics
    # property facades are beloved and cheap -- deliberately NOT deprecated, so
    # they are intentionally absent from this table.

    # ocv_rlx: MultiCycleOcvFit.data/set_data (renamed to cell/set_cell in
    # 2.1, #709) were removed in 2.4 (#1372).

    # collect.IcaOptions was a thinner twin of cellpy.ica.IcaOptions
    # (cycles + resolution only). collect_ica / collect_dva now take the
    # real recipe and keep cycles/transforms as collect-level kwargs.
    # KEPT past its 2.3 removal date (#1372): cellpy-simple-gui still builds
    # cellpy.collect.options.IcaOptions(cycles=..., voltage_resolution=...).
    # Removal moved to 2.5 so the warning does not name a release that has
    # already shipped.
    _register(
        "cellpy.collect.IcaOptions",
        "cellpy.ica.IcaOptions plus cycles= / transforms=",
        removal="2.5",
        introduced="2.1",
    )

    # collected_plot(backend="matplotlib") (the seaborn alias, #925) now raises;
    # removed in 2.4 (#1372).

    # Removed in 2.4 (#1372): CellpyCell.loadcell / get_summary / set_nom_cap /
    # set_tot_mass, the make_summary selector arguments, HeadersSummary.areal_*,
    # helpers.concatenate_summaries / load_and_save_resfile, the public
    # plot_cycle_life_summary_matplotlib name, and the cellpy.utils.batch module.
    #
    # KEPT past 2.4: CellpyCell.set_mass is still used downstream (cellpy-mcp's
    # API-index tests use its docstring), so it stays registered; removal moved
    # to 2.5.
    _register("CellpyCell.set_mass", "CellpyCell.mass = value", removal="2.5", introduced="2.0")

    # The cellpy.utils.ica and cellpy.utils.collectors re-export modules warn on
    # import and go in 2.5 (#1327).
    _register("cellpy.utils.ica", "cellpy.ica", removal="2.5", introduced="2.3")
    _register(
        "cellpy.utils.collectors",
        "cellpy.collect (collectors) / cellpy.plotting (figure and legend helpers)",
        removal="2.5",
        introduced="2.3",
    )

    # The legacy (cellpy 1.x schema) runtime; deleted in X3 after the gate (#1371).
    from cellpy import legacy

    _register(legacy.DEPRECATED_NAME, legacy.REPLACEMENT, removal=legacy.REMOVAL, introduced=legacy.INTRODUCED)

    # helpers.concat_summaries has no callers left in cellpy; it goes in 2.5 (#1328).
    _register(
        "cellpy.utils.helpers.concat_summaries",
        "cellpy.collect.collect_summaries",
        removal="2.5",
        introduced="2.3",
    )

    # Private prms globals the loaders read until 2.3; now config fields (#1329).
    from cellpy.readers.instruments._settings import (
        INTRODUCED as _PRMS_INTRODUCED,
        LEGACY_PRMS_GLOBALS,
        REMOVAL as _PRMS_REMOVAL,
    )

    for name, (replacement, _default) in LEGACY_PRMS_GLOBALS.items():
        _register(
            f"cellpy.parameters.prms.{name}",
            replacement,
            removal=_PRMS_REMOVAL,
            introduced=_PRMS_INTRODUCED,
        )

    # The cellpy 1 loader shell and its processors modules go in 2.6 (P4a, #1369).
    from cellpy.readers.instruments import base as _shell

    for name in _shell.DEPRECATED_SHELL_CLASSES:
        _register(
            _shell._deprecated_name(name),
            _shell.LOADER_REPLACEMENT,
            removal=_shell.DEPRECATION_REMOVAL,
            introduced=_shell.DEPRECATION_INTRODUCED,
        )
    for module in ("pre_processors", "post_processors"):
        _register(
            f"cellpy.readers.instruments.processors.{module}",
            _shell.LOADER_REPLACEMENT,
            removal=_shell.DEPRECATION_REMOVAL,
            introduced=_shell.DEPRECATION_INTRODUCED,
        )


if __name__ == "__main__":
    _seed_known_deprecations()
    write_deprecations_md(Path(__file__).resolve().parents[2] / "DEPRECATIONS.md")
