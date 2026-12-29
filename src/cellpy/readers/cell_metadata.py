"""Names, metadata and units of a cell.

Functions take the ``CellpyCell`` as their first argument; the class keeps
thin methods for the public ones, and those methods hold the documentation.
Short properties such as ``mass`` stay on the class. The conversions between
units are in ``cellpycore.units``.
"""

import copy
import logging
import numbers
from typing import TYPE_CHECKING, Optional

import numpy as np
from cellpycore import units as core_units
from pint import UndefinedUnitError

import cellpy.internals.connections as internals
from cellpy.exceptions import MixedCycleModesError, NoDataFound
from cellpy.parameters.internal_settings import CellpyUnits
from cellpy.readers import data_structures as ds
from cellpy.readers import test_meta
from . import externals as externals

if TYPE_CHECKING:
    from cellpy.readers.cellreader import CellpyCell

logger = logging.getLogger(__name__)

#: A unit with the dimensions of each ``nom_cap_specifics``.
_NOM_CAP_SPECIFICS_UNITS = {
    "gravimetric": "mAh/g",
    "areal": "mAh/cm**2",
    "volumetric": "mAh/cm**3",
    "absolute": "mAh",
}


# The cell attribute each specific mode scales on (#1223).
_SCALE_ATTRIBUTES = {
    "gravimetric": "mass",
    "areal": "active_electrode_area",
    "volumetric": "volume",
}


def invent_a_cell_name(cell: "CellpyCell", filename=None, override=False):
    """Name the cell after its raw file(s), if it has no name yet or ``override`` is True."""
    if filename is None:
        cell.cell_name = cell.data.cell_name or "nameless"
        return
    if cell.cell_name and not override:
        return
    if isinstance(filename, (list, tuple)):
        names = [internals.OtherPath(n).stem for n in filename]
        names = [n.replace(" ", "_").replace("-", "_").replace(".", "_") for n in names]
        names = list(dict.fromkeys(names))  # unique, in file order
        if len(names) == 1:
            cell.cell_name = names[0]
        else:
            cell.cell_name = "-".join(names)
    else:
        cell.cell_name = internals.OtherPath(filename).stem


def copy_metadata(cell: "CellpyCell", new_cell: "CellpyCell") -> None:
    """Give ``new_cell`` the metadata, units and file ids of ``cell`` (no raw data, steps or summary)."""
    # A copy, so that naming the new cell does not rename the original.
    new_cell.data.meta_common = copy.copy(cell.data.meta_common)
    new_cell.data.meta_test_dependent = cell.data.meta_test_dependent
    new_cell.data._extra_tests = dict(cell.data._extra_tests)
    new_cell.data._active_test_id = cell.data._active_test_id
    new_cell.data._provenance = dict(cell.data._provenance)
    new_cell.data.external_links = dict(getattr(cell.data, "external_links", None) or {})
    new_cell.data.cycle_opening = getattr(cell.data, "cycle_opening", None)
    new_cell.data.counter_resets = list(getattr(cell.data, "counter_resets", None) or [])
    # The caller fills in the rows, and the original ones if it has them (see slicing).
    new_cell.data.cleaning_steps = list(getattr(cell.data, "cleaning_steps", None) or [])

    new_cell.data.raw_data_files = cell.data.raw_data_files
    new_cell.data.raw_data_files_length = cell.data.raw_data_files_length
    new_cell.data.raw_units = cell.data.raw_units
    new_cell.data.raw_limits = cell.data.raw_limits
    new_cell.data.raw_limits_recorded = getattr(cell.data, "raw_limits_recorded", False)

    # The nominal capacity is a number in these units (mAh or mAh/g).
    new_cell.cellpy_units = copy.deepcopy(cell.cellpy_units)
    new_cell.output_units = copy.deepcopy(cell.output_units)

    new_cell.data.loaded_from = cell.data.loaded_from
    new_cell.data._raw_id = cell.data.raw_id


def fetch_meta(
    cell: "CellpyCell",
    /,
    source: str,
    key: Optional[str] = None,
    *,
    kind: str = "cell_name",
    project: Optional[str] = None,
    apply: bool = True,
    strict: bool = False,
    **extra,
) -> tuple:
    """See ``CellpyCell.fetch_meta``."""
    from cellpy.readers import metadata_sources

    if key is None:
        key = cell.cell_name
    query = metadata_sources.MetaQuery(key=key, kind=kind, project=project, extra=extra)
    records = metadata_sources.fetch_meta(source, query, strict=strict)
    if not records:
        logger.info(f"fetch_meta: {source!r} had nothing for {query.describe()}")
        return records
    if apply:
        if len(records) > 1:
            logger.warning(
                f"fetch_meta: {source!r} returned {len(records)} records for "
                f"{query.describe()}; applying the first "
                f"(external_id={records[0].external_id!r})"
            )
        apply_meta_record(cell, records[0])
    return records


def apply_meta_record(cell: "CellpyCell", record, files=()) -> tuple:
    """Write one ``MetaRecord`` onto the legacy meta boxes and link it.

    ``files`` are the URIs cellpy opened because the record pointed at
    them (#1107); they are kept on the `ExternalLink`. Returns the
    applied field names.
    """
    from cellpycore.metadata.models import CellMeta, TestMeta

    from cellpy.readers import updating  # here, since it uses modules that import this one
    from cellpy.readers.meta_resolver import resolve_cell_meta, resolve_test_meta

    cell_record, cell_res = resolve_cell_meta(CellMeta(), external=record)
    test_record, test_res = resolve_test_meta(TestMeta(), external=record)
    test_record.cell = cell_record
    test_record.test_id = cell.data.active_test_id
    test_meta.apply_test_meta_to_legacy(test_record, cell.data.meta_common, cell.data.meta_test_dependent)
    applied = tuple(
        sorted(
            set(cell_res.fields_from_origin(record.source_name)) | set(test_res.fields_from_origin(record.source_name))
        )
    )
    if "cell_name" in applied and test_record.cell_name:
        cell._cell_name = test_record.cell_name
    link = record.link(files=files)
    from dataclasses import replace

    if not files:
        # A re-fetch on a loaded cell: keep only the refs that point at
        # the raw files this cell was read from, so they can serve as
        # ``update()`` hints (#1124) without claiming files we never opened.
        loaded = {str(f.full_name) for f in (cell.data.raw_data_files or []) if f is not None and f.full_name}
        if loaded:
            link = replace(link, file_refs=tuple(ref for ref in link.file_refs if updating.ref_points_at(ref, loaded)))
    link = replace(link, fields=applied)
    if not hasattr(cell.data, "external_links") or cell.data.external_links is None:
        cell.data.external_links = {}
    cell.data.external_links[record.source_name] = link
    logger.info(
        f"fetch_meta: applied {len(applied)} field(s) from {record.source_name!r} "
        f"(external_id={record.external_id!r}): {', '.join(applied) or '-'}"
    )
    return applied


def guard_mixed_cycle_modes(cell: "CellpyCell"):
    """Refuse engine compute when tests present carry different cycle_modes.

    The engine applies one global charge/discharge convention; running it
    on a merged object mixing e.g. anode and cathode tests would silently
    apply the wrong convention to some tests (per-test engine
    polarity is future work).
    """
    try:
        modes = test_meta.cycle_modes_in_data(cell.data)
    except NoDataFound:
        return
    if len(modes) > 1:
        raise MixedCycleModesError(
            f"tests in this object carry different cycle_modes {sorted(modes)} "
            f"(test_ids: {cell.data.tests.test_ids}); the engine applies one "
            "global convention, so computing steps/summary would be wrong for "
            "some tests. Per-test engine polarity is tracked in #507/#510."
        )


def nom_cap_specifics_from_unit(nominal_capacity):
    """The ``nom_cap_specifics`` that the unit of ``nominal_capacity`` implies.

    ``None`` when it has no unit (a plain number) or not one of a capacity.
    """
    if nominal_capacity is None or isinstance(nominal_capacity, numbers.Number):
        return None
    try:
        dimensionality = ds.Q(nominal_capacity).dimensionality
    except (ValueError, UndefinedUnitError):
        return None
    for specifics, unit in _NOM_CAP_SPECIFICS_UNITS.items():
        if dimensionality == ds.Q(1.0, unit).dimensionality:
            return specifics
    return None


def parse_cellpy_unit(cell: "CellpyCell", value, parameter):
    """Parse for unit, update cellpy_units class, and return magnitude."""
    if isinstance(value, numbers.Number):
        return value
    logger.critical(f"Parsing {parameter} ({value})")

    try:
        c = ds.Q(value)
        c_unit = c.units
        cell.cellpy_units[parameter] = f"{c_unit}"
        logger.critical(f"Updated your cellpy_units['{parameter}'] to '{c_unit}'")
        c = c.magnitude
    except ValueError:
        logger.debug(f"Could not parse {value}")
        return
    return c


def set_nom_cap_specifics(cell: "CellpyCell", c: str) -> None:
    """Set ``nom_cap_specifics`` and the unit of the nominal capacity that goes with it."""
    if c.lower() == "areal":
        cell.cellpy_units.nominal_capacity = f"{cell.cellpy_units.charge}/{cell.cellpy_units.specific_areal}"
    elif c.lower() == "gravimetric":
        cell.cellpy_units.nominal_capacity = f"{cell.cellpy_units.charge}/{cell.cellpy_units.specific_gravimetric}"
    elif c.lower() == "volumetric":
        cell.cellpy_units.nominal_capacity = f"{cell.cellpy_units.charge}/{cell.cellpy_units.specific_volumetric}"
    elif c.lower() == "absolute":
        cell.cellpy_units.nominal_capacity = f"{cell.cellpy_units.charge}"
    else:
        logger.warning(f"Unknown nominal capacity specific: {c}")
        return
    cell.data.meta_common.nom_cap_specifics = c.lower()


def with_cellpy_unit(cell: "CellpyCell", parameter, as_str=False):
    """See ``CellpyCell.with_cellpy_unit``."""
    _look_up = {
        "nom_cap": "nominal_capacity",
        "active_electrode_area": "area",
    }
    _parameter = parameter
    if parameter in _look_up.keys():
        _parameter = _look_up[parameter]

    try:
        _unit = cell.cellpy_units[_parameter]
    except KeyError:
        logger.warning("Did not find any units registered for %s", parameter)
        return

    try:
        _value = getattr(cell.data, parameter)
    except AttributeError:
        logger.warning("%s is not a valid cellpy data attribute (but the unit is %s)", parameter, _unit)
        return

    if as_str:
        return f"{_value} {_unit}"

    return ds.Q(_value, _unit)


def to_cellpy_unit(cell: "CellpyCell", value, physical_property):
    """See ``CellpyCell.to_cellpy_unit``."""
    # Delegated to cellpycore.units.convert_value (#451); pint Quantity
    # inputs are handled here since core's public API takes plain values.
    if isinstance(value, externals.pint.Quantity):
        return value.to(cell.cellpy_units[physical_property]).m
    try:
        raw_units = cell.data.raw_units
    except NoDataFound:
        raise NoDataFound(
            "If you dont have any cells you cannot convert"
            " values to cellpy units without providing what"
            " unit to convert from!"
        ) from None
    return core_units.convert_value(
        value,
        physical_property,
        from_units=raw_units,
        to_units=cell.cellpy_units,
    )


def get_converter_to_specific(
    cell: "CellpyCell",
    dataset: ds.Data = None,
    value: float = None,
    from_units: CellpyUnits = None,
    to_units: CellpyUnits = None,
    mode: str = "gravimetric",
) -> float:
    """See ``CellpyCell.get_converter_to_specific``."""
    # TODO @jepe: implement handling of edge-cases
    # TODO @jepe: fix all the instrument readers (replace floats in raw_units with strings)
    # Delegated to cellpycore.units (unit plan Phase 2); the core
    # port is the extended verbatim copy, guarded by converter-parity
    # fixtures on both sides.
    if mode is None:
        return 1.0
    if dataset is None:
        dataset = cell.data
    if _has_non_positive_scale(dataset, value, mode):
        return np.nan
    return core_units.get_converter_to_specific(
        data=dataset,
        value=value,
        from_units=from_units,
        to_units=to_units or cell.cellpy_units,
        mode=mode,
    )


def _has_non_positive_scale(dataset, value, mode) -> bool:
    """Check if the value a specific mode scales on is zero or negative.

    A metadata source can give a mass (or area, volume) of 0 when the value
    is not stored. It cannot be used for scaling, so it is treated as missing
    and a warning is logged (#1223).
    """
    attribute = _SCALE_ATTRIBUTES.get(mode)
    if attribute is None:
        return False
    if value is not None:
        scale, source = value, "given as value"
    else:
        scale, source = getattr(dataset, attribute, None), "from the cell metadata"
    if isinstance(scale, str):
        try:
            scale = core_units.Q(scale).magnitude
        except Exception:
            # cellpycore reports strings it cannot parse
            return False
    if not isinstance(scale, numbers.Real) or scale > 0:
        return False
    logger.warning(f"{attribute} is {scale} ({source}): {mode} values will be NaN")
    return True
