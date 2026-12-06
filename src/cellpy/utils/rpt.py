"""Named reference-performance recipes (issue #888).

A recipe is a frozen document. BatBase stores it and passes it back.
Rates are absolute C, the same sign as step ``c_rate``. ``find_slow_cycles``
and ``find_rpt_blocks`` read the step table and the summary. The recipe is
not written onto the cell.

The decision record is ``.issueflows/04-designs-and-guides/rpt-selection.md``.
"""

from __future__ import annotations

import json
import math
import tomllib
import warnings
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from cellpy.utils.rate_token import parse_rate_token

#: Absolute C. Tighter than ``rate_match.DEFAULT_RATE_TOLERANCE`` (0.05).
RPT_RATE_TOLERANCE = 0.01

BUILTIN_RPT_NAME = "c20_25c"
SCHEMA_VERSION = 1

_CAPACITY_ROLE = "capacity"
_CAPACITY_VARIABLES = (
    "discharge_capacity",
    "charge_capacity",
    "ir_discharge",
    "ir_charge",
)

_BAND_KEYS = frozenset({"column", "value", "delta"})
_ROLE_KEYS = frozenset(
    {
        "name",
        "charge_rate",
        "discharge_rate",
        "rate_tolerance",
        "temperature",
        "temperature_delta",
        "curves",
        "required",
        "variables",
        "bands",
    }
)
_RECIPE_KEYS = frozenset(
    {
        "schema",
        "name",
        "version",
        "rate_tolerance",
        "temperature",
        "temperature_delta",
        "max_gap",
        "isolate_cycles",
        "roles",
    }
)


def _reject_unknown(data: Mapping[Any, Any], allowed: frozenset[str], what: str) -> None:
    unknown = sorted(str(key) for key in set(data) - allowed)
    if not unknown:
        return
    label = "key" if len(unknown) == 1 else "keys"
    names = ", ".join(repr(key) for key in unknown)
    raise ValueError(f"Unknown {what} {label} {names}")


def _as_name(value: Any, what: str) -> str:
    if not isinstance(value, str) or value.strip() == "":
        raise ValueError(f"RPT {what} is empty")
    if value != value.strip():
        raise ValueError(f"RPT {what} {value!r} has surrounding space")
    return value


def _as_sequence(value: Any, what: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"RPT {what} must be a list")
    return value


def _as_bool(value: Any, what: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"RPT {what} must be a bool, got {value!r}")
    return value


def _as_int(value: Any, what: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"RPT {what} must be an int, got {value!r}")
    if minimum is not None and value < minimum:
        raise ValueError(f"RPT {what} must be >= {minimum}, got {value!r}")
    return value


def _as_schema(value: Any) -> int:
    number = _as_int(value, "schema")
    if number != SCHEMA_VERSION:
        raise ValueError(f"Unsupported RPT schema {number}")
    return number


def _as_finite_float(
    value: Any,
    what: str,
    *,
    minimum: float | None = None,
    allow_none: bool = False,
) -> float | None:
    if value is None and allow_none:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"RPT {what} must be a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"RPT {what} must be finite, got {value!r}")
    if minimum is not None and number < minimum:
        raise ValueError(f"RPT {what} must be >= {minimum}, got {value!r}")
    return number


def _as_rate(value: Any, what: str) -> float | str | None:
    """Absolute C as a number, or a rate token. ``None`` means unset."""

    if value is None:
        return None
    if isinstance(value, str):
        if parse_rate_token(value) is None:
            raise ValueError(f"RPT {what} token {value!r} is not a rate token (c20, 1c, 3c4)")
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"RPT {what} must be a positive C-rate or a rate token, got {value!r}")
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"RPT {what} must be a finite number > 0, got {value!r}")
    return number


def _as_variable(value: Any) -> str:
    if not isinstance(value, str) or value.strip() == "" or value != value.strip():
        raise ValueError(f"RPT variable must be a non-empty string, got {value!r}")
    return value


@dataclass(frozen=True)
class RptBand:
    """One extra summary setpoint.

    ``delta`` is an absolute slack in the same unit as ``column`` and must
    be >= 0. How the slack is applied to a cell is not this class's job.
    """

    column: str
    value: float
    delta: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "column", _as_name(self.column, "band column"))
        object.__setattr__(self, "value", _as_finite_float(self.value, "band value"))
        object.__setattr__(
            self,
            "delta",
            _as_finite_float(self.delta, "band delta", minimum=0),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"column": self.column, "value": self.value, "delta": self.delta}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RptBand:
        if not isinstance(data, Mapping):
            raise ValueError("RPT band must be an object")
        _reject_unknown(data, _BAND_KEYS, "RPT band")
        missing = [key for key in ("column", "value", "delta") if key not in data]
        if missing:
            raise ValueError(f"RPT band is missing {missing[0]!r}")
        return cls(column=data["column"], value=data["value"], delta=data["delta"])


def _coerce_band(value: Any) -> RptBand:
    if isinstance(value, RptBand):
        return value
    if isinstance(value, Mapping):
        return RptBand.from_dict(value)
    raise ValueError("RPT band must be an object")


@dataclass(frozen=True)
class RptRole:
    """One sub-test inside a recipe. Set predicates are AND-ed.

    A role needs a charge rate, a discharge rate, or at least one band.
    Temperature alone is not a role. ``None`` on a rate, tolerance, or
    temperature means "unset": tolerance and temperature then inherit the
    recipe when a later step resolves cycles.
    """

    name: str
    charge_rate: float | str | None = None
    discharge_rate: float | str | None = None
    rate_tolerance: float | None = None
    temperature: float | None = None
    temperature_delta: float | None = None
    curves: bool = False
    required: bool = True
    variables: tuple[str, ...] = ()
    bands: tuple[RptBand, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", _as_name(self.name, "role name"))
        object.__setattr__(self, "charge_rate", _as_rate(self.charge_rate, "charge_rate"))
        object.__setattr__(self, "discharge_rate", _as_rate(self.discharge_rate, "discharge_rate"))
        object.__setattr__(
            self,
            "rate_tolerance",
            _as_finite_float(self.rate_tolerance, "rate_tolerance", minimum=0, allow_none=True),
        )
        object.__setattr__(
            self,
            "temperature",
            _as_finite_float(self.temperature, "temperature", allow_none=True),
        )
        object.__setattr__(
            self,
            "temperature_delta",
            _as_finite_float(
                self.temperature_delta,
                "temperature_delta",
                minimum=0,
                allow_none=True,
            ),
        )
        object.__setattr__(self, "curves", _as_bool(self.curves, "curves"))
        object.__setattr__(self, "required", _as_bool(self.required, "required"))
        variables = _as_sequence(self.variables, "variables")
        object.__setattr__(self, "variables", tuple(_as_variable(item) for item in variables))
        bands = _as_sequence(self.bands, "bands")
        object.__setattr__(self, "bands", tuple(_coerce_band(item) for item in bands))
        if self.charge_rate is None and self.discharge_rate is None and not self.bands:
            raise ValueError(f"RPT role {self.name!r} needs a charge rate, a discharge rate, or a band")

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe role. Null fields and empty collections are omitted."""

        data: dict[str, Any] = {"name": self.name}
        if self.charge_rate is not None:
            data["charge_rate"] = self.charge_rate
        if self.discharge_rate is not None:
            data["discharge_rate"] = self.discharge_rate
        if self.rate_tolerance is not None:
            data["rate_tolerance"] = self.rate_tolerance
        if self.temperature is not None:
            data["temperature"] = self.temperature
        if self.temperature_delta is not None:
            data["temperature_delta"] = self.temperature_delta
        data["curves"] = self.curves
        data["required"] = self.required
        if self.variables:
            data["variables"] = list(self.variables)
        if self.bands:
            data["bands"] = [band.to_dict() for band in self.bands]
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RptRole:
        if not isinstance(data, Mapping):
            raise ValueError("RPT role must be an object")
        _reject_unknown(data, _ROLE_KEYS, "RPT role")
        kwargs: dict[str, Any] = {}
        for key in _ROLE_KEYS:
            if key in data:
                kwargs[key] = data[key]
        if "bands" in kwargs:
            kwargs["bands"] = _as_sequence(kwargs["bands"], "bands")
        if "variables" in kwargs:
            kwargs["variables"] = _as_sequence(kwargs["variables"], "variables")
        return cls(**kwargs)


def _coerce_role(value: Any) -> RptRole:
    if isinstance(value, RptRole):
        return value
    if isinstance(value, Mapping):
        return RptRole.from_dict(value)
    raise ValueError("RPT role must be an object")


@dataclass(frozen=True)
class ReferencePerformanceTest:
    """One named reference-performance recipe (schema 1).

    Rates are absolute C, the same sign as step ``c_rate`` and summary
    ``charge_c_rate`` / ``discharge_c_rate``. A negative discharge rate
    matches nothing. Do not store a signed target.

    ``version`` is the lab's revision. It is round-tripped and not
    interpreted. ``schema`` is this document format. cellpy does not write
    the recipe onto the cell. BatBase stores the dict and passes it to
    ``from_dict``.
    """

    name: str
    version: int = 1
    schema: int = SCHEMA_VERSION
    roles: tuple[RptRole, ...] = ()
    rate_tolerance: float = RPT_RATE_TOLERANCE
    temperature: float | None = 25.0
    temperature_delta: float = 1.0
    max_gap: int = 0
    isolate_cycles: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", _as_name(self.name, "name"))
        object.__setattr__(self, "version", _as_int(self.version, "version"))
        object.__setattr__(self, "schema", _as_schema(self.schema))
        object.__setattr__(
            self,
            "rate_tolerance",
            _as_finite_float(self.rate_tolerance, "rate_tolerance", minimum=0),
        )
        object.__setattr__(
            self,
            "temperature",
            _as_finite_float(self.temperature, "temperature", allow_none=True),
        )
        object.__setattr__(
            self,
            "temperature_delta",
            _as_finite_float(self.temperature_delta, "temperature_delta", minimum=0),
        )
        object.__setattr__(self, "max_gap", _as_int(self.max_gap, "max_gap", minimum=0))
        object.__setattr__(self, "isolate_cycles", _as_bool(self.isolate_cycles, "isolate_cycles"))
        roles = tuple(_coerce_role(item) for item in _as_sequence(self.roles, "roles"))
        object.__setattr__(self, "roles", roles)
        if not roles:
            raise ValueError(f"RPT {self.name!r} has no roles")
        seen: set[str] = set()
        for role in roles:
            if role.name in seen:
                raise ValueError(f"Duplicate RPT role name {role.name!r}")
            seen.add(role.name)
        if self.isolate_cycles and len(roles) != 1:
            raise ValueError(
                "isolate_cycles=True is only valid for a one-role recipe " f"(RPT {self.name!r} has {len(roles)} roles)"
            )

    @classmethod
    def matching(
        cls,
        name: str,
        *,
        charge_rate: float | str | None = None,
        discharge_rate: float | str | None = None,
        temperature: float | None = 25.0,
        temperature_delta: float = 1.0,
        rate_tolerance: float = RPT_RATE_TOLERANCE,
        variables: Sequence[str] = _CAPACITY_VARIABLES,
    ) -> ReferencePerformanceTest:
        """One capacity role for a single slow-cycle check.

        Schema 1, version 1, ``curves=True``, ``required=True``.
        ``rate_tolerance`` defaults to ``RPT_RATE_TOLERANCE`` (0.01),
        not the 0.05 used by ``checkup_readings``.
        """

        role = RptRole(
            name=_CAPACITY_ROLE,
            charge_rate=charge_rate,
            discharge_rate=discharge_rate,
            curves=True,
            required=True,
            variables=tuple(variables),
        )
        return cls(
            name=name,
            version=1,
            schema=SCHEMA_VERSION,
            roles=(role,),
            rate_tolerance=rate_tolerance,
            temperature=temperature,
            temperature_delta=temperature_delta,
        )

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe document.

        Null role fields are omitted. ``temperature`` is always present,
        including null, because the default is 25 °C. Omitting null would
        turn "do not filter on temperature" into that default.
        """

        return {
            "schema": self.schema,
            "name": self.name,
            "version": self.version,
            "rate_tolerance": self.rate_tolerance,
            "temperature": self.temperature,
            "temperature_delta": self.temperature_delta,
            "max_gap": self.max_gap,
            "isolate_cycles": self.isolate_cycles,
            "roles": [role.to_dict() for role in self.roles],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ReferencePerformanceTest:
        if not isinstance(data, Mapping):
            raise ValueError("RPT document must be an object")
        _reject_unknown(data, _RECIPE_KEYS, "RPT")
        if "name" not in data:
            raise ValueError("RPT name is empty")
        kwargs: dict[str, Any] = {"name": data["name"]}
        for key in _RECIPE_KEYS - {"name"}:
            if key in data:
                kwargs[key] = data[key]
        return cls(**kwargs)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2) + "\n"

    @classmethod
    def from_json(cls, text: str) -> ReferencePerformanceTest:
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"RPT JSON is not valid: {exc.msg}") from exc
        if not isinstance(data, dict):
            raise ValueError("RPT JSON must be an object")
        return cls.from_dict(data)

    def to_toml(self) -> str:
        """TOML for the same dict ``to_dict`` emits.

        TOML has no null. A recipe with ``temperature=None`` cannot be
        written this way; use ``to_json``.
        """

        data = self.to_dict()
        if data.get("temperature") is None:
            raise ValueError(
                "TOML cannot encode temperature null. Use JSON for a recipe " "that does not filter on temperature."
            )
        return _recipe_toml(data)

    @classmethod
    def from_toml(cls, text: str) -> ReferencePerformanceTest:
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(f"RPT TOML is not valid: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("RPT TOML must be a table")
        return cls.from_dict(data)


def _builtin_c20_25c() -> ReferencePerformanceTest:
    """Volta's slow cycle at 25 °C, with the discharge rate made absolute."""

    return ReferencePerformanceTest(
        name=BUILTIN_RPT_NAME,
        version=1,
        schema=SCHEMA_VERSION,
        rate_tolerance=RPT_RATE_TOLERANCE,
        temperature=25.0,
        temperature_delta=1.0,
        max_gap=0,
        isolate_cycles=False,
        roles=(
            RptRole(
                name=_CAPACITY_ROLE,
                charge_rate=0.05,
                discharge_rate=0.05,
                curves=True,
                required=True,
                variables=_CAPACITY_VARIABLES,
            ),
        ),
    )


def build_catalog(
    recipes: Iterable[ReferencePerformanceTest],
) -> dict[str, ReferencePerformanceTest]:
    """Index recipes by ``name``. A repeated name is a ``ValueError``."""

    found: dict[str, ReferencePerformanceTest] = {}
    for recipe in recipes:
        if not isinstance(recipe, ReferencePerformanceTest):
            raise TypeError("RPT catalog entries must be ReferencePerformanceTest, " f"got {type(recipe).__name__}")
        if recipe.name in found:
            raise ValueError(f"Duplicate RPT name {recipe.name!r}")
        found[recipe.name] = recipe
    return found


def _recipe_from_definition(key: str, definition: Any) -> ReferencePerformanceTest:
    if not isinstance(key, str) or key.strip() == "" or key != key.strip():
        raise ValueError(f"RPT catalog key {key!r} is empty")
    if isinstance(definition, ReferencePerformanceTest):
        payload: dict[str, Any] = definition.to_dict()
    elif hasattr(definition, "model_dump"):
        payload = definition.model_dump(by_alias=True)
    elif isinstance(definition, Mapping):
        payload = dict(definition)
    else:
        raise TypeError(f"RPT definition {key!r} must be a recipe or a mapping, " f"got {type(definition).__name__}")
    name = payload.get("name")
    if name in (None, ""):
        payload["name"] = key
    elif name != key:
        raise ValueError(f"RPT definition key {key!r} does not match name {name!r}")
    return ReferencePerformanceTest.from_dict(payload)


def _recipes_for(rpt_config: Any) -> dict[str, ReferencePerformanceTest]:
    """Builtin catalog with ``definitions`` replacing the same name."""

    overlay: list[ReferencePerformanceTest] = []
    replaced: set[str] = set()
    for key, definition in rpt_config.definitions.items():
        recipe = _recipe_from_definition(key, definition)
        replaced.add(recipe.name)
        overlay.append(recipe)
    recipes: list[ReferencePerformanceTest] = []
    if BUILTIN_RPT_NAME not in replaced:
        recipes.append(_builtin_c20_25c())
    recipes.extend(overlay)
    return build_catalog(recipes)


def catalog(config: Any | None = None) -> dict[str, ReferencePerformanceTest]:
    """Code catalog plus ``config.rpt.definitions``.

    A definition replaces the builtin of the same name. It is a complete
    recipe: omitted fields take the recipe defaults, not the rest of the
    builtin. ``config`` defaults to the loaded session config.
    """

    if config is None:
        from cellpy.config import get_config

        config = get_config()
    return _recipes_for(config.rpt)


def resolve_rpt(
    rpt: str | ReferencePerformanceTest,
    *,
    config: Any | None = None,
) -> ReferencePerformanceTest:
    """Return a recipe object.

    A ``ReferencePerformanceTest`` is returned as itself. ``"default"``
    reads ``config.rpt.default`` and looks that name up. Any other string is
    a catalog name. A missing name raises ``KeyError`` naming the catalog.
    """

    if isinstance(rpt, ReferencePerformanceTest):
        return rpt
    if not isinstance(rpt, str):
        raise TypeError("rpt must be a name or a ReferencePerformanceTest, " f"got {type(rpt).__name__}")
    if rpt.strip() == "" or rpt != rpt.strip():
        raise ValueError("RPT name is empty")
    if config is None:
        from cellpy.config import get_config

        config = get_config()
    recipes = catalog(config)
    name = config.rpt.default if rpt == "default" else rpt
    if name not in recipes:
        known = ", ".join(sorted(recipes))
        if rpt == "default":
            raise KeyError(f"Unknown RPT {name!r} (config rpt.default). Known recipes: {known}")
        raise KeyError(f"Unknown RPT {name!r}. Known recipes: {known}")
    return recipes[name]


def _toml_string(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"TOML cannot encode {value!r}")
        text = format(value, ".12g")
        if "e" not in text.lower() and "." not in text:
            text += ".0"
        return text
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return _toml_string(value)
    if isinstance(value, Mapping):
        return _toml_inline(value)
    if isinstance(value, list):
        inner = ", ".join(_toml_value(item) for item in value)
        return f"[{inner}]"
    if value is None:
        raise ValueError("TOML cannot encode null")
    raise ValueError(f"TOML cannot encode {type(value).__name__}")


def _toml_inline(data: Mapping[str, Any]) -> str:
    parts = [f"{key} = {_toml_value(value)}" for key, value in data.items()]
    return "{ " + ", ".join(parts) + " }" if parts else "{}"


def _recipe_toml(data: Mapping[str, Any]) -> str:
    lines: list[str] = []
    for key, value in data.items():
        if key == "roles":
            continue
        lines.append(f"{key} = {_toml_value(value)}")
    roles = data.get("roles") or []
    if roles:
        lines.append("roles = " + _toml_value(list(roles)))
    return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class RptBlock:
    """One RPT event: the matching cycles and the last cycle of each role.

    ``block_id`` counts events inside one test, in cycle order. It is not
    stable if a cycle is inserted earlier in the file. The recipe identity
    is ``rpt_name`` and ``rpt_version``.
    """

    block_id: int
    test_id: int | None
    cycles: tuple[int, ...]
    roles: Mapping[str, int]
    rpt_name: str
    rpt_version: int


def _summary_headers():
    from cellpy.parameters.internal_settings import get_headers_summary

    return get_headers_summary()


def _cell_label(cell: Any) -> str:
    for owner in (cell, getattr(cell, "data", None)):
        if owner is None:
            continue
        name = getattr(owner, "cell_name", None)
        if isinstance(name, str) and name.strip():
            return name
    files = getattr(cell, "file_names", None) or []
    if files:
        leaf = Path(str(files[0])).name
        if leaf:
            return leaf
    return "cell"


def _cell_frames(cell: Any) -> tuple[Any, Any]:
    data = getattr(cell, "data", None)
    if data is None:
        return None, None
    return getattr(data, "steps", None), getattr(data, "summary", None)


def _whole_number(value: Any) -> int | None:
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number != int(number):
        return None
    return int(number)


def _id_set(frame: Any, column: str) -> set[int]:
    if frame is None or column not in getattr(frame, "columns", []):
        return set()
    found: set[int] = set()
    for value in frame[column]:
        number = _whole_number(value)
        if number is not None:
            found.add(number)
    return found


def _steps_have_c_rate(steps: Any) -> bool:
    if steps is None or getattr(steps, "empty", True):
        return False
    return {"cycle_num", "step_type", "c_rate"} <= set(steps.columns)


def _direction_has_finite_rate(steps: Any, direction: str) -> bool:
    rows = steps.loc[steps["step_type"] == direction, "c_rate"]
    for value in rows:
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            return True
    return False


def _warn(message: str) -> None:
    warnings.warn(message, UserWarning, stacklevel=3)


def _rate_cycles(
    steps: Any,
    charge_rate: float | str | None,
    discharge_rate: float | str | None,
    rate_tolerance: float,
    label: str,
    *,
    warn: bool,
) -> set[int] | None:
    """Matching cycles, or ``None`` when no rate predicate is set."""

    targets = []
    if charge_rate is not None:
        targets.append(("charge", charge_rate))
    if discharge_rate is not None:
        targets.append(("discharge", discharge_rate))
    if not targets:
        return None
    if not _steps_have_c_rate(steps):
        if warn:
            _warn(f"RPT rate match on {label} has no step c_rate; that rate matches no cycle.")
        return set()
    if not any(_direction_has_finite_rate(steps, direction) for direction, _target in targets):
        if warn:
            _warn(f"RPT rate match on {label} has no finite step c_rate; that rate matches no cycle.")
        return set()
    from cellpy.utils.rate_match import match_rate_cycles

    matched: set[int] | None = None
    for direction, target in targets:
        cycles = set(
            match_rate_cycles(
                steps,
                target,
                rate_tolerance=rate_tolerance,
                direction=direction,
            )
        )
        matched = cycles if matched is None else matched & cycles
    return matched


def _setpoint_cycles(
    summary: Any,
    column: str,
    value: float,
    delta: float,
    label: str,
    *,
    warn: bool,
) -> set[int]:
    from cellpy.filters.summary import filter_summary

    frame = summary if summary is not None else pd.DataFrame()
    spec = {"value": value, "delta": delta, "closed": "both"}
    if column not in getattr(frame, "columns", []):
        filter_summary(frame, temperature=spec, temperature_columns=column)
    series = frame[column]
    if len(series) == 0 or bool(series.isna().all()):
        if warn:
            _warn(f"RPT column {column!r} on {label} is empty; that setpoint matches no cycle.")
        return set()
    filtered = filter_summary(frame, temperature=spec, temperature_columns=column)
    cycle_column = _summary_headers().cycle_index
    if cycle_column not in filtered.columns:
        raise KeyError(
            f"filter_summary: missing column(s) [{cycle_column!r}] "
            f"(available: {list(filtered.columns)[:8]}...)."
        )
    return _id_set(filtered, cycle_column)


@dataclass(frozen=True)
class _MatchSpec:
    charge_rate: float | str | None
    discharge_rate: float | str | None
    rate_tolerance: float
    temperature: float | None
    temperature_delta: float
    bands: tuple[RptBand, ...]


def _match_frame(steps: Any, summary: Any, spec: _MatchSpec, label: str, *, warn: bool) -> set[int]:
    """Cycles in one test (or in a cell with no ``test_id``) that match."""

    selected: set[int] | None = None

    def restrict(cycles: set[int]) -> None:
        nonlocal selected
        selected = cycles if selected is None else selected & cycles

    rates = _rate_cycles(
        steps,
        spec.charge_rate,
        spec.discharge_rate,
        spec.rate_tolerance,
        label,
        warn=warn,
    )
    if rates is not None:
        restrict(rates)
    if spec.temperature is not None:
        column = _summary_headers().temperature_mean
        restrict(
            _setpoint_cycles(
                summary,
                column,
                float(spec.temperature),
                float(spec.temperature_delta),
                label,
                warn=warn,
            )
        )
    for band in spec.bands:
        restrict(_setpoint_cycles(summary, band.column, band.value, band.delta, label, warn=warn))
    if selected is None:
        cycle_column = _summary_headers().cycle_index
        selected = _id_set(summary, cycle_column) or _id_set(steps, "cycle_num")
    return selected


def _slice_test(frame: Any, column: str, test_id: int | None) -> Any:
    if frame is None or column not in getattr(frame, "columns", []):
        return frame
    mask = frame[column].map(lambda value: _whole_number(value) == test_id)
    return frame.loc[mask]


def _iter_tests(steps: Any, summary: Any):
    """Yield ``(test_id, steps, summary)``. One yield when there is no test column.

    Each test is sliced on its own before rate and summary predicates run,
    so cycle 5 in test 1 is not judged on test 2's steps.
    """

    headers = _summary_headers()
    summary_column = headers.test_id
    has_summary = summary is not None and summary_column in getattr(summary, "columns", [])
    has_steps = steps is not None and "test_id" in getattr(steps, "columns", [])
    if not has_summary and not has_steps:
        yield None, steps, summary
        return
    first_cycle: dict[int | None, int] = {}

    def note(frame: Any, test_column: str, cycle_column: str) -> None:
        if frame is None or test_column not in getattr(frame, "columns", []):
            return
        cycles = frame[cycle_column] if cycle_column in frame.columns else None
        for index, test in enumerate(frame[test_column]):
            test_id = _whole_number(test)
            cycle = _whole_number(cycles.iloc[index]) if cycles is not None else None
            if test_id not in first_cycle or (cycle is not None and cycle < first_cycle[test_id]):
                first_cycle[test_id] = cycle if cycle is not None else first_cycle.get(test_id, 10**12)

    note(summary, summary_column, headers.cycle_index)
    note(steps, "test_id", "cycle_num")
    for test_id in sorted(first_cycle, key=lambda key: (first_cycle[key], key is None, key or 0)):
        yield (
            test_id,
            _slice_test(steps, "test_id", test_id) if has_steps else steps,
            _slice_test(summary, summary_column, test_id) if has_summary else summary,
        )


def find_slow_cycles(
    cell: Any,
    *,
    charge_rate: float | str | None = None,
    discharge_rate: float | str | None = None,
    rate_tolerance: float = RPT_RATE_TOLERANCE,
    temperature: float | None = None,
    temperature_delta: float = 1.0,
    bands: Sequence[RptBand | Mapping[str, Any]] = (),
) -> list[int]:
    """Every cycle that matches, ascending. No grouping.

    A set charge rate and a set discharge rate are intersected. Each call
    uses the step table's peak ``c_rate`` (``match_rate_cycles``), not the
    summary's first-step rate. Predicates are applied per ``test_id``, so
    one test's peak does not reject another test's cycle with the same
    number. Temperature and bands are inclusive summary setpoints. A
    missing predicate column raises ``KeyError``. No step ``c_rate``, or a
    column that is all missing, warns and that predicate matches nothing.
    """

    label = _cell_label(cell)
    steps, summary = _cell_frames(cell)
    spec = _MatchSpec(
        charge_rate=charge_rate,
        discharge_rate=discharge_rate,
        rate_tolerance=rate_tolerance,
        temperature=temperature,
        temperature_delta=temperature_delta,
        bands=tuple(_coerce_band(band) for band in bands),
    )
    # Warn or raise against the whole cell once. Per-test slices stay quiet.
    _match_frame(steps, summary, spec, label, warn=True)
    found: set[int] = set()
    for _test_id, step_rows, summary_rows in _iter_tests(steps, summary):
        found |= _match_frame(step_rows, summary_rows, spec, label, warn=False)
    return sorted(found)


def _runs(cycles: list[int], *, max_gap: int, isolate: bool) -> list[list[int]]:
    if isolate:
        return [[cycle] for cycle in cycles]
    if not cycles:
        return []
    grouped = [[cycles[0]]]
    for previous, current in zip(cycles, cycles[1:]):
        if current - previous > max_gap + 1:
            grouped.append([current])
        else:
            grouped[-1].append(current)
    return grouped


def _as_recipes(rpt: Any) -> list[ReferencePerformanceTest]:
    if isinstance(rpt, str):
        return [resolve_rpt(rpt)]
    if isinstance(rpt, ReferencePerformanceTest):
        return [rpt]
    if isinstance(rpt, Sequence) and not isinstance(rpt, (str, bytes)):
        recipes: list[ReferencePerformanceTest] = []
        for item in rpt:
            if isinstance(item, str):
                recipes.append(resolve_rpt(item))
            elif isinstance(item, ReferencePerformanceTest):
                recipes.append(item)
            else:
                raise TypeError("rpt must be a name or a ReferencePerformanceTest, " f"got {type(item).__name__}")
        return recipes
    raise TypeError("rpt must be a name or a ReferencePerformanceTest, " f"got {type(rpt).__name__}")


def _role_spec(recipe: ReferencePerformanceTest, role: RptRole) -> _MatchSpec:
    return _MatchSpec(
        charge_rate=role.charge_rate,
        discharge_rate=role.discharge_rate,
        rate_tolerance=recipe.rate_tolerance if role.rate_tolerance is None else role.rate_tolerance,
        temperature=recipe.temperature if role.temperature is None else role.temperature,
        temperature_delta=recipe.temperature_delta if role.temperature_delta is None else role.temperature_delta,
        bands=role.bands,
    )


def _blocks_for(cell: Any, recipe: ReferencePerformanceTest) -> list[RptBlock]:
    label = _cell_label(cell)
    steps, summary = _cell_frames(cell)
    specs = [(role, _role_spec(recipe, role)) for role in recipe.roles]
    # Raise or warn once on the whole cell. Matching below is per test,
    # so this pass only looks for a missing column or a dead rate table.
    rate_checked = False
    columns_checked: set[str] = set()
    temperature_column = _summary_headers().temperature_mean
    for _role, spec in specs:
        if not rate_checked and (spec.charge_rate is not None or spec.discharge_rate is not None):
            _rate_cycles(steps, spec.charge_rate, spec.discharge_rate, spec.rate_tolerance, label, warn=True)
            rate_checked = True
        if spec.temperature is not None and temperature_column not in columns_checked:
            _setpoint_cycles(
                summary,
                temperature_column,
                float(spec.temperature),
                float(spec.temperature_delta),
                label,
                warn=True,
            )
            columns_checked.add(temperature_column)
        for band in spec.bands:
            if band.column in columns_checked:
                continue
            _setpoint_cycles(summary, band.column, band.value, band.delta, label, warn=True)
            columns_checked.add(band.column)
    blocks: list[RptBlock] = []
    for test_id, step_rows, summary_rows in _iter_tests(steps, summary):
        role_cycles = {
            role.name: _match_frame(step_rows, summary_rows, spec, label, warn=False) for role, spec in specs
        }
        candidates = sorted(set().union(*role_cycles.values())) if role_cycles else []
        block_id = 0
        for run in _runs(candidates, max_gap=recipe.max_gap, isolate=recipe.isolate_cycles):
            run_set = set(run)
            if any(role.required and not (role_cycles[role.name] & run_set) for role in recipe.roles):
                continue
            chosen: dict[str, int] = {}
            for role in recipe.roles:
                hits = [cycle for cycle in run if cycle in role_cycles[role.name]]
                if hits:
                    chosen[role.name] = hits[-1]
            block_id += 1
            blocks.append(
                RptBlock(
                    block_id=block_id,
                    test_id=test_id,
                    cycles=tuple(run),
                    roles=chosen,
                    rpt_name=recipe.name,
                    rpt_version=recipe.version,
                )
            )
    if not blocks:
        _warn(f"RPT {recipe.name!r} matched no blocks on {_cell_label(cell)}.")
    return blocks


def find_rpt_blocks(
    cell: Any,
    rpt: str | ReferencePerformanceTest | Sequence[str | ReferencePerformanceTest],
) -> list[RptBlock]:
    """One block per RPT event. A sequence of recipes is OR.

    Back-to-back checkups with no non-matching cycle between them are one
    block (``max_gap=0``). The chosen cycle of each role is the last match
    in that block. ``isolate_cycles=True`` splits a one-role recipe into one
    block per cycle. A block never crosses ``test_id``. An empty match warns
    and returns ``[]``.
    """

    recipes = _as_recipes(rpt)
    if not recipes:
        _warn(f"RPT matched no blocks on {_cell_label(cell)}.")
        return []
    blocks: list[RptBlock] = []
    for recipe in recipes:
        blocks.extend(_blocks_for(cell, recipe))
    return blocks


__all__ = [
    "BUILTIN_RPT_NAME",
    "RPT_RATE_TOLERANCE",
    "ReferencePerformanceTest",
    "RptBand",
    "RptBlock",
    "RptRole",
    "build_catalog",
    "catalog",
    "find_rpt_blocks",
    "find_slow_cycles",
    "resolve_rpt",
]
