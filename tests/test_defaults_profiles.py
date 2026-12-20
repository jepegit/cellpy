"""Defaults profiles: what cellpy assumes about a cell with no metadata (#1248)."""

import warnings

import pytest

import cellpy
from cellpy import config
from cellpy.config import profiles
from cellpy.readers.cellreader import PlaceholderMetadataWarning


@pytest.fixture
def pec_file(parameters):
    return parameters.pec_file_path


@pytest.mark.parametrize(
    "instrument, expected",
    [
        ("pec_csv", "cell"),
        ("neware_txt", "cell"),
        ("neware_nda", "cell"),
        ("maccor_txt", "cell"),
        ("arbin_res", "material"),
        ("biologics_mpr", "material"),
        (None, "material"),
    ],
)
def test_profile_follows_the_instrument(instrument, expected, monkeypatch):
    monkeypatch.setattr(config.defaults, "profile", None)
    assert profiles.profile_name_for(instrument) == expected


def test_configured_profile_wins_over_the_instrument(monkeypatch):
    monkeypatch.setattr(config.defaults, "profile", "electrode")
    assert profiles.profile_for("pec_csv").nom_cap_specifics == "areal"
    assert profiles.profile_for("arbin_res").cycle_mode == "full_cell"


def test_unknown_configured_profile_raises(monkeypatch):
    monkeypatch.setattr(config.defaults, "profile", "battery")
    with pytest.raises(ValueError, match="config.defaults.profile"):
        profiles.profile_name_for("pec_csv")


def test_configured_values_win_over_the_profile(monkeypatch):
    monkeypatch.setattr(config.defaults, "profile", None)
    monkeypatch.setattr(config.reader, "cycle_mode", "anode")
    monkeypatch.setattr(config.defaults.materials, "default_nom_cap_specifics", "gravimetric")
    assert profiles.default_cycle_mode("pec_csv") == "anode"
    assert profiles.default_nom_cap_specifics("pec_csv") == "gravimetric"


@pytest.mark.parametrize(
    "given, stored",
    [
        ("fullcell", "full_cell"),
        ("Full", "full_cell"),
        ("normal", "full_cell"),
        ("standard", "full_cell"),
        ("inverted", "anode"),
        ("anode", "anode"),
        ("cathode", "cathode"),
        ("something", "something"),
        (None, None),
    ],
)
def test_cycle_mode_spellings(given, stored):
    assert profiles.normalize_cycle_mode(given) == stored


def test_pec_load_uses_the_cell_profile_and_warns_about_placeholders(pec_file, monkeypatch):
    monkeypatch.setattr(config.defaults, "profile", None)
    with pytest.warns(PlaceholderMetadataWarning, match="nominal_capacity"):
        c = cellpy.get(pec_file, instrument="pec_csv")
    assert c.cycle_mode == "full_cell"
    assert c.nom_cap_specifics == "absolute"
    assert c.cellpy_units["nominal_capacity"] == c.cellpy_units["charge"]


def test_pec_load_with_a_nominal_capacity_does_not_warn(pec_file, monkeypatch):
    monkeypatch.setattr(config.defaults, "profile", None)
    with warnings.catch_warnings():
        warnings.simplefilter("error", PlaceholderMetadataWarning)
        c = cellpy.get(pec_file, instrument="pec_csv", nominal_capacity="2.5 Ah")
    assert c.nom_cap_specifics == "absolute"


def test_material_profile_restores_the_old_defaults(pec_file, monkeypatch):
    monkeypatch.setattr(config.defaults, "profile", "material")
    with pytest.warns(PlaceholderMetadataWarning, match="mass"):
        c = cellpy.get(pec_file, instrument="pec_csv")
    assert c.cycle_mode == "anode"
    assert c.nom_cap_specifics == "gravimetric"


def test_keywords_win_over_the_profile(pec_file, monkeypatch):
    monkeypatch.setattr(config.defaults, "profile", None)
    c = cellpy.get(
        pec_file,
        instrument="pec_csv",
        cycle_mode="anode",
        nom_cap_specifics="gravimetric",
        mass=2.0,
        nominal_capacity=350.0,
    )
    assert c.cycle_mode == "anode"
    assert c.nom_cap_specifics == "gravimetric"


def test_cycle_mode_setter_stores_one_spelling(pec_file):
    c = cellpy.get(pec_file, instrument="pec_csv", nominal_capacity="2.5 Ah", cycle_mode="fullcell")
    assert c.cycle_mode == "full_cell"
