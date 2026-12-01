# Issue #1222 — status

- [x] Done

Branch: `1222-uri-map-for-source-files`. Design recorded in
[metadata-sources.md](../04-designs-and-guides/metadata-sources.md)
("Stored URIs → local paths").

## What's done

- `cellpy.readers.metadata_sources.uri_map` (exported from the package):
  `URI_MAP_ENV = "CELLPY_URI_MAP"`, `parse_uri_map(text)`,
  `configured_uri_map()` (env wins over `config.paths.uri_map`),
  `local_path(uri, uri_map=None)`.
- New setting `paths.uri_map: str = ""` in `cellpy.config.models.PathsConfig`
  and legacy `prms.PathsClass`; `docs/reference/configuration.md` regenerated;
  inventory parity row in `tests/prms_support.py`.
- `_resolve_from_source` (`cellpy.get(source=...)`) and
  `batch.source.pages_from_records` open the mapped names; `ExternalLink.files`
  / `file_refs` keep the stored URIs. `_uri_is_path` also compares the mapped
  path, so the #1124 `update()` stat hint still matches.
- Tests: `tests/test_uri_map.py` (32; 8 essential rows in the test registry).
- Bugbot (PR #1232): containment compares normalized path segments instead
  of a `normpath` string prefix, so mapped roots `/` and `.` work.
- Security review (PR #1232): `local_path` refuses `..` segments after
  percent-decoding (plain, `%2e%2e`, double-encoded, backslash) and checks
  the normalized result stays under the mapped root.
- CI "benchmark compare (ubuntu / uv)" failure on e30e68b7: `apt-get install
  mdbtools` timed out against the Ubuntu mirror before any cellpy code ran
  (network flake; the other PR's run minutes later passed).
- Docs: `docs/guides/metadata_sources.md` ("Files on a lab share"),
  `docs/agents/index.md`, `AGENTS.md`. Changelog via commit trailers.

## Verification

- `uv run pytest -m essential`: 1020 passed, 77 skipped (with `mdbtools` and
  `unixodbc` from conda-forge on this VM; the Ubuntu mirror was unreachable).
- Related suites (metadata sources, source file hints, batch from_source,
  batch live, cell update, live poll, config, CLI): 181 passed.
- Pre-existing, unrelated: running `tests/test_prms.py` before any
  metadata-source test file leaves `config.instruments.tester = None` and the
  later `cellpy.get` calls fail with `ValueError: None` (same on master).

## Follow-ups (not in scope)

- cellpy-connectors can replace `parse_path_map` / `local_path` in
  `batbase_results.py` with `cellpy.readers.metadata_sources.local_path`.
- Suffix-based loader pick for unambiguous raw suffixes (`.ndax`, `.mpr`) —
  "Related" note in the issue.
