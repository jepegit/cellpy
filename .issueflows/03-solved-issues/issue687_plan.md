# Issue #687 — plan

## Goal

Make `scp://` / `sftp://` / `ssh://` short names from `~/.ssh/config` connect
again, without changing the URI text cellpy stores.

## Constraints

- Default for a hostname that is not an alias stays the same: env key, else
  env password, else `UnderDefined`.
- `CELLPY_KEY_FILENAME` wins over `IdentityFile`. `CELLPY_PASSWORD` is used
  only when no key is set. A user or port in the URI wins over SSH config.
- No `ProxyJump` / `ProxyCommand`.
- KISS: one helper next to the existing credential function, no new dependency.

### Prior art

- `cellpy.internals.otherpath._credentials_from_env` — env key/password into
  fsspec storage options. Extend it; do not add a second credential path.
- `cellpy.internals.connections.check_connection` — the diagnostic the issue
  names. Print the rewrite there.
- `cellpy.config.credentials` — session then live env. Unchanged.
- Paramiko `SSHConfig` does not follow `Include`. Inline `Include` before parse.
- Design note: `.issueflows/04-designs-and-guides/otherpath-upath.md`.

## Approach

On each credentialed connect, split the URL authority, look up the host in
`~/.ssh/config`, and build the UPath with the rewritten host/user/port.
Drop the alias `host` stored on the plain UPath so it cannot override the
rewrite. Keep `OtherPath.location` / `full_path` as the caller wrote them.
`check_connection` prints `alias -> resolved` and, for a short name with no
`HostName`, says the name is used as DNS.

## Files to touch

- `src/cellpy/internals/otherpath.py` — lookup, rewrite, identity-file fallback.
- `src/cellpy/internals/connections.py` — diagnostic text.
- `tests/test_otherpath_ssh_config.py` — no network.
- Docs: `docs/guides/remote_paths.md`, migration and configuration notes,
  `docs/agents/index.md`, `AGENTS.md`, `HISTORY.md`.

## Test strategy

`uv run pytest tests/test_otherpath_ssh_config.py` then
`uv run pytest -m essential`.

## Open questions

None. The issue's first acceptance (restore the alias) is the one this plan
implements. The assignment is the go-ahead to build.
