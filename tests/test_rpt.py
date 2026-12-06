"""ReferencePerformanceTest document, catalog, and [rpt] config (#888).

Cycle resolution is a later slice. This file checks the frozen recipe,
its dict / JSON / TOML round trip, and the config catalog.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from cellpy.config.loader import LoadOptions, load_config, write_toml
from cellpy.config.models import CellpyConfig
from cellpy.utils.rpt import (
    BUILTIN_RPT_NAME,
    RPT_RATE_TOLERANCE,
    ReferencePerformanceTest,
    RptBand,
    RptRole,
    build_catalog,
    catalog,
    resolve_rpt,
)

BUILTIN_DOCUMENT = {
    "schema": 1,
    "name": "c20_25c",
    "version": 1,
    "rate_tolerance": 0.01,
    "temperature": 25.0,
    "temperature_delta": 1.0,
    "max_gap": 0,
    "isolate_cycles": False,
    "roles": [
        {
            "name": "capacity",
            "charge_rate": 0.05,
            "discharge_rate": 0.05,
            "curves": True,
            "required": True,
            "variables": [
                "discharge_capacity",
                "charge_capacity",
                "ir_discharge",
                "ir_charge",
            ],
        }
    ],
}

_LAB_TOML = """
[rpt]
default = "c20_25c"

[rpt.definitions.lab_45c]
schema = 1
version = 3
temperature = 45
temperature_delta = 1
roles = [
  { name = "capacity", charge_rate = "c20", discharge_rate = "c20", curves = true, variables = ["discharge_capacity"] },
]
"""

_REPLACE_TOML = """
[rpt.definitions.c20_25c]
schema = 1
temperature = 45.0
roles = [
  { name = "capacity", discharge_rate = 0.05 },
]
"""


def _load(path: Path, tmp_path: Path):
    return load_config(
        options=LoadOptions(
            user_config_file=path,
            cwd=tmp_path,
            env_file=tmp_path / "missing.env",
            skip_env=True,
        )
    )


def _capacity_role(**overrides) -> dict:
    role = {
        "name": "capacity",
        "charge_rate": 0.05,
        "discharge_rate": 0.05,
    }
    role.update(overrides)
    return role


def test_builtin_document_matches_schema_1():
    recipe = resolve_rpt("c20_25c", config=CellpyConfig())
    assert recipe.to_dict() == BUILTIN_DOCUMENT
    assert recipe == ReferencePerformanceTest.from_dict(BUILTIN_DOCUMENT)
    assert recipe == ReferencePerformanceTest.from_json(recipe.to_json())
    assert recipe == ReferencePerformanceTest.from_toml(recipe.to_toml())
    assert recipe.rate_tolerance == RPT_RATE_TOLERANCE
    assert RPT_RATE_TOLERANCE == 0.01


def test_round_trip_omits_null_role_fields_and_keeps_null_temperature():
    recipe = ReferencePerformanceTest(
        name="end_voltage",
        temperature=None,
        roles=(
            RptRole(
                name="end",
                bands=(RptBand("end_voltage_charge", 4.2, 0.0),),
            ),
        ),
    )
    role = recipe.to_dict()["roles"][0]
    assert "charge_rate" not in role
    assert "discharge_rate" not in role
    assert "rate_tolerance" not in role
    assert "bands" in role
    assert recipe.to_dict()["temperature"] is None
    assert recipe == ReferencePerformanceTest.from_dict(recipe.to_dict())
    assert recipe == ReferencePerformanceTest.from_json(recipe.to_json())
    with pytest.raises(ValueError, match="temperature null"):
        recipe.to_toml()


def test_rate_token_round_trips_as_a_string():
    recipe = ReferencePerformanceTest.matching(
        "ad-hoc",
        charge_rate="c20",
        discharge_rate="c20",
        temperature=25,
    )
    role = recipe.roles[0]
    assert role.name == "capacity"
    assert role.curves is True
    assert role.required is True
    assert role.charge_rate == "c20"
    assert role.variables == (
        "discharge_capacity",
        "charge_capacity",
        "ir_discharge",
        "ir_charge",
    )
    assert recipe.rate_tolerance == 0.01
    assert recipe.version == 1
    assert recipe.schema == 1
    again = ReferencePerformanceTest.from_dict(recipe.to_dict())
    assert again == recipe
    assert again.to_dict()["roles"][0]["charge_rate"] == "c20"


def test_integer_rate_is_stored_as_float():
    recipe = ReferencePerformanceTest.matching("one_c", charge_rate=1, discharge_rate=1)
    assert recipe.roles[0].charge_rate == 1.0
    assert recipe == ReferencePerformanceTest.from_dict(recipe.to_dict())


@pytest.mark.parametrize(
    ("document", "match"),
    [
        ({"name": "x", "schema": 2, "roles": [_capacity_role()]}, "schema 2"),
        ({"name": "x", "roles": [_capacity_role()], "query": "nope"}, "query"),
        ({"name": "x", "roles": []}, "no roles"),
        ({"name": "", "roles": [_capacity_role()]}, "empty"),
        (
            {
                "name": "x",
                "roles": [_capacity_role(name="same"), _capacity_role(name="same")],
            },
            "Duplicate RPT role",
        ),
        (
            {
                "name": "x",
                "roles": [{"name": "warm", "temperature": 25}],
            },
            "needs a charge rate",
        ),
        (
            {"name": "x", "roles": [_capacity_role(charge_rate=-0.05)]},
            "> 0",
        ),
        ({"name": "x", "roles": [_capacity_role(charge_rate=0)]}, "> 0"),
        ({"name": "x", "roles": [_capacity_role(charge_rate=True)]}, "got True"),
        (
            {"name": "x", "roles": [_capacity_role(charge_rate="C20")]},
            "rate token",
        ),
        ({"name": "x", "roles": [_capacity_role()], "rate_tolerance": -0.1}, ">= 0"),
        ({"name": "x", "roles": [_capacity_role()], "max_gap": -1}, "max_gap"),
        (
            {
                "name": "x",
                "isolate_cycles": True,
                "roles": [
                    _capacity_role(name="capacity"),
                    _capacity_role(name="pulse", charge_rate=1, discharge_rate=1),
                ],
            },
            "isolate_cycles",
        ),
        (
            {
                "name": "x",
                "roles": [
                    {
                        "name": "end",
                        "bands": [{"column": "end_voltage_charge", "value": 4.2, "delta": -1}],
                    }
                ],
            },
            "band delta",
        ),
    ],
)
def test_invalid_document_raises(document, match):
    with pytest.raises(ValueError, match=match):
        ReferencePerformanceTest.from_dict(document)


def test_isolate_cycles_is_valid_for_one_role():
    recipe = ReferencePerformanceTest.from_dict({"name": "x", "isolate_cycles": True, "roles": [_capacity_role()]})
    assert recipe.isolate_cycles is True


def test_duplicate_catalog_name_raises():
    role = RptRole(name="capacity", charge_rate=0.05, discharge_rate=0.05)
    one = ReferencePerformanceTest(name="c20_25c", roles=(role,))
    two = ReferencePerformanceTest(name="c20_25c", roles=(role,), version=2)
    with pytest.raises(ValueError, match="Duplicate RPT name 'c20_25c'"):
        build_catalog([one, two])


def test_default_catalog_is_the_builtin():
    config = CellpyConfig()
    assert config.rpt.default == "c20_25c"
    assert config.rpt.default == BUILTIN_RPT_NAME
    assert config.rpt.definitions == {}
    recipes = catalog(config)
    assert list(recipes) == ["c20_25c"]
    assert resolve_rpt("default", config=config) == recipes["c20_25c"]
    assert resolve_rpt(recipes["c20_25c"], config=config) is recipes["c20_25c"]


def test_unknown_recipe_names_the_catalog():
    with pytest.raises(KeyError, match="Known recipes: c20_25c"):
        resolve_rpt("nope", config=CellpyConfig())


def test_config_adds_a_named_recipe(tmp_path):
    path = tmp_path / "cellpy.toml"
    path.write_text(_LAB_TOML, encoding="utf-8")
    config = _load(path, tmp_path).config
    recipes = catalog(config)
    assert set(recipes) == {"c20_25c", "lab_45c"}
    lab = recipes["lab_45c"]
    assert lab.version == 3
    assert lab.temperature == 45.0
    assert lab.roles[0].charge_rate == "c20"
    assert lab.rate_tolerance == 0.01
    builtin = recipes["c20_25c"]
    assert builtin.temperature == 25.0
    assert builtin.roles[0].charge_rate == 0.05


def test_config_replaces_builtin_wholesale(tmp_path):
    path = tmp_path / "cellpy.toml"
    path.write_text(_REPLACE_TOML, encoding="utf-8")
    recipe = resolve_rpt("c20_25c", config=_load(path, tmp_path).config)
    assert recipe.temperature == 45.0
    assert recipe.version == 1
    role = recipe.roles[0]
    assert role.discharge_rate == 0.05
    assert role.charge_rate is None
    assert role.curves is False


def test_definition_name_must_match_the_catalog_key():
    with pytest.raises(ValidationError, match="does not match"):
        CellpyConfig(
            rpt={
                "definitions": {
                    "lab": {
                        "name": "other",
                        "roles": [_capacity_role()],
                    }
                }
            }
        )


def test_unknown_config_key_is_rejected():
    with pytest.raises(ValidationError, match="step_types"):
        CellpyConfig(
            rpt={
                "definitions": {
                    "lab": {
                        "roles": [_capacity_role(step_types=["rest"])],
                    }
                }
            }
        )


def test_negative_rate_in_config_fails_at_load():
    with pytest.raises(ValidationError, match="> 0"):
        CellpyConfig(
            rpt={
                "definitions": {
                    "lab": {"roles": [_capacity_role(discharge_rate=-0.05)]},
                }
            }
        )


def test_env_renames_the_default(tmp_path, monkeypatch):
    monkeypatch.setenv("CELLPY_RPT__DEFAULT", "lab_45c")
    path = tmp_path / "cellpy.toml"
    path.write_text(_LAB_TOML, encoding="utf-8")
    result = load_config(
        options=LoadOptions(
            user_config_file=path,
            cwd=tmp_path,
            env_file=tmp_path / "missing.env",
            skip_env=False,
        )
    )
    assert result.config.rpt.default == "lab_45c"
    assert resolve_rpt("default", config=result.config).name == "lab_45c"


def test_env_cannot_carry_a_recipe_body(tmp_path, monkeypatch):
    monkeypatch.setenv("CELLPY_RPT__DEFINITIONS__LAB", "c20")
    with pytest.raises(ValidationError, match="definitions__lab"):
        load_config(
            options=LoadOptions(
                skip_files=True,
                cwd=tmp_path,
                env_file=tmp_path / "missing.env",
                skip_env=False,
            )
        )


def test_file_dump_round_trips_the_rpt_section(tmp_path):
    config = CellpyConfig(
        rpt={
            "definitions": {
                "lab_45c": {
                    "version": 3,
                    "temperature": 45,
                    "roles": [
                        {
                            "name": "capacity",
                            "charge_rate": "c20",
                            "discharge_rate": "c20",
                        }
                    ],
                }
            }
        }
    )
    path = tmp_path / "cellpy.toml"
    write_toml(path, config.model_dump_for_file())
    text = path.read_text(encoding="utf-8")
    assert "schema_version" not in text
    assert '[rpt]\ndefault = "c20_25c"' in text or 'default = "c20_25c"' in text
    loaded = _load(path, tmp_path).config
    assert loaded.rpt.default == "c20_25c"
    lab = catalog(loaded)["lab_45c"]
    assert lab.version == 3
    assert lab.temperature == 45.0
    assert lab.roles[0].charge_rate == "c20"
    assert catalog(loaded)["c20_25c"].to_dict() == BUILTIN_DOCUMENT


def test_empty_definitions_dump_reloads(tmp_path):
    path = tmp_path / "cellpy.toml"
    write_toml(path, CellpyConfig().model_dump_for_file())
    loaded = _load(path, tmp_path).config
    assert loaded.rpt.definitions == {}
    assert resolve_rpt("default", config=loaded).to_dict() == BUILTIN_DOCUMENT


def test_null_recipe_temperature_is_not_saved_as_25c(tmp_path):
    config = CellpyConfig(
        rpt={
            "definitions": {
                "open_temp": {
                    "temperature": None,
                    "roles": [_capacity_role()],
                }
            }
        }
    )
    assert catalog(config)["open_temp"].temperature is None
    with pytest.raises(ValueError, match="temperature null"):
        write_toml(tmp_path / "cellpy.toml", config.model_dump_for_file())
    with pytest.raises(ValueError, match="temperature null"):
        load_config(
            {"rpt": {"definitions": {"open_temp": {"temperature": None, "roles": [_capacity_role()]}}}},
            options=LoadOptions(
                skip_files=True,
                cwd=tmp_path,
                env_file=tmp_path / "missing.env",
                skip_env=True,
            ),
        )


def test_definition_names_that_are_not_bare_toml_keys_round_trip(tmp_path):
    config = CellpyConfig(
        rpt={
            "definitions": {
                "lab.45": {"temperature": 45, "roles": [_capacity_role()]},
                "lab 45": {"temperature": 45, "roles": [_capacity_role(discharge_rate=0.1)]},
            }
        }
    )
    path = tmp_path / "cellpy.toml"
    write_toml(path, config.model_dump_for_file())
    text = path.read_text(encoding="utf-8")
    assert '[rpt.definitions."lab.45"]' in text
    assert '[rpt.definitions."lab 45"]' in text
    loaded = catalog(_load(path, tmp_path).config)
    assert loaded["lab.45"].temperature == 45.0
    assert loaded["lab 45"].roles[0].discharge_rate == 0.1
    assert "lab" not in loaded


def test_missing_configured_default_names_the_catalog():
    config = CellpyConfig(rpt={"default": "missing"})
    with pytest.raises(KeyError, match="missing"):
        resolve_rpt("default", config=config)
