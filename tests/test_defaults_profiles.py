"""Defaults profiles: what cellpy assumes about a cell with no metadata (#1248)."""

import warnings

import pytest
from pint import DimensionalityError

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


@pytest.mark.parametrize(
    "nominal_capacity, basis",
    [
        ("350 mAh/g", "gravimetric"),
        ("0.35 Ah/g", "gravimetric"),
        ("2 mAh/cm**2", "areal"),
        ("2.5 Ah", "absolute"),
    ],
)
@pytest.mark.parametrize("profile", ["cell", "material", "electrode"])
def test_the_unit_of_nominal_capacity_sets_the_basis(pec_file, monkeypatch, profile, nominal_capacity, basis):
    """``"350 mAh/g"`` on a PEC file raised DimensionalityError in 2.4.0b2."""
    monkeypatch.setattr(config.defaults, "profile", profile)
    given = dict(instrument="pec_csv", mass=2.0, area=1.5, nominal_capacity=nominal_capacity)
    c = cellpy.get(pec_file, **given)
    explicit = cellpy.get(pec_file, nom_cap_specifics=basis, **given)
    assert c.nom_cap_specifics == basis
    assert c.data.summary["charge_c_rate"].tolist() == pytest.approx(
        explicit.data.summary["charge_c_rate"].tolist(), nan_ok=True
    )


def test_the_unit_sets_the_basis_in_a_chunked_read(pec_file, monkeypatch):
    monkeypatch.setattr(config.defaults, "profile", None)
    given = dict(instrument="pec_csv", mass=2.0, nominal_capacity="350 mAh/g")
    chunked = cellpy.get(pec_file, chunk_rows=5000, **given)
    whole = cellpy.get(pec_file, **given)
    assert chunked.nom_cap_specifics == "gravimetric"
    assert chunked.data.summary["charge_c_rate"].tolist() == pytest.approx(
        whole.data.summary["charge_c_rate"].tolist(), nan_ok=True
    )


def test_the_units_keyword_sets_the_basis_of_a_plain_number(pec_file, monkeypatch):
    monkeypatch.setattr(config.defaults, "profile", None)
    c = cellpy.get(
        pec_file, instrument="pec_csv", mass=2.0, nominal_capacity=350.0, units={"nominal_capacity": "mAh/g"}
    )
    assert c.nom_cap_specifics == "gravimetric"


def test_setting_nom_cap_with_a_unit_sets_the_basis(pec_file, monkeypatch):
    monkeypatch.setattr(config.defaults, "profile", None)
    c = cellpy.get(pec_file, instrument="pec_csv", mass=2.0, nominal_capacity="2.5 Ah")
    c.nom_cap = "350 mAh/g"
    assert c.nom_cap_specifics == "gravimetric"
    c.make_summary()
    c.nom_cap = 340.0  # a plain number keeps the basis
    assert c.nom_cap_specifics == "gravimetric"


def test_nom_cap_specifics_is_not_overridden_by_the_unit(pec_file, monkeypatch):
    """Two explicit arguments that disagree are an error, not a silent choice."""
    monkeypatch.setattr(config.defaults, "profile", None)
    with pytest.raises(DimensionalityError):
        cellpy.get(
            pec_file, instrument="pec_csv", mass=2.0, nominal_capacity="350 mAh/g", nom_cap_specifics="absolute"
        )
