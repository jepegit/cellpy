# Issue #1222 — plan

Branch: `1222-uri-map-for-source-files`. Repo: `jepegit/cellpy`.

## Goal

Stored `FileRef.uri`s such as `smb://lab-share/pec/T1.csv` open on any
machine through a per-machine prefix map; provenance keeps the stored URI.

## Steps

1. `metadata_sources/uri_map.py`: `parse_uri_map`, `configured_uri_map`
   (`CELLPY_URI_MAP` env, else `config.paths.uri_map`), `local_path`.
2. `paths.uri_map: str = ""` in `PathsConfig` and legacy `PathsClass`;
   regenerate the configuration reference.
3. Apply `local_path` in `_resolve_from_source` and `pages_from_records`;
   keep stored URIs in `used` / links. `_uri_is_path` also tries the mapped
   path (update() hint lookup).
4. Tests in `tests/test_uri_map.py`; docs (guide, agents index, AGENTS.md,
   HISTORY).

## Choices for the maintainer

- Setting names: `CELLPY_URI_MAP` (from the issue) and `paths.uri_map`.
- Prefixes match whole path segments only (stricter than connectors'
  plain `startswith`).
- Unmapped `smb://` etc. fail fast with a `ValueError` naming the setting,
  in both the cell and the batch path.
