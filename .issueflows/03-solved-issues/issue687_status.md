# Issue #687 — status

- [x] Done

Branch: `687-ssh-config-host-alias`.

## What's done

- `OtherPath` reads `~/.ssh/config` (Paramiko, `Include` inlined) at connect
  time and applies `HostName`, `User`, `Port`, and `IdentityFile`.
- The URI text (`location`, `full_path`) stays the alias.
- `CELLPY_KEY_FILENAME` wins over `IdentityFile`. `CELLPY_PASSWORD` is used
  only when no key is set. A user or port in the URI wins over the config.
- `ProxyJump` and `ProxyCommand` are not applied.
- `check_connection` prints the rewrite, and says so when a short name has
  no `HostName`.
- Tests: `tests/test_otherpath_ssh_config.py` (essential, no network).
- Docs: `docs/guides/remote_paths.md`, migration and configuration notes,
  `docs/agents/index.md`, `AGENTS.md`, `HISTORY.md`.

## Verification

- `uv run pytest tests/test_otherpath_ssh_config.py`: 9 passed.
- `uv run pytest -m essential`: 1123 passed, 77 skipped.
- CI full suite: `test_find_in_raw_file_directory_remote_no_isfile_stat`
  stubbed `_credentials_from_env` without the new `identity_files` argument,
  so the remote dump came back empty. The stub now accepts that argument.

## Remaining

- None in this issue. `ProxyJump` / `ProxyCommand` stay out of scope.
