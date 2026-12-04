# Issue #687 — SSH-config Host aliases

Source: https://github.com/jepegit/cellpy/issues/687

## Summary

After switching `OtherPath` from the Fabric implementation to `UPath` +
fsspec/Paramiko, `scp://<Host-alias>/...` no longer resolves. The URL host is
used as a DNS name. `HostName`, `User`, and `IdentityFile` from `~/.ssh/config`
are ignored unless the user puts the real hostname in the URI and sets
`CELLPY_KEY_FILENAME`.

## Acceptance

- `scp://<ssh-config-Host>/...` resolves `HostName`, and `User` / `IdentityFile`
  / `Port` when the URI and credential env vars do not set them, **or**
- the alias is explicitly unsupported, with docs and a clear error.
- A regression test or `check_connection` covers the short-name case.
- Docs match the behaviour.

Stage 5 item R1. In 2.2.0 (this-project.md, "How to continue", 2026-12-04).
