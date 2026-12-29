"""Deprecation helper: once-per-call-site warnings and DEPRECATIONS.md registry."""

from __future__ import annotations

import inspect
import os
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Set, Tuple

CallSite = Tuple[str, str, int]

# The import path as is (not resolved), since it is compared with the file names
# of stack frames. The separator keeps packages like cellpy_mcp out.
_PACKAGE_DIR = os.path.join(os.path.dirname(__file__), "")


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
    from_outside_cellpy: bool = False,
) -> None:
    """Emit a DeprecationWarning once per call site and register in the table.

    ``from_outside_cellpy=True`` points the warning at the nearest caller that
    is not cellpy code, however deep the call is (``stacklevel`` is ignored).
    Python shows a ``DeprecationWarning`` by default only when it points at the
    user's own script or notebook.
    """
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
    if from_outside_cellpy:
        warnings.warn(message, DeprecationWarning, stacklevel=2, skip_file_prefixes=(_PACKAGE_DIR,))
    else:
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

    # collected_plot(backend="matplotlib") (the seaborn alias, #925) now raises;
    # removed in 2.4 (#1372).

    # Removed in 2.4 (#1372): CellpyCell.loadcell / get_summary / set_nom_cap /
    # set_tot_mass, the make_summary selector arguments, HeadersSummary.areal_*,
    # helpers.concatenate_summaries / load_and_save_resfile, the public
    # plot_cycle_life_summary_matplotlib name, and the cellpy.utils.batch module.
    #
    # Removed in 2.4.0b2: CellpyCell.set_mass (first kept for cellpy-mcp's
    # API-index test, which no longer needs it).

    # Removed in 2.5 (#1440): collect.IcaOptions, the cellpy.utils.ica and
    # cellpy.utils.collectors modules, helpers.concat_summaries, and the private
    # prms globals that became config fields in 2.3 (#1329).

    # The legacy (cellpy 1.x schema) runtime; deleted in X3 after the gate (#1371).
    from cellpy import legacy

    _register(legacy.DEPRECATED_NAME, legacy.REPLACEMENT, removal=legacy.REMOVAL, introduced=legacy.INTRODUCED)
    _register(
        legacy.V8_FORMAT_NAME,
        legacy.V8_FORMAT_REPLACEMENT,
        removal=legacy.REMOVAL,
        introduced=legacy.V8_FORMAT_INTRODUCED,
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
