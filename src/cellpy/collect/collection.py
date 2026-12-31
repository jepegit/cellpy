"""The Collection product.

A collection is a *product, not a side effect*: a tidy frame plus provenance
(what was collected, from which batch, with which options, by which cellpy
version, when). It can be saved, re-loaded and re-plotted without
re-collecting -- ``meta.json`` next to the data makes collections reproducible
artifacts.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import polars as pl


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _cellpy_version() -> str:
    try:
        import cellpy

        return getattr(cellpy, "__version__", "unknown")
    except Exception:  # noqa: BLE001
        return "unknown"


@dataclass
class CollectionMeta:
    """Provenance for a `Collection`."""

    kind: str
    batch_name: str | None = None
    options: dict = field(default_factory=dict)
    cellpy_version: str = field(default_factory=_cellpy_version)
    created_utc: str = field(default_factory=_now_utc)
    cells_included: list[str] = field(default_factory=list)
    cells_skipped: list[str] = field(default_factory=list)
    #: True when at least one multi-member group was averaged (long
    #: ``mean``/``std`` frame; singletons may share that schema with null
    #: ``std``). ``group_it=True`` with only singletons stays wide / False.
    grouped: bool = False


@dataclass
class Collection:
    """A tidy collected frame plus its provenance."""

    data: pl.DataFrame
    kind: str  # "summary" | "cycles" | "ica" | custom
    name: str
    meta: CollectionMeta

    #: collection kind -> ``collected_plot`` family (#657, #863).
    _FAMILY = {"summary": "summary", "cycles": "cycles", "ica": "ica", "dva": "dva"}

    @property
    def is_grouped(self) -> bool:
        """True when at least one multi-member group was averaged.

        Mixed multi+singleton selections stay True (long frame). All-singleton
        ``group_it=True`` stays wide / False so callers can adapt without
        sniffing for a ``mean`` column.
        """
        return self.meta.grouped

    def to_wide(
        self, values: str, index: str = "cycle_num", columns: str = "cell"
    ) -> pl.DataFrame:
        """Explicit, tested pivot to wide layout (replaces the try/except pivots)."""
        return self.data.pivot(values=values, index=index, on=columns)

    def plot(self, *, family_kind: str | None = None, **kwargs):
        """Draw the collection via `collected_plot`.

        The drawing lives in ``cellpy.plotting``; a collection just hands
        it the tidy frame and the family. The only reconciliation needed is the
        summary family's cycle column, which the summary plotter spells
        ``cycle`` (capacity/ICA curves keep ``cycle_num`` / ``cycle``).

        For summary collections (Plotly), pass ``share_y`` / ``match_axes`` and
        optional ``y_ranges={variable: [lo, hi], ...}`` for per-facet y-limits
        (see `summary_plotter`). Same knobs apply to ``spread=True`` — do not
        poke ``fig.update_yaxes(..., row=N)`` after the fact (row numbering
        differs from the px.line path). App chrome:
        ``plotly_template``, ``layout_updates``, ``y_label_mapper``,
        ``height`` / ``height_per_panel``. Cycles / ICA: prefer ``layout=``
        (``per_cell`` / ``per_cycle``) and ``kind=`` (``line`` / ``film`` /
        ``spread``); ``layout="film"`` aliases ``kind="film"``. Unknown
        layout/kind/method values raise ``ValueError``. Plotly facet strips
        are pretty-printed by default (``Cycle N`` / cell label).

        ``layout="per_cell"`` colours by cycle: more than
        ``legend_cycle_limit`` cycles (default 8) get a colorbar instead of a
        long legend, and ``force_colorbar`` / ``force_legend`` override (#928).

        Summary facets follow the collected ``columns=`` order (top → bottom)
        unless ``order_variables=`` is given (#923); derived series (the CV
        split, a normalized retention curve) keep their own order after them.
        Default y-axis titles include units (#947).

        A ``first_rest`` collection draws one line per cell
        (`plot_first_rest`). ``x`` defaults to the collected option
        (``step_time`` unless ``x=`` was set on the collector). ``color``
        is the column that sets the colours (default ``cell``).
        ``backend="matplotlib"`` needs the ``plotting-mpl`` extra.
        ``backend="plotly"`` needs the ``batch`` extra.

        An ``ica_peaks`` collection draws the fitted peaks against cycle
        number, one line per cell and peak
        (`cellpy.ica_fit_plot.plot_peaks`: ``quantities``,
        ``only_identifiable``, ``backend``).
        """
        if (family_kind or self.kind) == "ica_peaks":
            from cellpy.ica_fit_plot import plot_peaks

            return plot_peaks(self.data, **kwargs)

        if (family_kind or self.kind) == "first_rest":
            from cellpy.collect.rest_plot import plot_first_rest

            x = kwargs.pop("x", None)
            if x is None:
                x = (self.meta.options or {}).get("x") or "step_time"
            backend = kwargs.pop("backend", "plotly")
            return plot_first_rest(self.data, x=x, backend=backend, **kwargs)

        from cellpy.plotting import collected_plot

        family = family_kind or self._FAMILY.get(self.kind, "cycles")
        frame = self.data.to_pandas()
        if family == "summary":
            if "cycle_num" in frame.columns:
                frame = frame.rename(columns={"cycle_num": "cycle"})
            requested = (self.meta.options or {}).get("columns")
            if requested and "order_variables" not in kwargs:
                kwargs = {**kwargs, "order_variables": list(requested)}
        return collected_plot(frame, family_kind=family, **kwargs)

    def to_image(self, fmt: str = "png", *, scale: float = 1.0, **plot_kwargs) -> bytes:
        """Render via `plot` and return static image bytes (needs kaleido).

        Args:
            fmt: ``png``, ``svg``, ``pdf``, ``jpg``/``jpeg``, or ``webp``.
            scale: Pixel scale factor for kaleido.
            **plot_kwargs: Forwarded to `plot`.

        Returns:
            Encoded image bytes. Use
            `image_media_type` for a download MIME type.

        Raises:
            OptionalDependencyError: If plotly or kaleido is not installed.
        """
        from cellpy.plotting import write_image

        return write_image(self.plot(**plot_kwargs), fmt, scale=scale)

    def save_figure(
        self, path: Path | str, *, scale: float = 1.0, **plot_kwargs
    ) -> Path:
        """Render via `plot` and write the figure to *path* (needs kaleido).

        The image format comes from the suffix (``.png`` when there is none).
        This is the file-writing counterpart of `to_image`;
        `save_image_files` writes a whole
        png/svg/json set from an existing figure instead.

        Args:
            path: Target file. A missing suffix defaults to ``.png``.
            scale: Pixel scale factor for kaleido.
            **plot_kwargs: Forwarded to `plot`.

        Returns:
            The path written.
        """
        path = Path(path)
        if not path.suffix:
            path = path.with_suffix(".png")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.to_image(path.suffix, scale=scale, **plot_kwargs))
        return path

    def save(
        self,
        directory: Path | str | None = None,
        formats: tuple[str, ...] = ("parquet", "csv"),
    ) -> list[Path]:
        """Save the collected **frame** (+ ``meta.json``) -- data only, no figures.

        No cwd fallback -- ``directory`` is explicit. Figures are a separate
        product: use `save_figure` to write one to disk, `to_image`
        for the bytes, or `save_image_files` for a
        png/svg/json set from a figure you already have.

        Args:
            directory: Where to write ``<name>.<fmt>`` and ``<name>.meta.json``.
            formats: Frame formats to write (``parquet``, ``csv``, ``json``,
                ``xlsx``).

        Returns:
            The paths written.
        """
        if directory is None:
            raise ValueError("save() needs an explicit directory (no cwd fallback)")
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)

        written: list[Path] = []
        for fmt in formats:
            path = directory / f"{self.name}.{fmt}"
            if fmt == "parquet":
                self.data.write_parquet(path)
            elif fmt == "csv":
                self.data.write_csv(path)
            elif fmt == "json":
                self.data.write_json(path)
            elif fmt == "xlsx":
                self._write_xlsx(path)
            else:
                raise ValueError(
                    f"unsupported collection format {fmt!r} "
                    "(supported: parquet, csv, json, xlsx)"
                )
            written.append(path)

        meta_path = directory / f"{self.name}.meta.json"
        meta_path.write_text(json.dumps(asdict(self.meta), indent=2), encoding="utf-8")
        written.append(meta_path)
        return written

    def _write_xlsx(self, path: Path) -> None:
        """Write the frame as xlsx via polars (xlsxwriter), falling back to
        pandas (openpyxl); raise a clear error if no Excel engine is installed."""
        try:
            self.data.write_excel(path)
        except (ModuleNotFoundError, ImportError):
            try:
                self.data.to_pandas().to_excel(path, index=False)
            except (ModuleNotFoundError, ImportError) as exc:
                raise RuntimeError(
                    "saving a collection as xlsx needs an Excel writer -- install "
                    "'xlsxwriter' or 'openpyxl'"
                ) from exc


def load_collection(path: Path | str) -> Collection:
    """Load a saved collection (parquet/csv frame + ``meta.json`` if present).

    ``path`` is the saved frame file, or the directory `Collection.save`
    wrote into when it holds one collection (parquet is read before csv).
    """
    path = Path(path)
    if path.is_dir():
        path = _single_saved_frame(path)
    if path.suffix == ".parquet":
        data = pl.read_parquet(path)
    elif path.suffix == ".csv":
        data = pl.read_csv(path)
    else:
        raise ValueError(f"cannot load collection from {path.suffix!r}")

    meta_path = path.with_suffix("").with_suffix(".meta.json")
    if meta_path.is_file():
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
        meta = CollectionMeta(**raw)
    else:
        meta = CollectionMeta(kind="unknown")
    return Collection(data=data, kind=meta.kind, name=path.stem, meta=meta)


def _single_saved_frame(directory: Path) -> Path:
    """The one collection frame in ``directory`` (parquet first, then csv)."""
    for suffix in (".parquet", ".csv"):
        found = sorted(directory.glob(f"*{suffix}"))
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            names = ", ".join(f.name for f in found)
            raise ValueError(
                f"{directory} holds several collections ({names}); pass the file to load"
            )
    raise ValueError(f"no saved collection (.parquet or .csv) in {directory}")
