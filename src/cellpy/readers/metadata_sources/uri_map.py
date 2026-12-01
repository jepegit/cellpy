"""Map the file URIs a metadata source stores to paths this machine can open (#1222).

A lab database records one location per file (``smb://lab-share/pec/T1.csv``),
but the share is ``\\\\server\\share`` on Windows, ``/mnt/share`` on a Linux
worker and ``/Volumes/share`` on a Mac. A prefix map set per machine bridges
that::

    CELLPY_URI_MAP="smb://lab-share/pec=/mnt/pec;smb://lab-share/arbin=/mnt/arbin"

or ``[paths] uri_map = "..."`` in ``cellpy.toml`` (``config.paths.uri_map``).
The environment variable wins.
"""

from __future__ import annotations

import os
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

from cellpy.internals.otherpath import IMPLEMENTED_PROTOCOLS

URI_MAP_ENV = "CELLPY_URI_MAP"

_SEPARATORS = "/\\"


def parse_uri_map(text: str | None) -> list[tuple[str, str]]:
    """``"smb://share/raw=/data/raw;smb://share/x=D:/x"`` → ``(prefix, local)`` pairs.

    Pairs are separated by ``;``, prefix and local folder by the first ``=``.
    Longest prefix first. Empty or ``None`` → no mapping.

    Raises:
        ValueError: an entry without ``=`` or with an empty side.
    """
    pairs = []
    for part in (text or "").split(";"):
        part = part.strip()
        if not part:
            continue
        prefix, sep, local = part.partition("=")
        prefix, local = prefix.strip(), local.strip()
        if not sep or not prefix or not local:
            raise ValueError(f"Bad {URI_MAP_ENV} entry {part!r}; expected 'prefix=/local/folder'")
        pairs.append((prefix, local))
    return sorted(pairs, key=lambda pair: -len(pair[0]))


def configured_uri_map() -> list[tuple[str, str]]:
    """The active map: ``CELLPY_URI_MAP`` if set, else ``config.paths.uri_map``."""
    text = os.environ.get(URI_MAP_ENV)
    if text is None:
        from cellpy.config import get_config

        text = get_config().paths.uri_map
    return parse_uri_map(text)


def _matches(uri: str, prefix: str) -> bool:
    if not uri.startswith(prefix):
        return False
    return len(uri) == len(prefix) or prefix[-1] in _SEPARATORS or uri[len(prefix)] in _SEPARATORS


def _join_inside(root: str, remainder: str, uri: str) -> str:
    """``root`` + the decoded ``remainder``, refusing anything that leaves ``root``.

    A stored URI comes from a shared database, so ``..`` (plain, ``%2e%2e``
    or double-encoded) must not walk out of the mapped folder.
    """
    rest = unquote(remainder).replace("\\", "/").strip("/")
    segments = [seg for seg in rest.split("/") if seg not in ("", ".")]
    if any(".." in (seg, unquote(seg)) for seg in segments):
        raise ValueError(f"Refusing {uri!r}: '..' segments would leave the mapped folder {root!r}")
    if not segments:
        return root
    joined = f"{root.rstrip(_SEPARATORS)}/{'/'.join(segments)}"
    root_parts = _normalized_segments(root)
    if _normalized_segments(joined)[: len(root_parts)] != root_parts:
        raise ValueError(f"Refusing {uri!r}: it maps outside the mapped folder {root!r}")
    return joined


def _normalized_segments(path: str) -> list[str]:
    """Path segments with ``.``/empty dropped and ``..`` folded; ``/`` and ``.`` give ``[]``."""
    parts: list[str] = []
    for seg in path.replace("\\", "/").split("/"):
        if seg in ("", "."):
            continue
        if seg == ".." and parts and parts[-1] != "..":
            parts.pop()
        else:
            parts.append(seg)
    return parts


def local_path(uri, uri_map: list[tuple[str, str]] | None = None) -> str:
    """The name cellpy opens for a stored `FileRef.uri`.

    The longest matching prefix in ``uri_map`` (default: `configured_uri_map`)
    is replaced by its local folder; a prefix matches whole path segments
    only. Unmapped ``file://`` URIs become their path; plain paths and the
    remote schemes cellpy reads (ssh, sftp, scp) pass through unchanged.

    Raises:
        ValueError: a mapped URI with a ``..`` segment (decoded or not),
            which would leave the mapped folder; or an unmapped URI whose
            scheme cellpy cannot open (the message names the setting).
    """
    text = str(uri)
    pairs = configured_uri_map() if uri_map is None else uri_map
    for prefix, local in pairs:
        if _matches(text, prefix):
            return _join_inside(local, text[len(prefix) :], text)
    scheme = urlsplit(text).scheme.lower()
    if scheme == "file":
        return url2pathname(urlsplit(text).path)
    # one letter is a Windows drive (C:/data), not a scheme
    if len(scheme) > 1 and f"{scheme}:" not in IMPLEMENTED_PROTOCOLS:
        readable = ", ".join(p.rstrip(":") for p in IMPLEMENTED_PROTOCOLS)
        raise ValueError(
            f"No local path for {text!r}: cellpy reads {readable} and local paths, not {scheme!r}. "
            f"Map its prefix in {URI_MAP_ENV} or config.paths.uri_map "
            f"(e.g. {URI_MAP_ENV}='{scheme}://server/share=/mnt/share')."
        )
    return text
