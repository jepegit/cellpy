"""An `InstrumentLoader` face for the built-in legacy ``DataLoader`` classes.

Stage 6, epic P, step P1. The built-in loaders still subclass the cellpy 1
shell (``BaseLoader`` / ``AutoLoader`` / ``TxtLoader``), but each already has
the two-stage entry points ``parse()`` and ``declarations()``. This module
wraps those two calls, plus `harmonize`, behind the contract in
`cellpy.readers.instruments.contract`, so that the framework can call
``can_load()`` / ``load()`` on every loader before any of them is ported.

Why a wrapper class and not a mixin on ``DataLoader``: the legacy shell uses
``name`` as the *file path* property (``AtomicLoad.name``), while the
contract needs a class-level ``name`` (the loader id). The two cannot live on
one class, so the face is a separate class that builds a fresh ``DataLoader``
for every ``load()`` call. That also keeps the face stateless across calls, as
the contract requires.

When a loader is ported (P2 / P3) its module gets a plain class with
``can_load`` / ``load``, and its row in `BUILTIN_LOADERS` is removed.

Example::

    from cellpy.readers.instruments.legacy_adapter import builtin_loader

    PecLoader = builtin_loader("pec_csv")
    (result,) = PecLoader().load(Path("testdata/data/pec.csv"))
"""

from __future__ import annotations

import importlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from cellpy.exceptions import LoaderError
from cellpy.readers.instruments.contract import LoaderResult

_INSTRUMENTS_PACKAGE = "cellpy.readers.instruments"


@dataclass(frozen=True)
class LegacyLoaderSpec:
    """Routing metadata for one built-in legacy loader module.

    Attributes:
        module: module name inside ``cellpy.readers.instruments``; also the
            loader id (``name``) the registry routes on.
        instrument: the instrument family, e.g. ``"arbin"``.
        supported_suffixes: lowercase dotted suffixes. Empty for loaders that
            read from a database instead of a file.
    """

    module: str
    instrument: str
    supported_suffixes: tuple[str, ...]


#: Built-in loaders that still use the legacy shell. One row per module.
#: A row is deleted when its loader is ported to a plain Protocol class.
BUILTIN_LOADERS: dict[str, LegacyLoaderSpec] = {
    spec.module: spec
    for spec in (
        LegacyLoaderSpec("arbin_res", "arbin", (".res",)),
        LegacyLoaderSpec("arbin_sql", "arbin", ()),
        LegacyLoaderSpec("arbin_sql_7", "arbin", ()),
        LegacyLoaderSpec("arbin_sql_csv", "arbin", (".csv",)),
        LegacyLoaderSpec("arbin_sql_h5", "arbin", (".h5",)),
        LegacyLoaderSpec("arbin_sql_xlsx", "arbin", (".xlsx",)),
        LegacyLoaderSpec("batmo_bdf", "batmo", (".csv",)),
        LegacyLoaderSpec("biologics_mpr", "biologics", (".mpr",)),
        LegacyLoaderSpec("custom", "custom", ()),
        LegacyLoaderSpec("ext_nda_reader", "neware", (".nda", ".ndax")),
        LegacyLoaderSpec("local_instrument", "local", ()),
        LegacyLoaderSpec("maccor_txt", "maccor", (".txt",)),
        LegacyLoaderSpec("neware_nda", "neware", (".nda", ".ndax")),
        LegacyLoaderSpec("neware_txt", "neware", (".csv",)),
        LegacyLoaderSpec("neware_xlsx", "neware", (".xlsx",)),
        LegacyLoaderSpec("pec_csv", "pec", (".csv",)),
    )
}


def _init_kwargs(instrument_config: object | None) -> dict[str, Any]:
    """Turn the contract's ``instrument_config`` into ``DataLoader(**kwargs)``.

    ``None`` means the loader's defaults. A string is a model name (the old
    ``set_instrument(model=...)``). A mapping is passed on as keyword
    arguments, e.g. ``{"instrument_file": "my.yml"}`` for ``custom``.
    """
    if instrument_config is None:
        return {}
    if isinstance(instrument_config, str):
        return {"model": instrument_config}
    if isinstance(instrument_config, Mapping):
        return dict(instrument_config)
    raise LoaderError(
        f"instrument_config must be None, a model name or a mapping of loader "
        f"keyword arguments, not {type(instrument_config).__name__}"
    )


class LegacyLoaderAdapter:
    """Base of the generated faces. Use `builtin_loader` to get one.

    Subclasses set the three capability attributes and ``module``.
    """

    name: ClassVar[str]
    instrument: ClassVar[str]
    supported_suffixes: ClassVar[tuple[str, ...]]
    #: Module inside ``cellpy.readers.instruments`` that defines ``DataLoader``.
    module: ClassVar[str]

    def __init__(self, *, keep_passthrough: bool = False) -> None:
        """
        Args:
            keep_passthrough: keep the columns that ``harmonize`` passes
                through without a native name (for example the one-release
                ``date_time`` shim). ``False`` gives a frame with native
                columns only, which is what the contract and the conformance
                kit expect. The ``from_raw`` boundary in P1 passes ``True`` so
                that its output does not change.
        """
        self.keep_passthrough = keep_passthrough

    def can_load(self, source: Path) -> bool:
        """Suffix check only. Never opens the file."""
        return Path(source).suffix.lower() in self.supported_suffixes

    def load(
        self,
        source: Path,
        *,
        instrument_config: object | None = None,
        **kwargs: object,
    ) -> tuple[LoaderResult, ...]:
        """Run ``parse()``, ``declarations()`` and ``harmonize()`` once.

        The draft ``TestMeta`` (start time, tester test id, channel, creator,
        schedule file) comes from the legacy ``loader()`` shell, which reuses
        the cached parse; see `cellpy.readers.test_meta.draft_test_meta`.

        Args:
            source: local path (or, for database loaders, the test name).
            instrument_config: ``None``, a model name, or a mapping of
                ``DataLoader`` keyword arguments (see `_init_kwargs`).
            **kwargs: forwarded to ``DataLoader.parse`` (``bad_steps``,
                ``data_points``, ``sep``, ...). ``refuse_copying`` is set on
                the loader instead, because not every ``parse`` accepts it.
                See `cellpy.readers.instruments.legacy_adapter.read_legacy`.

        Returns:
            A 1-tuple; the legacy loaders read one test per source.

        Raises:
            LoaderError: wrapping any failure in the legacy loader.
        """
        try:
            module = importlib.import_module(f"{_INSTRUMENTS_PACKAGE}.{self.module}")
            loader = module.DataLoader(**_init_kwargs(instrument_config))
        except Exception as exc:  # noqa: BLE001 - the contract wraps every vendor failure
            raise LoaderError(f"{self.name}: could not load {source}: {exc}") from exc
        result, _ = read_legacy(
            loader, source, keep_passthrough=self.keep_passthrough, **kwargs
        )
        return (result,)


def read_legacy(
    loader: Any,
    source: Any,
    *,
    keep_passthrough: bool = True,
    refuse_copying: bool = False,
    pre_processor_hook: Any = None,
    wrap_errors: bool = True,
    **kwargs: Any,
) -> tuple[LoaderResult, Any]:
    """Read one source with a legacy ``DataLoader`` instance.

    This is the one implementation behind the faces and behind
    ``CellpyCell.from_raw`` (which passes the loader that ``set_instrument``
    configured, so locally registered loader modules work too).

    Steps: ``parse()`` → ``declarations()`` → ``harmonize()`` gives the raw
    frame; then the legacy ``loader()`` shell runs on the same instance. The
    shell reuses the cached parse, and ``_harmonized_prefetch_ok`` tells it
    that the raw frame it would build is not needed, so the file is read once
    (#560, #902). The shell supplies what the contract does not carry yet:
    the ``FileID``, the vendor summary table, and the metadata boxes.

    Args:
        loader: a legacy ``DataLoader`` instance.
        source: the file (``OtherPath`` or path), or the test name for a
            database loader.
        keep_passthrough: keep columns ``harmonize`` passes through without a
            native name (see `LegacyLoaderAdapter`).
        refuse_copying: read a local file in place instead of copying it.
        pre_processor_hook: given to the legacy ``loader()`` as before.
        wrap_errors: wrap vendor failures in ``LoaderError`` (the contract).
            ``from_raw`` passes ``False`` so its callers keep seeing the
            exceptions they saw before (``OSError``, ``NoDataFound``, ...).
        **kwargs: forwarded to ``parse()`` and ``loader()``.

    Returns:
        ``(result, shell)``: the `LoaderResult` (draft ``TestMeta`` from the
        shell) and the legacy ``Data`` shell.

    Raises:
        LoaderError: wrapping any failure in the legacy loader.
    """
    from cellpycore.config import default_schema

    from cellpy.readers.instruments.harmonize import harmonize
    from cellpy.readers.test_meta import draft_test_meta

    name = getattr(loader, "instrument_name", type(loader).__module__)
    try:
        if refuse_copying:
            loader.refuse_copying = True
        vendor = loader.parse(source, **kwargs)
        declarations = loader.declarations()
        raw = harmonize(vendor, declarations, strict=False)
        del vendor
        loader._harmonized_prefetch_ok = True
        shell = loader.loader_executor(
            source,
            refuse_copying=refuse_copying,
            pre_processor_hook=pre_processor_hook,
            **kwargs,
        )
        if shell is None or not shell.has_data:
            raise OSError(f"Could not read any data from {source}. Aborting.")
        test_meta = draft_test_meta(shell)
    except LoaderError:
        raise
    except Exception as exc:  # noqa: BLE001 - the contract wraps every vendor failure
        if not wrap_errors:
            raise
        raise LoaderError(f"{name}: could not load {source}: {exc}") from exc

    if not keep_passthrough:
        known = set(default_schema().raw.ordered_names())
        raw = raw.select([column for column in raw.columns if column in known])
    result = LoaderResult(raw=raw, raw_units=declarations.raw_units, test_meta=test_meta)
    return result, shell


_FACES: dict[str, type[LegacyLoaderAdapter]] = {}


def builtin_loader(module: str) -> type[LegacyLoaderAdapter]:
    """The `InstrumentLoader` class for one built-in legacy loader.

    The class is built once per module and cached, so two calls return the
    same class.

    Raises:
        KeyError: if ``module`` is not in `BUILTIN_LOADERS`.
    """
    if module not in _FACES:
        spec = BUILTIN_LOADERS[module]
        class_name = "".join(part.title() for part in module.split("_")) + "Loader"
        _FACES[module] = type(
            class_name,
            (LegacyLoaderAdapter,),
            {
                "__module__": __name__,
                "__doc__": f"`InstrumentLoader` face for ``{module}.DataLoader``.",
                "name": spec.module,
                "instrument": spec.instrument,
                "supported_suffixes": spec.supported_suffixes,
                "module": spec.module,
            },
        )
    return _FACES[module]


def builtin_loaders() -> dict[str, type[LegacyLoaderAdapter]]:
    """Every built-in legacy loader as an `InstrumentLoader` class, by name."""
    return {module: builtin_loader(module) for module in BUILTIN_LOADERS}
