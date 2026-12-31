"""Let `CellpyCell` use a ported (plain `InstrumentLoader`) loader.

Stage 6, epic P, step P2. `CellpyCell` still talks to "a loader" through the
legacy surface: ``loader_executor()``, ``get_raw_limits()``,
``get_raw_units()``, ``instrument_name``, and for streaming and
``append_raw`` also ``parse()`` / ``declarations()``. A ported loader is a
plain class with ``can_load()`` / ``load()`` and none of that. The
`ContractLoaderBinding` gives it that surface, so the rest of `CellpyCell`
does not change while the loaders are ported one by one.

The direction is the reverse of `legacy_adapter`, which puts the contract on a
legacy loader. Both go when `CellpyCell` calls the contract directly (P4b).

A loader module is "ported" when it defines ``LOADER``, the contract class.
`cellpy.readers.data_structures.InstrumentFactory.create` then returns a
binding instead of instantiating ``DataLoader``.
"""

from __future__ import annotations

import logging
import pathlib
from contextlib import contextmanager, nullcontext
from typing import Any, Iterator

from cellpy.readers.instruments.contract import LoaderResult

logger = logging.getLogger(__name__)

#: Used when a ported loader declares no ``raw_limits`` of its own. Same
#: values as most legacy loaders' ``get_raw_limits()``.
DEFAULT_RAW_LIMITS: dict[str, float] = {
    "current_hard": 0.000_000_000_000_1,
    "current_soft": 0.000_01,
    "stable_current_hard": 2.0,
    "stable_current_soft": 4.0,
    "stable_voltage_hard": 2.0,
    "stable_voltage_soft": 4.0,
    "stable_charge_hard": 0.001,
    "stable_charge_soft": 5.0,
    "ir_change": 0.00001,
}


def is_ported(module: Any) -> bool:
    """True if a loader module defines the contract class ``LOADER``."""
    return getattr(module, "LOADER", None) is not None


def _units_as_dict(units: Any) -> dict[str, str]:
    """A ``CellpyUnits`` (or dict) as the plain dict the legacy code expects."""
    if units is None:
        return {}
    if isinstance(units, dict):
        return dict(units)
    import dataclasses

    if dataclasses.is_dataclass(units) and not isinstance(units, type):
        return {key: value for key, value in dataclasses.asdict(units).items() if value is not None}
    return {key: value for key, value in vars(units).items() if value is not None}


@contextmanager
def _local_path(source: Any) -> Iterator[pathlib.Path]:
    """A local path for ``source``; a remote ``OtherPath`` is copied for the load.

    A local file is read where it lies (the contract only sees local paths,
    architecture plan §5.1.8).
    """
    if getattr(source, "is_external", False):
        with source.as_local() as local:
            yield local
    else:
        yield pathlib.Path(source)


def build_data(source: Any, result: LoaderResult, *, is_db: bool = False, label: Any = None) -> Any:
    """The legacy ``Data`` shell for one `LoaderResult`.

    The framework stamps what the loader does not know: the ``FileID`` and
    ``loaded_from`` of ``source`` (the original path, also when it was
    remote). The draft ``TestMeta`` and the optional ``CellMeta`` go into the
    meta boxes. ``raw`` is the result's frame (native names, pandas). The
    shell has no vendor summary table.

    Args:
        source: what was loaded (path, or a database test name).
        result: the loader's result.
        is_db: ``source`` is a database test, not a file.
        label: ``loaded_from`` to record instead of ``source``.
    """
    import pandas as pd

    from cellpy.readers import data_structures as ds
    from cellpy.readers.test_meta import apply_test_meta_to_legacy

    from cellpy.parameters.cell_schema import default_schema

    data = ds.Data()
    data.loaded_from = source if label is None else label
    fid = ds.FileID(source, is_db=is_db) if is_db else ds.FileID(source)
    data.raw_data_files.append(fid)
    data.raw = result.raw.to_pandas()
    data.raw_data_files_length.append(len(data.raw))
    # As the legacy loaders did (identify_last_data_point): update() uses it.
    datapoint = default_schema().raw.datapoint_num
    last = data.raw[datapoint].max() if datapoint in data.raw.columns and len(data.raw) else 0
    fid.last_data_point = int(last) if last and last > 0 else 0
    data.summary = pd.DataFrame()
    # Instrument units by value, as the legacy loaders stamped them (#508).
    from cellpy.parameters.internal_settings import merge_raw_units

    data.raw_units = merge_raw_units(_units_as_dict(result.raw_units))

    test_meta = result.test_meta
    if result.cell_meta is not None:
        test_meta.cell = result.cell_meta
    apply_test_meta_to_legacy(test_meta, data.meta_common, data.meta_test_dependent)
    # The legacy loaders also left these as plain attributes on Data, and
    # route_loader_meta_to_boxes keeps them set for backward compatibility.
    from cellpy.readers.test_meta import _LOADER_ORPHAN_ATTRIBUTES

    for attr in _LOADER_ORPHAN_ATTRIBUTES:
        value = getattr(data.meta_test_dependent, attr, None)
        if value is not None:
            setattr(data, attr, value)
    return data


def _instantiate(loader_cls: type[Any], instrument_config: dict | None = None) -> Any:
    """Instantiate ``loader_cls`` with the keywords it takes.

    ``keep_passthrough=True`` when offered (the legacy loaders kept columns
    without a native name), and ``instrument_config`` when offered (a
    configuration-driven loader needs its model before any file is read,
    for ``raw_limits`` / ``raw_units``).
    """
    import inspect

    try:
        parameters = dict(inspect.signature(loader_cls).parameters)
    except (TypeError, ValueError):
        parameters = {}
    kwargs: dict[str, Any] = {}
    if "keep_passthrough" in parameters:
        kwargs["keep_passthrough"] = True
    if "instrument_config" in parameters and instrument_config:
        kwargs["instrument_config"] = instrument_config
    return loader_cls(**kwargs)


class ContractLoaderBinding:
    """The legacy loader surface over a ported loader class.

    Args:
        loader_cls: the ported class (the module's ``LOADER``).
        **instrument_config: what ``set_instrument`` passed to the loader
            (``model=``, ...). Given to ``load()`` as ``instrument_config``.
    """

    def __init__(self, loader_cls: type[Any], **instrument_config: Any) -> None:
        self.loader_cls = loader_cls
        self.instrument_config = instrument_config or None
        # One instance serves the optional protocols (load_since,
        # chunked_reader) and parse()/declarations(); load() itself is
        # stateless by contract. Columns without a native name (the
        # ``date_time`` shim, vendor extras) are kept, as the legacy loaders
        # kept them, when the loader offers that switch.
        self.loader = _instantiate(loader_cls, self.instrument_config)
        self._raw_units: dict[str, str] = _units_as_dict(getattr(self.loader, "raw_units", None))
        # Read by the legacy loaders; harmless here.
        self._harmonized_prefetch_ok = False
        self.refuse_copying = False
        #: A database loader takes a test name, not a file.
        self.is_db = bool(getattr(loader_cls, "is_db", False))

    def __getattr__(self, name: str) -> Any:
        # Only called for names not found on the binding: parse,
        # declarations, load_since, chunked_reader, ... come from the loader,
        # (Protocol isinstance checks do not see these: check `.loader`.)
        if name in ("loader", "loader_cls"):
            raise AttributeError(name)
        return getattr(self.loader, name)

    @property
    def instrument_name(self) -> str:
        return self.loader_cls.name

    @property
    def raw_ext(self) -> str | None:
        """The first supported suffix without the dot (legacy ``raw_ext``)."""
        suffixes = getattr(self.loader_cls, "supported_suffixes", ()) or ()
        return suffixes[0].lstrip(".") if suffixes else None

    @property
    def config_params(self) -> Any:
        """The ``ModelParameters`` of a configuration-driven loader, else ``None``."""
        configuration = getattr(self.loader, "configuration", None)
        return configuration() if callable(configuration) else None

    def get_params(self, parameter: str) -> Any:
        """Legacy ``InstrumentFactory.query`` lookup (``instrument_name``, ``raw_ext``, ...)."""
        return getattr(self, parameter)

    def get_raw_limits(self) -> dict[str, float]:
        return dict(getattr(self.loader, "raw_limits", None) or DEFAULT_RAW_LIMITS)

    def get_raw_units(self) -> dict[str, str]:
        return dict(self._raw_units)

    def read(
        self,
        source: Any,
        *,
        refuse_copying: bool = False,
        pre_processor_hook: Any = None,
        **kwargs: Any,
    ) -> tuple[tuple[LoaderResult, ...], list[Any]]:
        """Load ``source`` and build one ``Data`` shell per result.

        Returns:
            ``(results, shells)``, in the loader's order.
        """
        if pre_processor_hook is not None:
            logger.warning(
                "%s: pre_processor_hook is not supported by ported loaders; ignored",
                self.loader_cls.name,
            )
        with nullcontext(source) if self.is_db else _local_path(source) as local:
            results = self.loader.load(local, instrument_config=self.instrument_config, **kwargs)
            if results:
                self._raw_units = _units_as_dict(results[0].raw_units) or self._raw_units
            labeller = getattr(self.loader, "source_label", None)
            shells = [
                build_data(
                    source,
                    result,
                    is_db=self.is_db,
                    label=labeller(source, result) if labeller is not None else None,
                )
                for result in results
            ]
            # Bridge until P4b: a loader can put what the contract does not
            # carry (vendor custom info, ...) on its shells.
            finisher = getattr(self.loader, "finish_legacy_data", None)
            if finisher is not None:
                for index, data in enumerate(shells):
                    finisher(data, index)
        return results, shells

    def loader_executor(self, source: Any, *args: Any, **kwargs: Any) -> Any:
        """Legacy entry (``append_raw``, ``update``): the first test's shell."""
        _, shells = self.read(source, **kwargs)
        if len(shells) > 1:
            logger.warning(
                "%s: %s holds %d tests; this path uses only the first",
                self.loader_cls.name,
                source,
                len(shells),
            )
        return shells[0]
