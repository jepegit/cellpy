"""Named reference-performance recipes (issue #888).

A recipe is a frozen document. BatBase stores it and passes it back.
Rates are absolute C, the same sign as step ``c_rate``. This module does
not read a cell and does not choose cycles.

The decision record is ``.issueflows/04-designs-and-guides/rpt-selection.md``.
"""

from __future__ import annotations

import json
import math
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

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
        ``rate_tolerance`` defaults to :data:`RPT_RATE_TOLERANCE` (0.01),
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
        written this way; use :meth:`to_json`.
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

    A :class:`ReferencePerformanceTest` is returned as itself. ``"default"``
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


__all__ = [
    "BUILTIN_RPT_NAME",
    "RPT_RATE_TOLERANCE",
    "ReferencePerformanceTest",
    "RptBand",
    "RptRole",
    "build_catalog",
    "catalog",
    "resolve_rpt",
]
