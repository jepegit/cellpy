"""The `InstrumentLoader` face over built-in legacy loaders (Stage 6, P1).

Two promises:

1. Every face passes the conformance kit on the fixture its loader already
   has a golden for.
2. The face changes nothing: with ``keep_passthrough=True`` its raw frame
   equals what ``from_raw`` reads today through ``harmonize(parse())``
   (``CellpyCell._try_harmonized_raw_frame``).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from cellpy.exceptions import LoaderError
from cellpy.readers.instruments.contract import InstrumentLoader
from cellpy.readers.instruments.legacy_adapter import (
    BUILTIN_LOADERS,
    builtin_loader,
    builtin_loaders,
)
from cellpy.readers.instruments.registry import _validate_capabilities
from cellpy.readers.instruments.testing import check_loader
from tests.loader_golden_support import LOADER_GOLDEN_SPECS, LoaderGoldenSpec

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_kwargs(spec: LoaderGoldenSpec) -> dict:
    """Split the golden's ``from_raw`` kwargs into the contract's shape."""
    kwargs = dict(spec.from_raw_kwargs or {})
    config = {}
    if "model" in kwargs:
        config["model"] = kwargs.pop("model")
    if spec.instrument_file is not None:
        config["instrument_file"] = str(spec.instrument_file_path)
    if config:
        kwargs["instrument_config"] = config
    return kwargs


#: Loaders whose harmonized raw does not pass the kit yet. Each one is a real
#: finding for its P2/P3 port, not a problem in the face: ``from_raw`` reads
#: the same frame today (see the parity test below).
KNOWN_CONTRACT_GAPS = {
    "custom": "datapoint_num has nulls and restarts (custom_data_001.csv)",
    "arbin_sql_h5": "datapoint_num restarts inside the file (1, 2, 1, 2, 3, ...)",
}


def _usable(spec: LoaderGoldenSpec) -> str | None:
    if not spec.source_path.is_file():
        return f"source file missing: {spec.source}"
    try:
        builtin_loader(spec.instrument)().load(spec.source_path, **_load_kwargs(spec))
    except LoaderError as exc:
        return f"loader unavailable here: {exc}"
    return None


@pytest.mark.essential
def test_every_face_has_valid_capabilities():
    faces = builtin_loaders()
    assert set(faces) == set(BUILTIN_LOADERS)
    for name, face in faces.items():
        _validate_capabilities(face, name)
        assert issubclass(face, InstrumentLoader)
        assert face.name == name


@pytest.mark.essential
def test_builtin_loader_is_cached():
    assert builtin_loader("pec_csv") is builtin_loader("pec_csv")


@pytest.mark.essential
def test_unknown_module_raises_key_error():
    with pytest.raises(KeyError):
        builtin_loader("no_such_loader")


@pytest.mark.essential
def test_can_load_is_a_suffix_check():
    face = builtin_loader("arbin_res")()
    assert face.can_load(Path("x.RES"))
    assert not face.can_load(Path("x.csv"))
    assert not builtin_loader("arbin_sql")().can_load(Path("x.csv"))


@pytest.mark.essential
def test_bad_instrument_config_is_a_loader_error():
    with pytest.raises(LoaderError, match="instrument_config"):
        builtin_loader("pec_csv")().load(REPO_ROOT / "testdata/data/pec.csv", instrument_config=3)


@pytest.mark.essential
def test_vendor_failure_is_wrapped(tmp_path):
    missing = tmp_path / "missing.csv"
    with pytest.raises(LoaderError, match="pec_csv"):
        builtin_loader("pec_csv")().load(missing)


@pytest.mark.essential
@pytest.mark.parametrize("spec", LOADER_GOLDEN_SPECS, ids=lambda s: s.instrument)
def test_face_passes_conformance_kit(spec: LoaderGoldenSpec):
    reason = _usable(spec)
    if reason:
        pytest.skip(reason)
    if spec.instrument in KNOWN_CONTRACT_GAPS:
        pytest.xfail(KNOWN_CONTRACT_GAPS[spec.instrument])
    check_loader(builtin_loader(spec.instrument), spec.source_path, **_load_kwargs(spec))


@pytest.mark.essential
@pytest.mark.parametrize("spec", LOADER_GOLDEN_SPECS, ids=lambda s: s.instrument)
def test_face_matches_from_raw_harmonized_frame(spec: LoaderGoldenSpec):
    """With passthrough kept, the face reads exactly what ``from_raw`` reads."""
    from cellpy.readers.cellreader import CellpyCell

    reason = _usable(spec)
    if reason:
        pytest.skip(reason)
    kwargs = _load_kwargs(spec)
    config = kwargs.pop("instrument_config", {})

    cell = CellpyCell()
    cell.set_instrument(spec.instrument, **config)
    expected = cell._try_harmonized_raw_frame(source=spec.source_path, **kwargs)
    if expected is None:
        pytest.skip("from_raw keeps the legacy path for this loader")

    face = builtin_loader(spec.instrument)(keep_passthrough=True)
    (result,) = face.load(spec.source_path, instrument_config=config or None, **kwargs)
    actual = result.raw.to_pandas()

    assert list(actual.columns) == list(expected.columns)
    assert actual.equals(expected)
