"""Layered config loading and TOML I/O."""

from __future__ import annotations

import logging
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import platformdirs
# python-dotenv is not a *direct* dependency (#570): pydantic-settings
# declares it as a hard requirement, so it is guaranteed present wherever
# this stack runs. If pydantic-settings ever drops it, this import is the
# signal to re-declare it in pyproject.toml.
from dotenv import dotenv_values

from cellpy.config.models import CellpyConfig, is_instrument_credential_key
from cellpy.config.sources import ProvenanceRegistry, SourceLayer
from cellpy.exceptions import ConfigurationError

logger = logging.getLogger(__name__)

CONFIG_FILENAME = "cellpy.toml"

_LEGACY_SECRET_ENV = {
    "password": "CELLPY_PASSWORD",
    "key_filename": "CELLPY_KEY_FILENAME",
    "host": "CELLPY_HOST",
    "user": "CELLPY_USER",
}


@dataclass
class LoadOptions:
    """Hooks for tests and explicit reload paths."""

    user_config_file: Path | None = None
    project_config_file: Path | None = None
    env_file: Path | None = None
    cwd: Path | None = None
    skip_files: bool = False
    skip_env: bool = False
    legacy_yaml_file: Path | None = None


@dataclass
class LoadResult:
    config: CellpyConfig
    provenance: ProvenanceRegistry = field(default_factory=ProvenanceRegistry)


def user_config_path() -> Path:
    return Path(platformdirs.user_config_dir("cellpy")) / CONFIG_FILENAME


@dataclass(frozen=True)
class ActiveConfigFile:
    """Which user-level config file wins, and what else applies.

    Attributes:
        path: The file ``load_config`` reads for the user layer, or ``None``.
        kind: ``"toml"``, ``"legacy"`` or ``"none"``.
        shadowed_legacy: A legacy ``.conf`` that exists but is outranked by a
            ``cellpy.toml``. ``None`` when nothing is shadowed.
        project_path: A project ``cellpy.toml`` discovered from the cwd (or
            ``LoadOptions.project_config_file``) that ``load_config`` merges
            after the user layer. ``None`` when absent or identical to
            ``path``.
    """

    path: Path | None
    kind: str
    shadowed_legacy: Path | None = None
    project_path: Path | None = None


def active_config_file(options: LoadOptions | None = None) -> ActiveConfigFile:
    """Resolve the user-level config file, ``cellpy.toml`` before legacy YAML.

    ``load_config`` calls this for its own user layer, so anything that reports a
    config location (``cellpy info``, ``cellpy edit config``) can ask here and
    stay in step with what is actually loaded (#851). Also reports a project
    ``cellpy.toml`` when one would be merged (#853).

    Args:
        options: Same hooks ``load_config`` takes; only the file overrides and
            ``skip_files`` are consulted.

    Returns:
        ActiveConfigFile: The winning user file, any shadowed legacy file, and
        any project file that also applies.
    """

    from cellpy.config.legacy import find_legacy_yaml_file

    opts = options or LoadOptions()
    if opts.skip_files:
        return ActiveConfigFile(path=None, kind="none")

    legacy = opts.legacy_yaml_file or find_legacy_yaml_file()
    if legacy is not None and not legacy.is_file():
        legacy = None

    project = opts.project_config_file
    if project is None:
        project = find_project_config_file(opts.cwd)
    if project is not None and not project.is_file():
        project = None

    user_file = opts.user_config_file or user_config_path()
    if user_file.is_file():
        project_path = project if project is not None and project != user_file else None
        return ActiveConfigFile(
            path=user_file,
            kind="toml",
            shadowed_legacy=legacy,
            project_path=project_path,
        )

    if legacy is not None:
        project_path = project if project is not None and project != legacy else None
        return ActiveConfigFile(
            path=legacy, kind="legacy", project_path=project_path
        )

    return ActiveConfigFile(path=None, kind="none", project_path=project)


def find_project_config_file(start: Path | None = None) -> Path | None:
    """Walk up from ``start`` (default cwd) looking for ``cellpy.toml``."""

    current = (start or Path.cwd()).resolve()
    root = current.anchor
    while True:
        candidate = current / CONFIG_FILENAME
        if candidate.is_file():
            return candidate
        if str(current) == root or current.parent == current:
            return None
        current = current.parent


def _read_toml(path: Path) -> dict[str, Any]:
    with path.open("rb") as handle:
        return tomllib.load(handle)


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in overlay.items():
        if value is None:
            continue
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _strip_none_values(payload: dict[str, Any]) -> dict[str, Any]:
    """Drop ``None`` entries (legacy YAML often omits or nulls optional fields)."""

    cleaned: dict[str, Any] = {}
    for key, value in payload.items():
        if value is None:
            continue
        if isinstance(value, dict):
            nested = _strip_none_values(value)
            if nested:
                cleaned[key] = nested
        else:
            cleaned[key] = value
    return cleaned


def _collect_env_overrides(env_file: Path | None) -> dict[str, Any]:
    raw: dict[str, str] = {}
    if env_file and env_file.is_file():
        raw.update({k: v for k, v in dotenv_values(env_file).items() if v is not None})
    elif env_file:
        from cellpy.config.credentials import describe_env_file

        logger.warning(describe_env_file(env_file))
    for key, value in os.environ.items():
        if key.startswith("CELLPY_"):
            raw[key] = value

    config_overlay: dict[str, Any] = {}
    secrets_overlay: dict[str, Any] = {}

    for env_key, value in raw.items():
        if not env_key.startswith("CELLPY_"):
            continue
        if env_key in _LEGACY_SECRET_ENV.values():
            secret_field = next(k for k, v in _LEGACY_SECRET_ENV.items() if v == env_key)
            secrets_overlay[secret_field] = value
            continue
        if env_key == "CELLPY_":
            continue
        body = env_key[len("CELLPY_") :]
        if "__" not in body:
            continue
        section, field_name = body.split("__", 1)
        section_key = section.lower()
        config_overlay.setdefault(section_key, {})
        config_overlay[section_key][_env_field_to_attr(field_name)] = value

    if secrets_overlay:
        config_overlay["secrets"] = secrets_overlay
    return config_overlay


def _env_field_to_attr(name: str) -> str:
    return name.lower()


def _record_layer(registry: ProvenanceRegistry, layer: SourceLayer, payload: dict[str, Any]) -> None:
    if payload:
        registry.record(layer, payload)


def _reject_secrets_from_file(data: dict[str, Any], path: Path) -> None:
    """Refuse a ``[secrets]`` section in a config file (config plan decision 5).

    Secrets are env-only. Silently ignoring the section would be worse than
    failing: the user would believe the credential was configured. Name the
    env vars so the error is also the instruction.
    """
    secrets = data.get("secrets")
    if not secrets:
        return
    fields = ", ".join(sorted(secrets)) if isinstance(secrets, dict) else "secrets"
    env_vars = ", ".join(
        _LEGACY_SECRET_ENV[f] for f in sorted(secrets) if f in _LEGACY_SECRET_ENV
    ) or ", ".join(sorted(_LEGACY_SECRET_ENV.values()))
    raise ConfigurationError(
        f"{path} contains a [secrets] section ({fields}). Credentials are read "
        f"from the environment only — set {env_vars} in your environment or "
        f"your .env file instead, and remove the section from the file."
    )


def _reject_instrument_credentials_from_file(data: dict[str, Any], path: Path) -> None:
    """Refuse credential-ish keys under ``[instruments.*]`` in a TOML file.

    Legacy Arbin ``SQL_PWD`` / ``SQL_UID`` used to ride in on ``extra=\"allow\"``
    and round-trip through ``model_dump_for_file``. Reject them on load the
    same way ``[secrets]`` is rejected — use ``CELLPY_PASSWORD`` / ``CELLPY_USER``.
    """
    instruments = data.get("instruments")
    if not isinstance(instruments, dict):
        return
    found: list[str] = []
    for name, section in instruments.items():
        if not isinstance(section, dict):
            continue
        for key in section:
            if is_instrument_credential_key(key):
                found.append(f"instruments.{name}.{key}")
    if not found:
        return
    raise ConfigurationError(
        f"{path} contains credential keys under [instruments] "
        f"({', '.join(sorted(found))}). Credentials are read from the "
        f"environment only — set CELLPY_PASSWORD / CELLPY_USER (and related "
        f"CELLPY_* vars) instead, and remove those keys from the file."
    )


_LEGACY_CONFIG_WARNED: set[Path] = set()


def _warn_legacy_config_once(path: Path) -> None:
    """Log one warning per process that a legacy ``.cellpy_prms_*.conf`` is in use."""
    from cellpy.config.legacy import is_bundled_default

    if path in _LEGACY_CONFIG_WARNED:
        return
    if is_bundled_default(path):
        # The package's own defaults, read when the user has no config file:
        # there is nothing for the user to migrate.
        return
    _LEGACY_CONFIG_WARNED.add(path)
    logger.warning(
        "Reading legacy config %s; convert it to cellpy.toml with `cellpy setup migrate`.",
        path,
    )


def _drop_legacy_secrets(data: dict[str, Any], path: Path) -> None:
    """Strip credentials from a *legacy YAML* layer, in place, with a warning.

    Unlike a hand-written ``cellpy.toml``, a legacy YAML is a file the user is
    migrating *from* — it may carry the old plain-text ``SQL_PWD``. Refusing to
    load it would strand them, so drop the section and say so.
    """
    secrets = data.pop("secrets", None)
    if secrets:
        logger.warning(
            "%s carries credentials (%s); these are ignored — cellpy 2 reads "
            "them from the environment only (%s). See the configuration docs.",
            path,
            ", ".join(sorted(secrets)) if isinstance(secrets, dict) else "secrets",
            ", ".join(sorted(_LEGACY_SECRET_ENV.values())),
        )
    instruments = data.get("instruments")
    if isinstance(instruments, dict):
        dropped: list[str] = []
        for name, section in instruments.items():
            if not isinstance(section, dict):
                continue
            for key in list(section):
                if is_instrument_credential_key(key):
                    section.pop(key, None)
                    dropped.append(f"instruments.{name}.{key}")
        if dropped:
            logger.warning(
                "%s carries instrument credentials (%s); these are ignored — "
                "cellpy 2 reads them from the environment only (%s).",
                path,
                ", ".join(sorted(dropped)),
                ", ".join(sorted(_LEGACY_SECRET_ENV.values())),
            )


def load_config(
    overrides: dict[str, Any] | None = None,
    options: LoadOptions | None = None,
) -> LoadResult:
    """Build ``CellpyConfig`` from layered sources."""

    opts = options or LoadOptions()
    registry = ProvenanceRegistry()
    base = CellpyConfig().model_dump()

    merged = dict(base)
    _record_layer(registry, SourceLayer.DEFAULT, base)

    user_file_path: Path | None = None
    if not opts.skip_files:
        from cellpy.config.legacy import load_legacy_yaml_dict

        active = active_config_file(opts)
        if active.kind == "toml":
            user_file_path = active.path
            user_data = _read_toml(user_file_path)
            _reject_null_rpt_temperature(user_data)
            _reject_secrets_from_file(user_data, user_file_path)
            _reject_instrument_credentials_from_file(user_data, user_file_path)
            merged = _deep_merge(merged, user_data)
            _record_layer(registry, SourceLayer.USER_FILE, user_data)
        elif active.kind == "legacy":
            _warn_legacy_config_once(active.path)
            legacy_data = load_legacy_yaml_dict(active.path)
            # A legacy YAML may legitimately carry the old plain-text
            # SQL_PWD; drop it with a warning rather than refusing to load
            # a file the user did not write in this format.
            _drop_legacy_secrets(legacy_data, active.path)
            _reject_null_rpt_temperature(legacy_data)
            merged = _deep_merge(merged, legacy_data)
            _record_layer(registry, SourceLayer.USER_FILE, legacy_data)

        project_file = opts.project_config_file
        if project_file is None and not opts.skip_files:
            project_file = find_project_config_file(opts.cwd)
        if (
            project_file
            and project_file.is_file()
            and project_file != user_file_path
        ):
            project_data = _read_toml(project_file)
            _reject_null_rpt_temperature(project_data)
            _reject_secrets_from_file(project_data, project_file)
            _reject_instrument_credentials_from_file(project_data, project_file)
            merged = _deep_merge(merged, project_data)
            _record_layer(registry, SourceLayer.PROJECT_FILE, project_data)

    if not opts.skip_env:
        env_path = opts.env_file
        if env_path is None:
            env_path = Path(merged.get("paths", {}).get("env_file", Path.home() / ".env_cellpy"))
        env_data = _collect_env_overrides(Path(env_path) if env_path else None)
        if env_data:
            merged = _deep_merge(merged, env_data)
            _record_layer(registry, SourceLayer.ENV, env_data)

    if overrides:
        _reject_null_rpt_temperature(overrides)
        merged = _deep_merge(merged, _strip_none_values(overrides))
        _record_layer(registry, SourceLayer.RUNTIME, overrides)

    config = CellpyConfig.model_validate(_strip_none_values(merged))
    return LoadResult(config=config, provenance=registry)


def write_toml(path: Path, data: dict[str, Any]) -> None:
    """Write a nested dict as TOML (stdlib read; minimal writer)."""

    _reject_null_rpt_temperature(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_format_toml(data), encoding="utf-8")


def _reject_null_rpt_temperature(data: Any) -> None:
    """Refuse a recipe whose ``temperature`` is null.

    The config file is TOML, which has no null. Omitting the key would load
    back as the 25 °C default and silently start filtering. ``to_toml`` on
    the recipe object raises the same way. A missing key still means 25 °C.
    """

    if not isinstance(data, dict):
        return
    rpt = data.get("rpt")
    if not isinstance(rpt, dict):
        return
    definitions = rpt.get("definitions")
    if not isinstance(definitions, dict):
        return
    for name, body in definitions.items():
        if isinstance(body, dict) and "temperature" in body and body["temperature"] is None:
            raise ValueError(
                "TOML cannot encode temperature null"
                f" on RPT {name!r}. Use JSON for a recipe that does not filter on temperature."
            )


_BARE_TOML_KEY = re.compile(r"^[A-Za-z0-9_-]+$")


def _toml_key(key: Any) -> str:
    """Quote a key that is not a TOML bare key.

    A dotted name such as ``lab.45`` must stay one key. Unquoted, the header
    ``[rpt.definitions.lab.45]`` is a different table.
    """

    text = str(key)
    if _BARE_TOML_KEY.fullmatch(text):
        return text
    escaped = (
        text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _format_toml(data: dict[str, Any], prefix: str = "") -> str:
    """Render a nested dict as TOML.

    Non-empty dicts become tables at any depth, so ``[rpt.definitions.lab]``
    is kept. A key that is not a bare TOML key is quoted, so ``lab.45`` stays
    one table. An empty dict is an inline ``{}``. ``None`` is omitted (TOML
    has no null). A list of dicts is a list of inline tables.
    """

    scalars: list[str] = []
    tables: list[tuple[str, dict[str, Any]]] = []
    for key, value in data.items():
        if isinstance(value, dict) and value:
            tables.append((key, value))
        elif value is None:
            continue
        else:
            scalars.append(f"{_toml_key(key)} = {_format_toml_value(value)}")
    chunks: list[str] = []
    if prefix:
        body = "\n".join(scalars)
        chunks.append(f"[{prefix}]\n{body}".rstrip())
    elif scalars:
        chunks.append("\n".join(scalars))
    for key, table in tables:
        header = f"{prefix}.{_toml_key(key)}" if prefix else _toml_key(key)
        chunks.append(_format_toml(table, header).strip())
    return "\n\n".join(chunks).strip() + "\n"


def _format_toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, dict):
        if not value:
            return "{}"
        inner = ", ".join(
            f"{_toml_key(key)} = {_format_toml_value(item)}" for key, item in value.items() if item is not None
        )
        return "{" + inner + "}"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        inner = ", ".join(_format_toml_value(item) for item in value)
        return f"[{inner}]"
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'
