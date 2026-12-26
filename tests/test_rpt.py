"""ReferencePerformanceTest document, catalog, and cycle resolution (#888).

This file checks the frozen recipe, its dict / JSON / TOML round trip,
the config catalog, and resolving a recipe to cycles and blocks.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from cellpy.config.loader import LoadOptions, load_config, write_toml
from cellpy.config.models import CellpyConfig
from cellpy.readers.cellreader import CellpyCell
from cellpy.utils import rpt as rpt_module
from cellpy.utils.rpt import (
    BUILTIN_RPT_NAME,
    RPT_RATE_TOLERANCE,
    ReferencePerformanceTest,
    RptBand,
    RptRole,
    find_rpt_blocks,
    find_slow_cycles,
    plot_rpt,
    build_catalog,
    catalog,
    resolve_rpt,
    rpt_values,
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


def _steps(rows) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=["cycle_num", "step_type", "c_rate"])


def _protocol(cycles, test_ids=None, name="synthetic"):
    """``cycles`` is ``(cycle, discharge, charge, temperature)``.

    ``discharge`` may be one rate or a tuple of step rates (an HPPC peak).
    """

    step_rows = []
    summary_rows = []
    for cycle, discharge, charge, temperature in cycles:
        rates = discharge if isinstance(discharge, tuple) else (discharge,)
        for rate in rates:
            step_rows.append((cycle, "discharge", rate))
        step_rows.append((cycle, "charge", charge))
        summary_rows.append((cycle, temperature))
    summary = pd.DataFrame(summary_rows, columns=["cycle_index", "temperature_mean"])
    if test_ids is not None:
        summary["test_id"] = [test_ids[cycle] for cycle, _temp in summary_rows]
    cell = SimpleNamespace(
        cell_name=name,
        data=SimpleNamespace(steps=_steps(step_rows), summary=summary),
    )
    return cell


def _builtin():
    return resolve_rpt("c20_25c", config=CellpyConfig())


@pytest.mark.essential
def test_hppc_peak_does_not_match_c20():
    cell = _protocol(
        [
            (1, 0.33, 0.33, 25.0),
            (5, 0.05, 0.05, 25.0),
            (10, (0.05, 0.75), 0.05, 25.0),
            (15, 0.05, 0.05, 25.0),
        ]
    )
    assert find_slow_cycles(
        cell,
        charge_rate="c20",
        discharge_rate="c20",
        temperature=25,
    ) == [5, 15]
    blocks = find_rpt_blocks(cell, _builtin())
    assert [(block.block_id, block.cycles, block.roles["capacity"]) for block in blocks] == [
        (1, (5,), 5),
        (2, (15,), 15),
    ]
    assert 10 not in {cycle for block in blocks for cycle in block.cycles}


def test_temperature_window_drops_the_hot_checkup():
    cell = _protocol(
        [
            (1, 0.33, 0.33, 25.0),
            (5, 0.05, 0.05, 25.0),
            (15, 0.05, 0.05, 45.0),
        ]
    )
    blocks = find_rpt_blocks(cell, _builtin())
    assert [block.cycles for block in blocks] == [(5,)]


def test_temperature_setpoint_includes_both_endpoints():
    cell = _protocol(
        [
            (1, 0.05, 0.05, 24.0),
            (2, 0.05, 0.05, 26.0),
            (3, 0.05, 0.05, 23.9),
            (4, 0.05, 0.05, 26.1),
        ]
    )
    assert find_slow_cycles(cell, discharge_rate=0.05, temperature=25, temperature_delta=1) == [1, 2]


def test_zero_temperature_delta_means_equality():
    cell = _protocol(
        [
            (1, 0.05, 0.05, 25.0),
            (2, 0.05, 0.05, 25.1),
        ]
    )
    assert find_slow_cycles(cell, discharge_rate=0.05, temperature=25, temperature_delta=0) == [1]


def test_back_to_back_checkups_merge_and_the_last_cycle_wins():
    cell = _protocol(
        [
            (5, 0.05, 0.05, 25.0),
            (6, 0.05, 0.05, 25.0),
        ]
    )
    blocks = find_rpt_blocks(cell, _builtin())
    assert len(blocks) == 1
    assert blocks[0].cycles == (5, 6)
    assert blocks[0].roles["capacity"] == 6


def test_isolate_cycles_splits_a_one_role_recipe():
    recipe = ReferencePerformanceTest(
        name="split",
        temperature=None,
        isolate_cycles=True,
        roles=(RptRole(name="capacity", discharge_rate=0.05),),
    )
    cell = _protocol([(5, 0.05, 0.05, 25.0), (6, 0.05, 0.05, 25.0)])
    blocks = find_rpt_blocks(cell, recipe)
    assert [(block.block_id, block.cycles) for block in blocks] == [(1, (5,)), (2, (6,))]


def test_neighbouring_roles_are_one_block():
    recipe = ReferencePerformanceTest(
        name="block",
        temperature=None,
        roles=(
            RptRole(name="capacity", charge_rate=0.05, discharge_rate=0.05),
            RptRole(name="pulse", charge_rate=1.0, discharge_rate=1.0, curves=False),
        ),
    )
    cell = _protocol(
        [
            (10, 0.33, 0.33, 25.0),
            (20, 0.05, 0.05, 25.0),
            (21, 1.0, 1.0, 25.0),
            (30, 0.33, 0.33, 25.0),
        ]
    )
    blocks = find_rpt_blocks(cell, recipe)
    assert len(blocks) == 1
    assert blocks[0].cycles == (20, 21)
    assert blocks[0].roles == {"capacity": 20, "pulse": 21}
    assert blocks[0].rpt_name == "block"


def test_a_hole_between_required_roles_drops_the_block():
    recipe = ReferencePerformanceTest(
        name="gapped",
        temperature=None,
        roles=(
            RptRole(name="capacity", discharge_rate=0.05),
            RptRole(name="pulse", discharge_rate=1.0),
        ),
    )
    cell = _protocol(
        [
            (20, 0.05, 0.05, 25.0),
            (21, 0.33, 0.33, 25.0),
            (22, 1.0, 1.0, 25.0),
        ]
    )
    with pytest.warns(UserWarning, match="gapped"):
        assert find_rpt_blocks(cell, recipe) == []


def test_max_gap_one_keeps_the_block_and_not_the_hole():
    recipe = ReferencePerformanceTest(
        name="gapped",
        temperature=None,
        max_gap=1,
        roles=(
            RptRole(name="capacity", discharge_rate=0.05),
            RptRole(name="pulse", discharge_rate=1.0),
        ),
    )
    cell = _protocol(
        [
            (20, 0.05, 0.05, 25.0),
            (21, 0.33, 0.33, 25.0),
            (22, 1.0, 1.0, 25.0),
        ]
    )
    blocks = find_rpt_blocks(cell, recipe)
    assert len(blocks) == 1
    assert blocks[0].cycles == (20, 22)
    assert 21 not in blocks[0].cycles
    assert blocks[0].roles == {"capacity": 20, "pulse": 22}


def test_blocks_do_not_cross_test_id_and_ids_restart():
    cell = _protocol(
        [
            (5, 0.05, 0.05, 25.0),
            (15, 0.05, 0.05, 25.0),
            (20, 0.05, 0.05, 25.0),
            (30, 0.05, 0.05, 25.0),
        ],
        test_ids={5: 1, 15: 1, 20: 2, 30: 2},
    )
    blocks = find_rpt_blocks(cell, _builtin())
    assert [(block.test_id, block.block_id, block.cycles) for block in blocks] == [
        (1, 1, (5,)),
        (1, 2, (15,)),
        (2, 1, (20,)),
        (2, 2, (30,)),
    ]


def test_optional_role_can_miss():
    recipe = ReferencePerformanceTest(
        name="optional",
        temperature=None,
        roles=(
            RptRole(name="capacity", discharge_rate=0.05),
            RptRole(name="pulse", discharge_rate=1.0, required=False),
        ),
    )
    cell = _protocol([(4, 0.05, 0.05, 25.0)])
    blocks = find_rpt_blocks(cell, recipe)
    assert len(blocks) == 1
    assert blocks[0].roles == {"capacity": 4}


def test_a_cycle_can_be_the_chosen_cycle_for_two_roles():
    recipe = ReferencePerformanceTest(
        name="shared",
        temperature=None,
        roles=(
            RptRole(name="capacity", discharge_rate=0.05),
            RptRole(name="same", discharge_rate=0.05),
        ),
    )
    cell = _protocol([(4, 0.05, 0.05, 25.0), (5, 0.05, 0.05, 25.0)])
    blocks = find_rpt_blocks(cell, recipe)
    assert blocks[0].roles == {"capacity": 5, "same": 5}


def test_two_recipes_are_or():
    slow = ReferencePerformanceTest(
        name="slow",
        version=2,
        temperature=None,
        roles=(RptRole(name="capacity", discharge_rate=0.05),),
    )
    pulse = ReferencePerformanceTest(
        name="pulse",
        version=4,
        temperature=None,
        roles=(RptRole(name="pulse", discharge_rate=1.0),),
    )
    cell = _protocol([(4, 0.05, 0.05, 25.0), (9, 1.0, 1.0, 25.0)])
    blocks = find_rpt_blocks(cell, [slow, pulse])
    assert [(block.rpt_name, block.rpt_version, block.cycles) for block in blocks] == [
        ("slow", 2, (4,)),
        ("pulse", 4, (9,)),
    ]


def test_missing_temperature_column_raises():
    summary = pd.DataFrame({"cycle_index": [1], "discharge_capacity": [1.0]})
    steps = _steps([(1, "discharge", 0.05)])
    cell = SimpleNamespace(cell_name="bare", data=SimpleNamespace(steps=steps, summary=summary))
    with pytest.raises(KeyError, match="temperature_mean"):
        find_slow_cycles(cell, discharge_rate=0.05, temperature=25)


def test_all_nan_temperature_matches_nothing():
    cell = _protocol([(1, 0.05, 0.05, 25.0)])
    cell.data.summary["temperature_mean"] = float("nan")
    with pytest.warns(UserWarning, match="empty"):
        assert find_slow_cycles(cell, discharge_rate=0.05, temperature=25) == []


def test_missing_step_c_rate_matches_nothing():
    summary = pd.DataFrame({"cycle_index": [1], "temperature_mean": [25.0]})
    cell = SimpleNamespace(
        cell_name="",
        file_names=["/data/SAL_010.res"],
        data=SimpleNamespace(steps=None, summary=summary),
    )
    with pytest.warns(UserWarning, match="SAL_010.res"):
        assert find_slow_cycles(cell, discharge_rate="c20") == []


def test_same_cycle_number_in_two_tests_is_not_one_peak():
    summary = pd.DataFrame(
        {
            "cycle_index": [5, 5],
            "test_id": [1, 2],
            "temperature_mean": [25.0, 25.0],
        }
    )
    steps = pd.DataFrame(
        [
            (5, "discharge", 0.05, 1),
            (5, "charge", 0.05, 1),
            (5, "discharge", 0.05, 2),
            (5, "discharge", 0.75, 2),
            (5, "charge", 0.05, 2),
        ],
        columns=["cycle_num", "step_type", "c_rate", "test_id"],
    )
    cell = SimpleNamespace(cell_name="two-tests", data=SimpleNamespace(steps=steps, summary=summary))
    assert find_slow_cycles(cell, charge_rate="c20", discharge_rate="c20", temperature=25) == [5]
    blocks = find_rpt_blocks(cell, _builtin())
    assert [(block.test_id, block.cycles) for block in blocks] == [(1, (5,))]


def test_repeated_cycle_numbers_stay_in_their_own_tests():
    summary = pd.DataFrame(
        {
            "cycle_index": [5, 5],
            "test_id": [1, 2],
            "temperature_mean": [25.0, 25.0],
        }
    )
    steps = pd.DataFrame(
        [
            (5, "discharge", 0.05, 1),
            (5, "charge", 0.05, 1),
            (5, "discharge", 0.05, 2),
            (5, "charge", 0.05, 2),
        ],
        columns=["cycle_num", "step_type", "c_rate", "test_id"],
    )
    cell = SimpleNamespace(cell_name="twins", data=SimpleNamespace(steps=steps, summary=summary))
    blocks = find_rpt_blocks(cell, _builtin())
    assert [(block.test_id, block.block_id, block.cycles) for block in blocks] == [
        (1, 1, (5,)),
        (2, 1, (5,)),
    ]


def test_different_test_ids_on_steps_and_summary_still_match():
    summary = pd.DataFrame({"cycle_index": [5], "test_id": [1], "temperature_mean": [25.0]})
    steps = pd.DataFrame(
        [(5, "discharge", 0.05, 7), (5, "charge", 0.05, 7)],
        columns=["cycle_num", "step_type", "c_rate", "test_id"],
    )
    cell = SimpleNamespace(cell_name="renamed", data=SimpleNamespace(steps=steps, summary=summary))
    assert find_slow_cycles(cell, charge_rate="c20", discharge_rate="c20", temperature=25) == [5]
    blocks = find_rpt_blocks(cell, _builtin())
    assert [(block.test_id, block.cycles) for block in blocks] == [(1, (5,))]


def test_one_step_test_id_follows_each_summary_test():
    summary = pd.DataFrame(
        {
            "cycle_index": [5, 10],
            "test_id": [1, 2],
            "temperature_mean": [25.0, 25.0],
        }
    )
    steps = pd.DataFrame(
        [
            (5, "discharge", 0.05, 0),
            (5, "charge", 0.05, 0),
            (10, "discharge", 0.05, 0),
            (10, "discharge", 0.75, 0),
            (10, "charge", 0.05, 0),
        ],
        columns=["cycle_num", "step_type", "c_rate", "test_id"],
    )
    cell = SimpleNamespace(cell_name="split-ids", data=SimpleNamespace(steps=steps, summary=summary))
    assert find_slow_cycles(cell, charge_rate="c20", discharge_rate="c20", temperature=25) == [5]
    blocks = find_rpt_blocks(cell, _builtin())
    assert [(block.test_id, block.cycles) for block in blocks] == [(1, (5,))]


def test_repeated_cycle_without_summary_test_id_does_not_share_temperature():
    summary = pd.DataFrame({"cycle_index": [5, 5], "temperature_mean": [25.0, 45.0]})
    steps = pd.DataFrame(
        [
            (5, "discharge", 0.05, 1),
            (5, "charge", 0.05, 1),
            (5, "discharge", 0.05, 2),
            (5, "charge", 0.05, 2),
        ],
        columns=["cycle_num", "step_type", "c_rate", "test_id"],
    )
    cell = SimpleNamespace(cell_name="ambiguous", data=SimpleNamespace(steps=steps, summary=summary))
    assert find_slow_cycles(cell, charge_rate="c20", discharge_rate="c20", temperature=25) == []
    with pytest.warns(UserWarning, match="ambiguous"):
        assert find_rpt_blocks(cell, _builtin()) == []


def test_repeated_cycle_without_step_test_id_does_not_mix_peaks():
    summary = pd.DataFrame(
        {
            "cycle_index": [5, 5],
            "test_id": [1, 2],
            "temperature_mean": [25.0, 25.0],
        }
    )
    steps = pd.DataFrame(
        [
            (5, "discharge", 0.05),
            (5, "charge", 0.05),
            (5, "discharge", 0.75),
            (5, "charge", 0.05),
        ],
        columns=["cycle_num", "step_type", "c_rate"],
    )
    cell = SimpleNamespace(cell_name="mixed-steps", data=SimpleNamespace(steps=steps, summary=summary))
    assert find_slow_cycles(cell, charge_rate="c20", discharge_rate="c20", temperature=25) == []
    with pytest.warns(UserWarning, match="mixed-steps"):
        assert find_rpt_blocks(cell, _builtin()) == []


def test_unique_cycles_match_when_only_the_steps_name_the_test():
    summary = pd.DataFrame({"cycle_index": [5, 10], "temperature_mean": [25.0, 25.0]})
    steps = pd.DataFrame(
        [
            (5, "discharge", 0.05, 1),
            (5, "charge", 0.05, 1),
            (10, "discharge", 0.05, 2),
            (10, "discharge", 0.75, 2),
            (10, "charge", 0.05, 2),
        ],
        columns=["cycle_num", "step_type", "c_rate", "test_id"],
    )
    cell = SimpleNamespace(cell_name="steps-only", data=SimpleNamespace(steps=steps, summary=summary))
    assert find_slow_cycles(cell, charge_rate="c20", discharge_rate="c20", temperature=25) == [5]
    blocks = find_rpt_blocks(cell, _builtin())
    assert [(block.test_id, block.cycles) for block in blocks] == [(1, (5,))]


def test_a_later_role_warns_when_its_direction_has_no_rate():
    steps = pd.DataFrame(
        [(1, "charge", 0.05), (1, "discharge", float("nan"))],
        columns=["cycle_num", "step_type", "c_rate"],
    )
    summary = pd.DataFrame({"cycle_index": [1], "temperature_mean": [25.0]})
    cell = SimpleNamespace(cell_name="half", data=SimpleNamespace(steps=steps, summary=summary))
    recipe = ReferencePerformanceTest(
        name="split",
        temperature=None,
        roles=(
            RptRole(name="charge", charge_rate=0.05),
            RptRole(name="discharge", discharge_rate=0.05, required=False),
        ),
    )
    with pytest.warns(UserWarning, match="role 'discharge'") as caught:
        blocks = find_rpt_blocks(cell, recipe)
    assert [block.roles for block in blocks] == [{"charge": 1}]
    assert not any("role 'charge'" in str(item.message) for item in caught)


def test_one_summary_id_does_not_merge_distinct_step_tests():
    summary = pd.DataFrame(
        {
            "cycle_index": [5, 6],
            "test_id": [9, 9],
            "temperature_mean": [25.0, 25.0],
        }
    )
    steps = pd.DataFrame(
        [
            (5, "discharge", 0.05, 1),
            (5, "charge", 0.05, 1),
            (6, "discharge", 0.05, 2),
            (6, "charge", 0.05, 2),
        ],
        columns=["cycle_num", "step_type", "c_rate", "test_id"],
    )
    cell = SimpleNamespace(cell_name="two-steps", data=SimpleNamespace(steps=steps, summary=summary))
    blocks = find_rpt_blocks(cell, _builtin())
    assert [(block.test_id, block.cycles) for block in blocks] == [
        (1, (5,)),
        (2, (6,)),
    ]


def test_all_missing_test_ids_are_one_test():
    summary = pd.DataFrame(
        {
            "cycle_index": [5, 10],
            "test_id": [float("nan"), float("nan")],
            "temperature_mean": [25.0, 25.0],
        }
    )
    steps = pd.DataFrame(
        [
            (5, "discharge", 0.05, float("nan")),
            (5, "charge", 0.05, float("nan")),
            (10, "discharge", 0.33, float("nan")),
            (10, "charge", 0.33, float("nan")),
        ],
        columns=["cycle_num", "step_type", "c_rate", "test_id"],
    )
    cell = SimpleNamespace(cell_name="blank-ids", data=SimpleNamespace(steps=steps, summary=summary))
    assert find_slow_cycles(cell, charge_rate="c20", discharge_rate="c20", temperature=25) == [5]
    blocks = find_rpt_blocks(cell, _builtin())
    assert [(block.test_id, block.cycles) for block in blocks] == [(None, (5,))]


def test_a_missing_test_id_beside_a_real_one_stays_its_own_test():
    summary = pd.DataFrame({"cycle_index": [5, 10], "temperature_mean": [25.0, 25.0]})
    steps = pd.DataFrame(
        [
            (5, "discharge", 0.05, float("nan")),
            (5, "charge", 0.05, float("nan")),
            (10, "discharge", 0.33, 1),
            (10, "charge", 0.33, 1),
        ],
        columns=["cycle_num", "step_type", "c_rate", "test_id"],
    )
    cell = SimpleNamespace(cell_name="partial", data=SimpleNamespace(steps=steps, summary=summary))
    assert find_slow_cycles(cell, charge_rate="c20", discharge_rate="c20", temperature=25) == [5]
    blocks = find_rpt_blocks(cell, _builtin())
    assert [(block.test_id, block.cycles) for block in blocks] == [(None, (5,))]


def test_summary_rows_are_not_reported_twice():
    recipe = ReferencePerformanceTest(
        name="band",
        temperature=None,
        roles=(RptRole(name="end", bands=(RptBand("end_voltage_discharge", 3.0, 0.0),)),),
    )
    summary = pd.DataFrame(
        {
            "cycle_index": [5, 10],
            "test_id": [1, 2],
            "temperature_mean": [25.0, 25.0],
            "end_voltage_discharge": [3.0, 3.0],
        }
    )
    steps = pd.DataFrame(
        [
            (5, "discharge", 0.05, 0),
            (10, "discharge", 0.05, 0),
        ],
        columns=["cycle_num", "step_type", "c_rate", "test_id"],
    )
    cell = SimpleNamespace(cell_name="once", data=SimpleNamespace(steps=steps, summary=summary))
    blocks = find_rpt_blocks(cell, recipe)
    assert [(block.test_id, block.cycles) for block in blocks] == [
        (1, (5,)),
        (2, (10,)),
    ]


def test_a_summary_cycle_without_a_step_test_is_kept():
    recipe = ReferencePerformanceTest(
        name="band",
        temperature=None,
        roles=(RptRole(name="end", bands=(RptBand("end_voltage_discharge", 3.0, 0.0),)),),
    )
    summary = pd.DataFrame(
        {
            "cycle_index": [5, 6, 8],
            "test_id": [9, 9, 9],
            "end_voltage_discharge": [3.0, 3.0, 3.0],
        }
    )
    steps = pd.DataFrame(
        [
            (5, "discharge", 0.05, 1),
            (6, "discharge", 0.05, 2),
            (8, "discharge", 0.05, float("nan")),
        ],
        columns=["cycle_num", "step_type", "c_rate", "test_id"],
    )
    cell = SimpleNamespace(cell_name="kept", data=SimpleNamespace(steps=steps, summary=summary))
    blocks = find_rpt_blocks(cell, recipe)
    assert [(block.test_id, block.cycles) for block in blocks] == [
        (1, (5,)),
        (2, (6,)),
        (9, (8,)),
    ]


def test_a_step_only_cycle_keeps_its_test_id():
    recipe = ReferencePerformanceTest(
        name="steps",
        temperature=None,
        roles=(RptRole(name="capacity", discharge_rate=0.05),),
    )
    summary = pd.DataFrame({"cycle_index": [5], "test_id": [1], "temperature_mean": [25.0]})
    steps = _steps([(5, "discharge", 0.05), (15, "discharge", 0.05)])
    steps["test_id"] = [1, 2]
    cell = SimpleNamespace(cell_name="split", data=SimpleNamespace(steps=steps, summary=summary))
    blocks = find_rpt_blocks(cell, recipe)
    assert [(block.test_id, block.block_id, block.cycles) for block in blocks] == [
        (1, 1, (5,)),
        (2, 1, (15,)),
    ]


def test_role_temperature_replaces_the_recipe():
    recipe = ReferencePerformanceTest(
        name="hot",
        temperature=25,
        roles=(RptRole(name="capacity", discharge_rate=0.05, temperature=45),),
    )
    cell = _protocol([(1, 0.05, 0.05, 25.0), (2, 0.05, 0.05, 45.0)])
    blocks = find_rpt_blocks(cell, recipe)
    assert [block.cycles for block in blocks] == [(2,)]


def test_a_band_filters_on_its_column():
    cell = _protocol([(1, 0.05, 0.05, 25.0), (2, 0.05, 0.05, 25.0)])
    cell.data.summary["end_voltage_discharge"] = [3.0, 2.5]
    assert find_slow_cycles(
        cell,
        bands=(RptBand("end_voltage_discharge", 3.0, 0.0),),
    ) == [1]


def test_missing_configured_default_names_the_catalog():
    config = CellpyConfig(rpt={"default": "missing"})
    with pytest.raises(KeyError, match="missing"):
        resolve_rpt("default", config=config)


def _with_capacity(cell, values):
    cell.data.summary["discharge_capacity"] = values
    return cell


def test_get_cap_rejects_a_cycle_list_together_with_rpt():
    cell = _protocol([(1, 0.05, 0.05, 25.0)])
    with pytest.raises(ValueError, match="rpt"):
        CellpyCell.get_cap(cell, cycles=[1], rpt=_builtin())
    with pytest.raises(ValueError, match="rpt"):
        CellpyCell.get_cap(cell, cycle=1, rpt=_builtin())
    with pytest.raises(ValueError, match="rpt"):
        CellpyCell.get_cycle_summary(cell, cycles=[1], rpt=_builtin())


def test_get_cap_rejects_a_recipe_with_no_curves():
    recipe = ReferencePerformanceTest(
        name="quiet",
        temperature=None,
        roles=(RptRole(name="capacity", discharge_rate=0.05, curves=False),),
    )
    cell = _protocol([(1, 0.05, 0.05, 25.0)])
    with pytest.raises(ValueError, match="curves"):
        CellpyCell.get_cap(cell, rpt=recipe)


def test_empty_rpt_returns_an_empty_frame():
    cell = _protocol([(1, 0.33, 0.33, 25.0)])
    with pytest.warns(UserWarning, match="matched no blocks"):
        curves = CellpyCell.get_cap(cell, rpt=_builtin())
    assert curves.empty
    with pytest.warns(UserWarning, match="matched no blocks"):
        capacity, voltage = CellpyCell.get_cap(cell, rpt=_builtin(), split=True)
    assert capacity is None and voltage is None
    with pytest.warns(UserWarning, match="matched no blocks"):
        labelled_cycles = CellpyCell.get_cap(cell, rpt=_builtin(), split=True, label_cycle_number=True)
    assert labelled_cycles.empty
    with pytest.warns(UserWarning, match="matched no blocks"):
        wide = rpt_values(cell, _builtin())
    assert wide.empty
    assert "cycle_capacity" in wide.columns
    with pytest.warns(UserWarning, match="matched no blocks"):
        labelled = CellpyCell.get_cycle_summary(cell, rpt=_builtin())
    assert labelled.empty
    assert "rpt_role" in labelled.columns


def test_get_cap_passes_each_shared_cycle_once(monkeypatch):
    captured = {}

    def fake(cell, cycle=None, cycles=None, **kwargs):
        captured["cycle"] = cycle
        captured["cycles"] = list(cycles)
        captured["kwargs"] = kwargs
        return pd.DataFrame({"asked": [list(cycles)]})

    monkeypatch.setattr("cellpy.readers.capacity_curves.get_cap", fake)
    cell = _protocol([(1, 0.33, 0.33, 25.0), (5, 0.05, 0.05, 25.0), (15, 0.05, 0.05, 25.0)])
    also = ReferencePerformanceTest.matching(
        "also",
        discharge_rate="c20",
        temperature=25,
        variables=("discharge_capacity",),
    )
    result = CellpyCell.get_cap(cell, rpt=[_builtin(), also], method="forth")
    assert captured["cycles"] == [5, 15]
    assert captured["cycle"] is None
    assert "rpt" not in captured["kwargs"]
    assert captured["kwargs"]["method"] == "forth"
    assert result.loc[0, "asked"] == [5, 15]
    blocks = find_rpt_blocks(cell, [_builtin(), also])
    assert len(blocks) == 4


def test_a_cycle_in_two_tests_is_one_curve_and_two_blocks(monkeypatch):
    captured = {}

    def fake(cell, cycle=None, cycles=None, **kwargs):
        captured["cycles"] = list(cycles)
        return pd.DataFrame()

    monkeypatch.setattr("cellpy.readers.capacity_curves.get_cap", fake)
    cell = _protocol([(5, 0.05, 0.05, 25.0), (5, 0.05, 0.05, 25.0)])
    cell.data.summary["test_id"] = [1, 2]
    cell.data.steps["test_id"] = [1, 1, 2, 2]
    _with_capacity(cell, [1.0, 2.0])
    recipe = ReferencePerformanceTest.matching(
        "slow",
        discharge_rate=0.05,
        temperature=None,
        variables=("discharge_capacity",),
    )
    CellpyCell.get_cap(cell, rpt=recipe)
    assert captured["cycles"] == [5]
    blocks = find_rpt_blocks(cell, recipe)
    assert [(block.test_id, block.cycles) for block in blocks] == [(1, (5,)), (2, (5,))]
    labelled = CellpyCell.get_cycle_summary(cell, rpt=recipe)
    assert list(labelled["test_id"]) == [1, 2]
    assert list(labelled["rpt_block"]) == [1, 1]
    wide = rpt_values(cell, recipe)
    assert list(wide["test_id"]) == [1, 2]
    assert list(wide["capacity__discharge_capacity"]) == [1.0, 2.0]


def test_rpt_values_reads_each_role_and_warns_once_for_missing_ir():
    recipe = ReferencePerformanceTest(
        name="pair",
        temperature=None,
        roles=(
            RptRole(
                name="capacity",
                discharge_rate=0.05,
                curves=True,
                variables=("discharge_capacity", "ir_discharge"),
            ),
            RptRole(name="pulse", discharge_rate=1.0, curves=False, variables=("discharge_capacity",)),
        ),
    )
    cell = _with_capacity(
        _protocol([(20, 0.05, 0.05, 25.0), (21, 1.0, 1.0, 25.0), (22, 0.33, 0.33, 25.0)]),
        [2.0, 1.5, 0.4],
    )
    with pytest.warns(UserWarning, match="ir_discharge") as caught:
        frame = rpt_values(cell, recipe)
    assert len(caught) == 1
    assert len(frame) == 1
    assert frame.loc[0, "cycle_capacity"] == 20
    assert frame.loc[0, "cycle_pulse"] == 21
    assert frame.loc[0, "cycle_start"] == 20
    assert frame.loc[0, "cycle_end"] == 21
    assert frame.loc[0, "capacity__discharge_capacity"] == 2.0
    assert frame.loc[0, "pulse__discharge_capacity"] == 1.5
    assert pd.isna(frame.loc[0, "capacity__ir_discharge"])
    labelled = CellpyCell.get_cycle_summary(cell, rpt=recipe)
    assert list(labelled["cycle_index"]) == [20, 21]
    assert list(labelled["rpt_role"]) == ["capacity", "pulse"]
    assert list(labelled["rpt_block"]) == [1, 1]


def test_rpt_values_uses_the_last_cycle_of_a_merged_block():
    cell = _with_capacity(
        _protocol([(1, 0.05, 0.05, 25.0), (2, 0.05, 0.05, 25.0), (3, 0.05, 0.05, 25.0)]),
        [1.0, 2.0, 3.0],
    )
    recipe = ReferencePerformanceTest.matching(
        "slow",
        discharge_rate=0.05,
        temperature=None,
        variables=("discharge_capacity",),
    )
    frame = rpt_values(cell, recipe)
    assert len(frame) == 1
    assert frame.loc[0, "cycle_capacity"] == 3
    assert frame.loc[0, "cycle_start"] == 1
    assert frame.loc[0, "cycle_end"] == 3
    assert frame.loc[0, "capacity__discharge_capacity"] == 3.0
    assert "test_id" not in frame.columns
    labelled = CellpyCell.get_cycle_summary(cell, rpt=recipe)
    assert list(labelled["rpt_role"]) == ["capacity", "capacity", "capacity"]
    isolated = ReferencePerformanceTest(
        name="slow",
        temperature=None,
        isolate_cycles=True,
        roles=(RptRole(name="capacity", discharge_rate=0.05, variables=("discharge_capacity",)),),
    )
    split = rpt_values(cell, isolated)
    assert list(split["capacity__discharge_capacity"]) == [1.0, 2.0, 3.0]
    assert list(split["rpt_block"]) == [1, 2, 3]


def test_a_cycle_that_matches_two_roles_is_one_labelled_row():
    recipe = ReferencePerformanceTest(
        name="both",
        temperature=None,
        roles=(
            RptRole(name="capacity", discharge_rate=0.05, curves=True),
            RptRole(name="pulse", discharge_rate=0.05, curves=False),
        ),
    )
    cell = _protocol([(5, 0.05, 0.05, 25.0)])
    labelled = CellpyCell.get_cycle_summary(cell, rpt=recipe)
    assert len(labelled) == 1
    assert labelled.loc[0, "rpt_role"] == "capacity+pulse"


def test_an_optional_role_that_misses_is_missing_on_the_wide_row():
    recipe = ReferencePerformanceTest(
        name="opt",
        temperature=None,
        roles=(
            RptRole(name="capacity", discharge_rate=0.05, variables=("discharge_capacity",)),
            RptRole(name="pulse", discharge_rate=1.0, required=False, variables=("discharge_capacity",)),
        ),
    )
    cell = _with_capacity(_protocol([(5, 0.05, 0.05, 25.0)]), [2.0])
    frame = rpt_values(cell, recipe)
    assert frame.loc[0, "cycle_capacity"] == 5
    assert pd.isna(frame.loc[0, "cycle_pulse"])
    assert frame.loc[0, "capacity__discharge_capacity"] == 2.0
    assert pd.isna(frame.loc[0, "pulse__discharge_capacity"])


def test_all_missing_summary_test_ids_still_return_values():
    recipe = ReferencePerformanceTest.matching(
        "slow",
        discharge_rate=0.05,
        temperature=None,
        variables=("discharge_capacity",),
    )
    summary = pd.DataFrame(
        {
            "cycle_index": [5, 15],
            "test_id": [float("nan"), float("nan")],
            "discharge_capacity": [1.5, 1.4],
        }
    )
    steps = pd.DataFrame(
        [
            (5, "discharge", 0.05, 1),
            (5, "charge", 0.05, 1),
            (15, "discharge", 0.05, 2),
            (15, "charge", 0.05, 2),
        ],
        columns=["cycle_num", "step_type", "c_rate", "test_id"],
    )
    cell = SimpleNamespace(cell_name="nan-summary", data=SimpleNamespace(steps=steps, summary=summary))
    assert [(block.test_id, block.cycles) for block in find_rpt_blocks(cell, recipe)] == [
        (1, (5,)),
        (2, (15,)),
    ]
    wide = rpt_values(cell, recipe)
    assert list(wide["capacity__discharge_capacity"]) == [1.5, 1.4]
    labelled = CellpyCell.get_cycle_summary(cell, rpt=recipe)
    assert list(labelled["cycle_index"]) == [5, 15]
    assert list(labelled["discharge_capacity"]) == [1.5, 1.4]


def _mpl():
    pytest.importorskip("matplotlib")
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    return plt


def test_plot_rpt_marks_matched_cycles_on_capacity():
    plt = _mpl()
    cell = _with_capacity(
        _protocol([(1, 0.33, 0.33, 25.0), (5, 0.05, 0.05, 25.0), (15, 0.05, 0.05, 25.0)]),
        [0.4, 2.0, 1.8],
    )
    figure = plot_rpt(cell, _builtin())
    try:
        axes = figure.axes[0]
        assert [int(value) for value in axes.lines[0].get_xdata()] == [1, 5, 15]
        marked = sorted(int(value) for value in axes.collections[0].get_offsets()[:, 0])
        assert marked == [5, 15]
        assert sorted(text.get_text() for text in axes.texts) == ["1", "2"]
        assert axes.get_ylabel() == "discharge_capacity"
    finally:
        plt.close(figure)


def test_plot_rpt_on_an_existing_axes_only_adds_marks():
    plt = _mpl()
    cell = _with_capacity(_protocol([(5, 0.05, 0.05, 25.0)]), [2.0])
    figure, axes = plt.subplots()
    try:
        returned = plot_rpt(cell, _builtin(), ax=axes)
        assert returned is figure
        assert len(axes.lines) == 0
        assert [int(value) for value in axes.collections[0].get_offsets()[:, 0]] == [5]
        assert [text.get_text() for text in axes.texts] == ["1"]
    finally:
        plt.close(figure)


def test_plot_rpt_empty_match_draws_the_line_without_marks():
    plt = _mpl()
    cell = _with_capacity(_protocol([(1, 0.33, 0.33, 25.0)]), [0.4])
    with pytest.warns(UserWarning, match="matched no blocks"):
        figure = plot_rpt(cell, _builtin())
    try:
        axes = figure.axes[0]
        assert [int(value) for value in axes.lines[0].get_xdata()] == [1]
        assert len(axes.collections) == 0
        assert len(axes.texts) == 0
    finally:
        plt.close(figure)


def test_plot_rpt_keeps_a_line_when_a_test_id_is_missing():
    plt = _mpl()
    summary = pd.DataFrame(
        {
            "cycle_index": [5, 15],
            "test_id": [float("nan"), 2],
            "temperature_mean": [25.0, 25.0],
            "discharge_capacity": [0.4, 1.4],
        }
    )
    steps = pd.DataFrame(
        [
            (5, "discharge", 0.33, float("nan")),
            (5, "charge", 0.33, float("nan")),
            (15, "discharge", 0.05, 2),
            (15, "charge", 0.05, 2),
        ],
        columns=["cycle_num", "step_type", "c_rate", "test_id"],
    )
    cell = SimpleNamespace(cell_name="blank-id", data=SimpleNamespace(steps=steps, summary=summary))
    recipe = ReferencePerformanceTest.matching(
        "slow",
        discharge_rate=0.05,
        temperature=None,
        variables=("discharge_capacity",),
    )
    figure = plot_rpt(cell, recipe)
    try:
        axes = figure.axes[0]
        lines = sorted(int(value) for line in axes.lines for value in line.get_xdata())
        assert lines == [5, 15]
        marked = [int(value) for value in axes.collections[0].get_offsets()[:, 0]]
        assert marked == [15]
    finally:
        plt.close(figure)


def test_plot_rpt_missing_capacity_column_raises():
    cell = _protocol([(1, 0.05, 0.05, 25.0)])
    with pytest.raises(KeyError, match="discharge_capacity"):
        plot_rpt(cell, _builtin())


def test_plot_rpt_requires_the_matplotlib_extra(monkeypatch):
    import importlib.util

    from cellpy.exceptions import OptionalDependencyError

    real = importlib.util.find_spec

    def hidden(name, *args, **kwargs):
        if name == "matplotlib":
            return None
        return real(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", hidden)
    cell = _with_capacity(_protocol([(1, 0.05, 0.05, 25.0)]), [2.0])
    with pytest.raises(OptionalDependencyError, match="plotting-mpl"):
        plot_rpt(cell, _builtin())


def test_get_cycle_summary_without_rpt_copies_and_filters():
    cell = _protocol([(1, 0.05, 0.05, 25.0), (2, 0.33, 0.33, 25.0)])
    copied = CellpyCell.get_cycle_summary(cell)
    assert copied is not cell.data.summary
    copied.loc[0, "cycle_index"] = -1
    assert cell.data.summary.loc[0, "cycle_index"] == 1
    filtered = CellpyCell.get_cycle_summary(cell, cycles=[2])
    assert list(filtered["cycle_index"]) == [2]
    assert "rpt_role" not in filtered.columns


class _ScanRowKeys(rpt_module._RowKeys):
    """The search before the index: every lookup reads through all rows."""

    @property
    def test_ids(self):
        return {test_id for test_id, _cycle in self.rows if test_id is not None}

    @property
    def owned_cycles(self):
        return {cycle for _test_id, cycle in self.rows if cycle is not None}

    def owners(self, cycle):
        return {test_id for test_id, found in self.rows if found == cycle and test_id is not None}

    def cycles_of(self, test_ids):
        return {cycle for test_id, cycle in self.rows if test_id in test_ids and cycle is not None}

    def positions_of(self, test_ids):
        return [index for index, (test_id, _cycle) in enumerate(self.rows) if test_id in test_ids]


def _random_ids(rng, size, highest):
    """Whole numbers, or floats with some missing and some not whole."""

    values = rng.integers(0, highest + 1, size)
    if rng.random() < 0.5:
        return values
    values = values.astype(float)
    values[rng.random(size) < 0.15] = np.nan
    values[rng.random(size) < 0.05] += 0.5
    return values


def _random_frames(seed):
    rng = np.random.default_rng(seed)
    n_steps, n_summary = rng.integers(0, 40), rng.integers(0, 20)
    n_tests, n_cycles = rng.integers(0, 5), rng.integers(1, 15)
    steps = pd.DataFrame({"cycle_num": _random_ids(rng, n_steps, n_cycles)})
    summary = pd.DataFrame({"cycle_index": _random_ids(rng, n_summary, n_cycles)})
    if rng.random() < 0.85:
        steps["test_id"] = _random_ids(rng, n_steps, n_tests)
    if rng.random() < 0.85:
        # An offset gives the two frames different ids for the same test.
        summary["test_id"] = _random_ids(rng, n_summary, n_tests) + rng.integers(0, 3)
    return steps, summary


def _split(steps, summary):
    return [
        (test_id, list(step_rows.index), list(summary_rows.index))
        for test_id, step_rows, summary_rows in rpt_module._iter_tests(steps, summary)
    ]


def test_indexed_search_splits_tests_like_the_row_scan(monkeypatch):
    frames = [_random_frames(seed) for seed in range(300)]
    indexed = [_split(steps, summary) for steps, summary in frames]
    monkeypatch.setattr(rpt_module, "_RowKeys", _ScanRowKeys)
    scanned = [_split(steps, summary) for steps, summary in frames]
    assert any(len(tests) > 1 for tests in scanned)
    assert indexed == scanned


@pytest.mark.parametrize("cycles_restart", [False, True])
def test_indexed_search_finds_the_same_blocks_on_a_cell_with_many_tests(monkeypatch, cycles_restart):
    n_tests, n_cycles = 40, 12
    total = n_tests * n_cycles
    numbers = np.arange(total)
    summary = pd.DataFrame(
        {
            "test_id": numbers // n_cycles,
            "cycle_index": numbers % n_cycles + 1 if cycles_restart else numbers + 1,
            "temperature_mean": 25.0,
        }
    )
    # Every fifth cycle is a C/20 checkup, each cycle has six steps.
    steps = summary.rename(columns={"cycle_index": "cycle_num"}).drop(columns="temperature_mean")
    steps = steps.assign(c_rate=np.where(numbers % 5 == 0, 0.05, 0.5)).loc[numbers.repeat(6)]
    steps["step_type"] = ["charge", "discharge"] * (total * 3)
    cell = SimpleNamespace(cell_name="many tests", data=SimpleNamespace(steps=steps, summary=summary))

    indexed = find_rpt_blocks(cell, _builtin())
    monkeypatch.setattr(rpt_module, "_RowKeys", _ScanRowKeys)
    assert {block.test_id for block in indexed} == set(range(n_tests))
    assert indexed == find_rpt_blocks(cell, _builtin())


@pytest.mark.parametrize("n_tests", [2, 20])
def test_search_reads_each_table_once_however_many_tests(monkeypatch, n_tests):
    """Reading a table once per row made cells with many tests take hours."""

    full_reads = []

    class CountedRows(list):
        def __iter__(self):
            full_reads.append(len(self))
            return super().__iter__()

    class CountedRowKeys(rpt_module._RowKeys):
        def __init__(self, rows=()):
            super().__init__(CountedRows(rows))

    monkeypatch.setattr(rpt_module, "_RowKeys", CountedRowKeys)
    summary = pd.DataFrame({"test_id": np.repeat(np.arange(n_tests), 5), "cycle_index": np.arange(n_tests * 5)})
    steps = summary.rename(columns={"cycle_index": "cycle_num"}).loc[lambda frame: frame.index.repeat(3)]
    assert len(_split(steps, summary)) == n_tests
    assert len(full_reads) == 2
