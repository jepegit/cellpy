"""Named reference-performance recipes (issue #888).

A recipe is a frozen document. BatBase stores it and passes it back.
Rates are absolute C, the same sign as step ``c_rate``. ``find_slow_cycles``
and ``find_rpt_blocks`` read the step table and the summary. ``rpt_values``
reads one summary row per block. ``plot_rpt`` marks those cycles on a
capacity-versus-cycle summary. The recipe is not written onto the cell.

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
from typing import Any, NamedTuple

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


class _BlockMatch(NamedTuple):
    """A block plus which cycles of the run belonged to each role."""

    block: RptBlock
    members: dict[str, frozenset[int]]
    recipe: ReferencePerformanceTest


def _summary_headers(frame: Any = None):
    """Summary header names, matched to ``frame`` when one is given.

    The RPT code was written against the legacy summary names
    (``cycle_index``, ``temperature_mean``). A native cellpy summary names
    them ``cycle_num`` and ``temperature_cell_mean``. With a ``frame`` that
    has ``cycle_num`` and no ``cycle_index``, the native names are returned.
    """
    import dataclasses

    from cellpy.parameters.internal_settings import get_headers_summary

    headers = get_headers_summary()
    columns = set(getattr(frame, "columns", ()))
    if headers.cycle_index in columns or "cycle_num" not in columns:
        return headers
    temperature = headers.temperature_mean if headers.temperature_mean in columns else "temperature_cell_mean"
    return dataclasses.replace(headers, cycle_index="cycle_num", temperature_mean=temperature)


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
        raise KeyError(
            f"RPT setpoint column {column!r} is not in the summary of {label}. "
            "For a cell without temperature data, use a recipe with "
            "temperature=None (or find_slow_cycles(..., temperature=None))."
        )
    series = frame[column]
    if len(series) == 0 or bool(series.isna().all()):
        if warn:
            _warn(f"RPT column {column!r} on {label} is empty; that setpoint matches no cycle.")
        return set()
    filtered = filter_summary(frame, temperature=spec, temperature_columns=column)
    cycle_column = _summary_headers(frame).cycle_index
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
        column = _summary_headers(summary).temperature_mean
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
        cycle_column = _summary_headers(summary).cycle_index
        selected = _id_set(summary, cycle_column) or _id_set(steps, "cycle_num")
    return selected


class _RowKeys:
    """``(test_id, cycle)`` per row of one frame, indexed once for lookups.

    A big cell has more than a million step rows and is split into many
    tests, so the lookups below must not read through ``rows`` again.
    """

    def __init__(self, rows: Sequence[tuple[int | None, int | None]] = ()) -> None:
        self.rows = rows
        self._owners: dict[int, set[int]] = {}
        self._cycles: dict[int, set[int]] = {}
        self._positions: dict[int, list[int]] = {}
        for position, (test_id, cycle) in enumerate(rows):
            if test_id is None:
                continue
            self._positions.setdefault(test_id, []).append(position)
            if cycle is not None:
                self._owners.setdefault(cycle, set()).add(test_id)
                self._cycles.setdefault(test_id, set()).add(cycle)

    def __bool__(self) -> bool:
        return bool(self.rows)

    @property
    def test_ids(self) -> set[int]:
        return set(self._positions)

    @property
    def owned_cycles(self) -> set[int]:
        """Cycles that at least one real test id has a row for."""

        return set(self._owners)

    def owners(self, cycle: int) -> set[int]:
        """Test ids with a row for ``cycle``."""

        return self._owners.get(cycle, set())

    def cycles_of(self, test_ids: set[int]) -> set[int]:
        return set().union(*(self._cycles.get(test_id, ()) for test_id in test_ids))

    def positions_of(self, test_ids: set[int]) -> list[int]:
        """Row positions of ``test_ids``, in frame order."""

        return sorted(position for test_id in test_ids for position in self._positions.get(test_id, ()))


def _row_keys(frame: Any, test_column: str, cycle_column: str) -> _RowKeys:
    """Keys per row. A value that is not a whole number is ``None``."""

    if frame is None or getattr(frame, "empty", True) or test_column not in frame.columns:
        return _RowKeys()
    tests = [_whole_number(value) for value in frame[test_column]]
    if cycle_column in frame.columns:
        cycles = [_whole_number(value) for value in frame[cycle_column]]
    else:
        cycles = [None] * len(tests)
    return _RowKeys(list(zip(tests, cycles, strict=False)))


def _exclusive_cycles(keys: _RowKeys, test_ids: set[int]) -> set[int]:
    """Cycles whose test ids on this frame all sit inside ``test_ids``."""

    found = set()
    for cycle in keys.cycles_of(test_ids):
        if keys.owners(cycle) <= test_ids:
            found.add(cycle)
    return found


def _uf_add(parent: dict[tuple[str, int], tuple[str, int]], key: tuple[str, int]) -> None:
    parent.setdefault(key, key)


def _uf_find(parent: dict[tuple[str, int], tuple[str, int]], key: tuple[str, int]) -> tuple[str, int]:
    while parent[key] != key:
        parent[key] = parent[parent[key]]
        key = parent[key]
    return key


def _uf_union(parent: dict[tuple[str, int], tuple[str, int]], left: tuple[str, int], right: tuple[str, int]) -> None:
    _uf_add(parent, left)
    _uf_add(parent, right)
    left_root = _uf_find(parent, left)
    right_root = _uf_find(parent, right)
    if left_root != right_root:
        parent[right_root] = left_root


def _union_id_aliases(
    parent: dict[tuple[str, int], tuple[str, int]],
    step_keys: _RowKeys,
    summary_keys: _RowKeys,
) -> None:
    """Link unequal ids when each cycle has one id per frame and the map is one-to-one."""

    cycles = step_keys.owned_cycles & summary_keys.owned_cycles
    pairs: set[tuple[int, int]] = set()
    for cycle in cycles:
        step_owners = step_keys.owners(cycle)
        summary_owners = summary_keys.owners(cycle)
        if len(step_owners) == 1 and len(summary_owners) == 1:
            pairs.add((next(iter(step_owners)), next(iter(summary_owners))))
    step_to_summary: dict[int, set[int]] = {}
    summary_to_step: dict[int, set[int]] = {}
    for step_id, summary_id in pairs:
        step_to_summary.setdefault(step_id, set()).add(summary_id)
        summary_to_step.setdefault(summary_id, set()).add(step_id)
    for step_id, summary_id in pairs:
        one_summary = len(step_to_summary[step_id]) == 1
        one_step = len(summary_to_step[summary_id]) == 1
        if one_summary and one_step:
            _uf_union(parent, ("steps", step_id), ("summary", summary_id))


def _link_test_ids(
    step_keys: _RowKeys,
    summary_keys: _RowKeys,
) -> dict[tuple[str, int], tuple[str, int]]:
    parent: dict[tuple[str, int], tuple[str, int]] = {}
    step_ids = step_keys.test_ids
    summary_ids = summary_keys.test_ids
    for test_id in step_ids:
        _uf_add(parent, ("steps", test_id))
    for test_id in summary_ids:
        _uf_add(parent, ("summary", test_id))
    for test_id in step_ids & summary_ids:
        _uf_union(parent, ("steps", test_id), ("summary", test_id))
    if step_keys and summary_keys:
        _union_id_aliases(parent, step_keys, summary_keys)
    return parent


def _components(
    parent: dict[tuple[str, int], tuple[str, int]],
    step_keys: _RowKeys,
    summary_keys: _RowKeys,
) -> list[dict[str, set[int]]]:
    grouped: dict[tuple[str, int], dict[str, set[int]]] = {}
    for key in parent:
        root = _uf_find(parent, key)
        bucket = grouped.setdefault(root, {"steps": set(), "summary": set()})
        side, test_id = key
        bucket[side].add(test_id)

    def sort_key(bucket: dict[str, set[int]]) -> tuple[int, int]:
        cycles = step_keys.cycles_of(bucket["steps"]) | summary_keys.cycles_of(bucket["summary"])
        first = min(cycles) if cycles else 10**12
        ids = bucket["summary"] or bucket["steps"]
        return (first, min(ids) if ids else 0)

    return sorted(grouped.values(), key=sort_key)


def _positions_for_ids(
    keys: _RowKeys,
    test_ids: set[int],
    other_keys: _RowKeys,
    other_ids: set[int],
    claimed: set[tuple[int | None, int]],
) -> list[int]:
    """Rows of these test ids, leaving out pairs another test already kept."""

    positions: list[int] = []
    for position in keys.positions_of(test_ids):
        test_id, cycle = keys.rows[position]
        if cycle is not None and (test_id, cycle) in claimed:
            continue
        if cycle is None or not other_ids:
            positions.append(position)
            continue
        owners = other_keys.owners(cycle)
        if not owners or owners & other_ids:
            positions.append(position)
    return positions


def _has_real_ids(frame: Any, column: str) -> bool:
    """True when ``column`` holds at least one whole-number test id."""

    if frame is None or getattr(frame, "empty", True) or column not in getattr(frame, "columns", []):
        return False
    return any(_whole_number(value) is not None for value in frame[column])


def _owner_span(keys: _RowKeys, cycles: set[int]) -> set[int]:
    found: set[int] = set()
    for cycle in cycles:
        found |= keys.owners(cycle)
    return found


def _positions_for_cycles(frame: Any, test_column: str, cycle_column: str, cycles: set[int]) -> list[int]:
    """Rows of ``cycles`` when the frame has no real test id, or exactly one."""

    if frame is None or not cycles or cycle_column not in getattr(frame, "columns", []):
        return []
    allowed = set(cycles)
    if _has_real_ids(frame, test_column):
        keys = _row_keys(frame, test_column, cycle_column)
        allowed = {cycle for cycle in cycles if len(keys.owners(cycle)) == 1}
    positions: list[int] = []
    for index, value in enumerate(frame[cycle_column]):
        if _whole_number(value) in allowed:
            positions.append(index)
    return positions


def _claim_pairs(
    frame: Any,
    test_column: str,
    cycle_column: str,
    positions: list[int],
) -> set[tuple[int | None, int]]:
    """``(test_id, cycle)`` for kept rows. A frame with no test id uses ``None``."""

    if frame is None or not positions or cycle_column not in getattr(frame, "columns", []):
        return set()
    cycles = frame[cycle_column].iloc[positions]
    tests = frame[test_column].iloc[positions] if test_column in frame.columns else [None] * len(positions)
    found: set[tuple[int | None, int]] = set()
    for test, value in zip(tests, cycles, strict=False):
        cycle = _whole_number(value)
        if cycle is not None:
            found.add((_whole_number(test), cycle))
    return found


def _without_claimed(
    frame: Any,
    test_column: str,
    cycle_column: str,
    positions: list[int],
    claimed: set[tuple[int | None, int]],
) -> list[int]:
    if frame is None or not claimed:
        return positions
    has_test = test_column in getattr(frame, "columns", [])
    kept: list[int] = []
    for index in positions:
        cycle = _whole_number(frame[cycle_column].iloc[index]) if cycle_column in frame.columns else None
        test_id = _whole_number(frame[test_column].iloc[index]) if has_test else None
        if cycle is not None and (test_id, cycle) in claimed:
            continue
        kept.append(index)
    return kept


def _kept_cycles(frame: Any, cycle_column: str, positions: list[int]) -> set[int]:
    if frame is None or not positions or cycle_column not in getattr(frame, "columns", []):
        return set()
    found = set()
    for value in frame[cycle_column].iloc[positions]:
        number = _whole_number(value)
        if number is not None:
            found.add(number)
    return found


def _take_rows(frame: Any, positions: list[int]) -> Any:
    if frame is None:
        return None
    return frame.iloc[positions]


def _component_test_id(bucket: dict[str, set[int]]) -> int | None:
    if bucket["summary"]:
        return min(bucket["summary"])
    if bucket["steps"]:
        return min(bucket["steps"])
    return None


def _bucket_rows(
    steps: Any,
    summary: Any,
    step_keys: _RowKeys,
    summary_keys: _RowKeys,
    bucket: dict[str, set[int]],
    claimed_steps: set[tuple[int | None, int]],
    claimed_summary: set[tuple[int | None, int]],
) -> tuple[list[int], list[int]]:
    """Row positions for one test. Kept pairs are recorded so they are not copied."""

    summary_cycle = _summary_headers(summary).cycle_index
    summary_test = _summary_headers(summary).test_id
    if bucket["steps"]:
        step_positions = _positions_for_ids(
            step_keys,
            bucket["steps"],
            summary_keys,
            bucket["summary"],
            claimed_steps,
        )
    else:
        fill = _exclusive_cycles(summary_keys, bucket["summary"])
        owned = {cycle for cycle in fill if step_keys.owners(cycle)}
        # Several step tests share this summary id. They keep their own
        # cycles. Cycles with no step rows, or only a missing step id, stay
        # here so the checkup is not dropped.
        if len(_owner_span(step_keys, owned)) > 1:
            fill = fill - owned
        step_positions = _positions_for_cycles(steps, "test_id", "cycle_num", fill)
        step_positions = _without_claimed(steps, "test_id", "cycle_num", step_positions, claimed_steps)
    claimed_steps.update(_claim_pairs(steps, "test_id", "cycle_num", step_positions))
    if bucket["summary"]:
        summary_positions = _positions_for_ids(
            summary_keys,
            bucket["summary"],
            step_keys,
            bucket["steps"],
            claimed_summary,
        )
        if not bucket["steps"] and len(_owner_span(step_keys, owned)) > 1:
            summary_positions = [
                index
                for index in summary_positions
                if _whole_number(summary[summary_cycle].iloc[index]) in fill
            ]
    else:
        fill = _exclusive_cycles(step_keys, bucket["steps"])
        summary_positions = _positions_for_cycles(summary, summary_test, summary_cycle, fill)
        summary_positions = _without_claimed(summary, summary_test, summary_cycle, summary_positions, claimed_summary)
    claimed_summary.update(_claim_pairs(summary, summary_test, summary_cycle, summary_positions))
    return step_positions, summary_positions


def _null_positions(frame: Any, column: str) -> list[int]:
    """Rows whose test id is missing, when the column also has real ids."""

    if not _has_real_ids(frame, column):
        return []
    return [index for index, value in enumerate(frame[column]) if _whole_number(value) is None]


def _iter_tests(steps: Any, summary: Any):
    """Yield ``(test_id, steps, summary)``. One yield when neither frame has a real id.

    The same id on both frames is one test. Different ids are one test when
    each cycle has a single id per frame and those ids pair one-to-one, so
    step id ``0`` still meets summary id ``1``. A summary id does not absorb
    several step tests. A column that is entirely missing is one test. Rows
    with a missing id beside real ids are their own test. A cycle number
    that belongs to two tests is not copied from a frame that has no
    ``test_id``.
    """

    headers = _summary_headers(summary)
    summary_column = headers.test_id
    has_summary = _has_real_ids(summary, summary_column)
    has_steps = _has_real_ids(steps, "test_id")
    if not has_summary and not has_steps:
        yield None, steps, summary
        return
    step_keys = _row_keys(steps, "test_id", "cycle_num") if has_steps else _RowKeys()
    summary_keys = _row_keys(summary, summary_column, headers.cycle_index) if has_summary else _RowKeys()
    parent = _link_test_ids(step_keys, summary_keys)
    claimed_steps: set[tuple[int | None, int]] = set()
    claimed_summary: set[tuple[int | None, int]] = set()
    prepared = []
    summary_first = sorted(_components(parent, step_keys, summary_keys), key=lambda bucket: not bucket["summary"])
    for bucket in summary_first:
        step_positions, summary_positions = _bucket_rows(
            steps,
            summary,
            step_keys,
            summary_keys,
            bucket,
            claimed_steps,
            claimed_summary,
        )
        if not step_positions and not summary_positions:
            continue
        cycles = _kept_cycles(steps, "cycle_num", step_positions)
        cycles |= _kept_cycles(summary, headers.cycle_index, summary_positions)
        test_id = _component_test_id(bucket)
        sort_id = test_id if test_id is not None else 10**9
        first = min(cycles) if cycles else 10**12
        prepared.append((first, sort_id, test_id, step_positions, summary_positions))
    step_nulls = _null_positions(steps, "test_id")
    summary_nulls = _null_positions(summary, summary_column)
    if step_nulls or summary_nulls:
        null_cycles = _kept_cycles(steps, "cycle_num", step_nulls)
        null_cycles |= _kept_cycles(summary, headers.cycle_index, summary_nulls)
        if not has_summary:
            summary_nulls = _positions_for_cycles(summary, summary_column, headers.cycle_index, null_cycles)
        if not has_steps:
            step_nulls = _positions_for_cycles(steps, "test_id", "cycle_num", null_cycles)
        first = min(null_cycles) if null_cycles else 10**12
        prepared.append((first, 10**9, None, step_nulls, summary_nulls))
    prepared.sort(key=lambda item: (item[0], item[1]))
    for _first, _sort_id, test_id, step_positions, summary_positions in prepared:
        yield test_id, _take_rows(steps, step_positions), _take_rows(summary, summary_positions)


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
    summary's first-step rate. Predicates run per test. The same id on both
    frames is one test; different ids still pair when each cycle has one id
    per frame and that map is one-to-one. A cycle number shared by two tests
    is not read from a frame that lacks ``test_id``, so one test's peak or
    setpoint cannot accept or reject the other. Temperature and bands are
    inclusive summary setpoints. A missing predicate column raises
    ``KeyError``. No step ``c_rate``, or a column that is all missing, warns
    and that predicate matches nothing.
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
    for previous, current in zip(cycles, cycles[1:], strict=False):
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


def _warn_missing_rates(steps: Any, specs: list[tuple[RptRole, _MatchSpec]], label: str) -> None:
    """Warn once per role whose requested directions have no finite step rate.

    A missing ``c_rate`` column is one warning for the whole table. A later
    role is not skipped because an earlier role found a finite rate.
    """

    rated = [(role, spec) for role, spec in specs if spec.charge_rate is not None or spec.discharge_rate is not None]
    if not rated:
        return
    if not _steps_have_c_rate(steps):
        _warn(f"RPT rate match on {label} has no step c_rate; that rate matches no cycle.")
        return
    for role, spec in rated:
        directions = []
        if spec.charge_rate is not None:
            directions.append("charge")
        if spec.discharge_rate is not None:
            directions.append("discharge")
        if any(_direction_has_finite_rate(steps, direction) for direction in directions):
            continue
        _warn(
            f"RPT rate match on {label} has no finite step c_rate "
            f"for role {role.name!r}; that rate matches no cycle."
        )


def _blocks_for(cell: Any, recipe: ReferencePerformanceTest) -> list[_BlockMatch]:
    label = _cell_label(cell)
    steps, summary = _cell_frames(cell)
    specs = [(role, _role_spec(recipe, role)) for role in recipe.roles]
    # Raise or warn once on the whole cell. Matching below is per test,
    # so this pass only looks for a missing column or a dead rate table.
    _warn_missing_rates(steps, specs, label)
    columns_checked: set[str] = set()
    temperature_column = _summary_headers(summary).temperature_mean
    for _role, spec in specs:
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
    matches: list[_BlockMatch] = []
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
            members: dict[str, frozenset[int]] = {}
            for role in recipe.roles:
                hits = [cycle for cycle in run if cycle in role_cycles[role.name]]
                if hits:
                    members[role.name] = frozenset(hits)
                    chosen[role.name] = hits[-1]
            block_id += 1
            matches.append(
                _BlockMatch(
                    RptBlock(
                        block_id=block_id,
                        test_id=test_id,
                        cycles=tuple(run),
                        roles=chosen,
                        rpt_name=recipe.name,
                        rpt_version=recipe.version,
                    ),
                    members,
                    recipe,
                )
            )
    if not matches:
        _warn(f"RPT {recipe.name!r} matched no blocks on {_cell_label(cell)}.")
    return matches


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

    return [item.block for item in _matched_blocks(cell, rpt)]


def _matched_blocks(
    cell: Any,
    rpt: Any,
    recipes: Sequence[ReferencePerformanceTest] | None = None,
) -> list[_BlockMatch]:
    if recipes is None:
        recipes = _as_recipes(rpt)
    if not recipes:
        _warn(f"RPT matched no blocks on {_cell_label(cell)}.")
        return []
    matches: list[_BlockMatch] = []
    for recipe in recipes:
        matches.extend(_blocks_for(cell, recipe))
    return matches


def _curve_cycles(cell: Any, rpt: Any) -> list[int]:
    """Sorted cycles from roles with ``curves=True``.

    A recipe whose roles all leave ``curves`` unset raises ``ValueError``.
    An empty match is an empty list; ``_matched_blocks`` already warned.
    """

    recipes = _as_recipes(rpt)
    if recipes and not any(role.curves for recipe in recipes for role in recipe.roles):
        raise ValueError("RPT has no role with curves=True; set curves on a role or pass cycles to get_cap")
    found: list[int] = []
    matches = _matched_blocks(cell, rpt, recipes)
    for match in matches:
        for role in match.recipe.roles:
            if role.curves and role.name in match.block.roles:
                found.append(match.block.roles[role.name])
    cycles = sorted(set(found))
    if matches and not cycles:
        _warn(f"RPT matched no voltage curves on {_cell_label(cell)}.")
    return cycles


def _summary_frame(cell: Any) -> pd.DataFrame:
    _steps, summary = _cell_frames(cell)
    if summary is None:
        return pd.DataFrame()
    return summary


def _rows_for_member(frame: pd.DataFrame, cycle: int, test_id: int | None) -> pd.DataFrame:
    """Summary rows for one member cycle.

    A ``test_id`` column with no whole-number id is ignored, matching the
    block builder: the block may still carry the step-table id.
    """

    headers = _summary_headers(frame)
    cycles = frame[headers.cycle_index].map(_whole_number)
    mask = cycles == cycle
    test_column = headers.test_id
    if _has_real_ids(frame, test_column):
        ids = frame[test_column].map(_whole_number)
        if test_id is None:
            mask = mask & ids.isna()
        else:
            mask = mask & (ids == test_id)
    return frame.loc[mask]


def _empty_labelled(frame: pd.DataFrame) -> pd.DataFrame:
    labelled = frame.iloc[0:0].copy()
    for name in ("rpt_name", "rpt_version", "rpt_block", "rpt_role"):
        labelled[name] = pd.Series(dtype="object")
    return labelled


def _cycle_summary(cell: Any, *, cycles: Any = None, rpt: Any = None) -> pd.DataFrame:
    """Summary rows for ``cycles`` or for every member cycle of ``rpt``.

    ``rpt_role`` joins every role that matched that cycle, in definition
    order, with ``+``. One row per summary row, not one row per role.
    """

    if cycles is not None and rpt is not None:
        raise ValueError("get_cycle_summary received both cycles and rpt; pass one of them")
    summary = _summary_frame(cell)
    if rpt is None:
        if cycles is None:
            return summary.copy()
        from cellpy.filters.cycles import filter_cycles

        return filter_cycles(summary, cycles=cycles, column=_summary_headers(summary).cycle_index)
    matches = _matched_blocks(cell, rpt)
    headers = _summary_headers(summary)
    if not matches:
        return _empty_labelled(summary)
    if headers.cycle_index not in summary.columns:
        raise KeyError(f"summary has no {headers.cycle_index!r} column")
    from cellpy.filters.cycles import filter_cycles

    wanted = sorted({cycle for match in matches for cycle in match.block.cycles})
    narrowed = filter_cycles(summary, cycles=wanted, column=headers.cycle_index)
    pieces: list[pd.DataFrame] = []
    for match in matches:
        block = match.block
        for cycle in block.cycles:
            names = [role.name for role in match.recipe.roles if cycle in match.members.get(role.name, ())]
            part = _rows_for_member(narrowed, cycle, block.test_id)
            if part.empty:
                continue
            part = part.copy()
            part["rpt_name"] = block.rpt_name
            part["rpt_version"] = block.rpt_version
            part["rpt_block"] = block.block_id
            part["rpt_role"] = "+".join(names)
            pieces.append(part)
    if not pieces:
        return _empty_labelled(narrowed)
    return pd.concat(pieces, ignore_index=True)


def _value_columns(recipes: Sequence[ReferencePerformanceTest]) -> list[str]:
    columns: list[str] = []
    seen: set[str] = set()
    for recipe in recipes:
        for role in recipe.roles:
            cycle_column = f"cycle_{role.name}"
            if cycle_column not in seen:
                columns.append(cycle_column)
                seen.add(cycle_column)
            for variable in role.variables:
                name = f"{role.name}__{variable}"
                if name not in seen:
                    columns.append(name)
                    seen.add(name)
    return columns


def _summary_source(summary: pd.DataFrame, cycle: int, test_id: int | None) -> pd.Series | None:
    headers = _summary_headers(summary)
    if summary.empty or headers.cycle_index not in summary.columns:
        return None
    picked = _rows_for_member(summary, cycle, test_id)
    if picked.empty:
        return None
    return picked.iloc[-1]


def rpt_values(
    cell: Any,
    rpt: str | ReferencePerformanceTest | Sequence[str | ReferencePerformanceTest],
) -> pd.DataFrame:
    """One row per RPT block.

    ``cycle_<role>`` is the last matching cycle of that role, or missing
    when an optional role did not hit. ``<role>__<variable>`` is the summary
    value on that cycle. A missing summary column is missing values and one
    warning for that column. Capacities are still filled when IR was never
    calculated. ``test_id`` is included when the summary has that column.
    """

    recipes = _as_recipes(rpt)
    _steps, summary = _cell_frames(cell)
    if summary is None:
        summary = pd.DataFrame()
    headers = _summary_headers(summary)
    include_test_id = headers.test_id in summary.columns
    columns = ["rpt_name", "rpt_version", "rpt_block"]
    if include_test_id:
        columns.append("test_id")
    columns.extend(["cycle_start", "cycle_end"])
    columns.extend(_value_columns(recipes))
    matches = _matched_blocks(cell, rpt, recipes)
    missing: list[str] = []
    seen_missing: set[str] = set()
    for match in matches:
        for role in match.recipe.roles:
            if role.name not in match.block.roles:
                continue
            for variable in role.variables:
                if variable not in summary.columns and variable not in seen_missing:
                    seen_missing.add(variable)
                    missing.append(variable)
    for variable in missing:
        _warn(f"RPT value column {variable!r} is missing on {_cell_label(cell)}; that value is missing.")
    rows: list[dict[str, Any]] = []
    for match in matches:
        block = match.block
        row: dict[str, Any] = {
            "rpt_name": block.rpt_name,
            "rpt_version": block.rpt_version,
            "rpt_block": block.block_id,
            "cycle_start": min(block.cycles) if block.cycles else pd.NA,
            "cycle_end": max(block.cycles) if block.cycles else pd.NA,
        }
        if include_test_id:
            row["test_id"] = block.test_id
        for column in columns:
            row.setdefault(column, float("nan"))
        for role in match.recipe.roles:
            chosen = block.roles.get(role.name)
            row[f"cycle_{role.name}"] = float("nan") if chosen is None else chosen
            source = None if chosen is None else _summary_source(summary, chosen, block.test_id)
            for variable in role.variables:
                if source is None or variable not in summary.columns:
                    row[f"{role.name}__{variable}"] = float("nan")
                else:
                    row[f"{role.name}__{variable}"] = source[variable]
        rows.append(row)
    return pd.DataFrame(rows, columns=columns)


def _summary_lines(summary: pd.DataFrame):
    """One frame per test, in id order. A missing id column is one frame.

    Rows with a missing id beside real ids are their own line. ``==`` does
    not match a missing id, so that group is selected with ``isna``.
    """

    headers = _summary_headers(summary)
    test_column = headers.test_id
    if not _has_real_ids(summary, test_column):
        yield summary
        return
    # Series.map skips missing values, and a float series turns None into
    # NaN. ``==`` never selects that row. Keep real Nones in an object series.
    ids = pd.Series(
        [_whole_number(value) for value in summary[test_column]],
        index=summary.index,
        dtype=object,
    )
    ordered = sorted(set(ids), key=lambda value: (value is None, value if value is not None else 0))
    for test_id in ordered:
        if test_id is None:
            chosen = pd.Series([value is None for value in ids], index=ids.index)
        else:
            chosen = ids == test_id
        yield summary.loc[chosen]


def _block_label(block: RptBlock, test_ids: set[int | None]) -> str:
    if len(test_ids) > 1 and block.test_id is not None:
        return f"{block.test_id}.{block.block_id}"
    return str(block.block_id)


def plot_rpt(cell: Any, rpt: Any, *, y: str | None = None, ax: Any = None) -> Any:
    """Mark matched RPT cycles on capacity versus cycle.

    With no ``ax``, draws the summary capacity line and the marks. Pass
    ``ax`` to mark a summary figure that already exists; that line is left
    as the caller drew it. ``y`` selects the summary column (default
    discharge capacity). Each member cycle is marked. The annotation is
    the block id, or ``test.block`` when more than one test is on the
    figure. An empty match warns and, when this function created the
    axes, still draws the capacity line.

    Matplotlib is imported here. Install ``cellpy[plotting-mpl]`` when it
    is missing. This does not draw raw voltage curves.
    """

    summary = _summary_frame(cell)
    headers = _summary_headers(summary)
    y_column = headers.discharge_capacity if y is None else y
    cycle_column = headers.cycle_index
    if cycle_column not in summary.columns:
        raise KeyError(f"summary has no {cycle_column!r} column")
    if y_column not in summary.columns:
        raise KeyError(f"summary has no {y_column!r} column")
    from cellpy.plotting.backends.mpl import require_matplotlib

    require_matplotlib("plot_rpt")
    import matplotlib.pyplot as plt

    matches = _matched_blocks(cell, rpt)
    created = ax is None
    if created:
        _figure, ax = plt.subplots()
    marked_x: list[int] = []
    marked_y: list[Any] = []
    labels: list[tuple[int, Any, str]] = []
    test_ids = {match.block.test_id for match in matches}
    if created:
        for frame in _summary_lines(summary):
            ordered = frame.sort_values(cycle_column)
            ax.plot(ordered[cycle_column], ordered[y_column], color="0.45", marker="o", linestyle="-")
        ax.set_xlabel(cycle_column)
        ax.set_ylabel(y_column)
        names: list[str] = []
        for match in matches:
            if match.block.rpt_name not in names:
                names.append(match.block.rpt_name)
        if names:
            ax.set_title(", ".join(names))
    for match in matches:
        block = match.block
        xs: list[int] = []
        ys: list[Any] = []
        for cycle in block.cycles:
            rows = _rows_for_member(summary, cycle, block.test_id)
            if rows.empty:
                continue
            xs.append(cycle)
            ys.append(rows.iloc[-1][y_column])
        if not xs:
            continue
        marked_x.extend(xs)
        marked_y.extend(ys)
        labels.append((xs[-1], ys[-1], _block_label(block, test_ids)))
    if marked_x:
        ax.scatter(marked_x, marked_y, zorder=3, label="RPT", color="tab:orange")
        for x_value, y_value, text in labels:
            ax.annotate(text, (x_value, y_value), textcoords="offset points", xytext=(4, 4))
        if created:
            ax.legend()
    return ax.figure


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
    "plot_rpt",
    "resolve_rpt",
    "rpt_values",
]
