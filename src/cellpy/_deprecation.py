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

    # ocv_rlx: MultiCycleOcvFit.data/set_data were renamed to cell/set_cell in
    # 2.1 (#709); the old names stay as deprecated aliases until 2.2. Seeded so
    # the table lists them without needing to trigger the runtime warning.
    _register(
        "MultiCycleOcvFit.data",
        "MultiCycleOcvFit.cell",
        removal="2.2",
        introduced="2.1",
    )
    _register(
        "MultiCycleOcvFit.set_data",
        "MultiCycleOcvFit.set_cell",
        removal="2.2",
        introduced="2.1",
    )

    # collect.IcaOptions was a thinner twin of cellpy.ica.IcaOptions
    # (cycles + resolution only). collect_ica / collect_dva now take the
    # real recipe and keep cycles/transforms as collect-level kwargs.
    _register(
        "cellpy.collect.IcaOptions",
        "cellpy.ica.IcaOptions plus cycles= / transforms=",
        removal="2.3",
        introduced="2.1",
    )


    _register(
        'collected_plot(backend="matplotlib")',
        'backend="plotly"',
        removal="2.3",
        introduced="2.1",
    )

    # Older deprecations that warn with a plain warnings.warn(...) instead of
    # warn_once. Registered so they show up in DEPRECATIONS.md; they had no
    # removal release; they go in 2.4 (decided 2026-12-18).
    for name, replacement in (
        ("CellpyCell.loadcell", "cellpy.get"),
        ("CellpyCell.set_mass", "CellpyCell.mass = value"),
        ("CellpyCell.set_tot_mass", "CellpyCell.tot_mass = value"),
        ("CellpyCell.set_nom_cap", "CellpyCell.nom_cap = value"),
        ("CellpyCell.get_summary", "CellpyCell.data.summary"),
        (
            "make_summary(selector=, selector_type=, exclude_types=, exclude_steps=)",
            "nothing (the arguments have no effect)",
        ),
        ("HeadersSummary.areal_charge_capacity", "the \"charge_capacity_areal\" summary column"),
        ("HeadersSummary.areal_discharge_capacity", "the \"discharge_capacity_areal\" summary column"),
        ("cellpy.utils.helpers.concatenate_summaries", "cellpy.collect.collect_summaries"),
        ("cellpy.utils.helpers.load_and_save_resfile", "cellpy.get(...).save(...)"),
        (
            "cellpy.plotting.batch_summary.plot_cycle_life_summary_matplotlib",
            "cellpy.plotting.batch_summary_plot",
        ),
    ):
        _register(name, replacement, removal="2.4", introduced="2.0")

    # The cellpy.utils.batch shim module goes in 2.4 too (decided 2026-12-18).
    for name, replacement in (
        ("init", "cellpy.batch.load"),
        ("naked", "cellpy.batch.Batch(cellpy.batch.journal.Journal(name=..., project=...))"),
        ("from_journal", "cellpy.batch.from_journal(...).link()"),
        ("load", "cellpy.batch.load"),
        ("init2", "cellpy.batch.load"),
        ("from_journal2", "cellpy.batch.from_journal"),
        ("load_journal", "cellpy.batch.from_journal"),
        ("load_pages", "cellpy.batch.read_journal(...).pages"),
        ("process_batch", "cellpy.batch.load(...)"),
        (
            "iterate_batches",
            "a loop over cellpy.batch.load(...) (see the migration guide recipe)",
        ),
    ):
        _register(f"cellpy.utils.batch.{name}", replacement, removal="2.4", introduced="2.2")

    # The cellpy.utils.ica and cellpy.utils.collectors re-export modules warn on
    # import and go in 2.5 (#1327).
    _register("cellpy.utils.ica", "cellpy.ica", removal="2.5", introduced="2.3")
    _register(
        "cellpy.utils.collectors",
        "cellpy.collect (collectors) / cellpy.plotting (figure and legend helpers)",
        removal="2.5",
        introduced="2.3",
    )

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


if __name__ == "__main__":
    _seed_known_deprecations()
    write_deprecations_md(Path(__file__).resolve().parents[2] / "DEPRECATIONS.md")
