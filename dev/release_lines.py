"""Keep cellpy's release lines in step: forward-port check and backport helper.

See ``.issueflows/04-designs-and-guides/release-lines-and-backports.md``.

``master`` carries the next minor (pre-releases and stable); ``vX.Y.x`` branches
carry fixes for released minors. Fixes land on ``master`` first and are
cherry-picked (``git cherry-pick -x``) to the maintenance branch.

``check``
    Every commit on a maintenance branch after its branch point must also be on
    ``master``. A commit counts as forward-ported when

    * all its ``Changelog-Id`` trailers appear in ``master`` commits made
      after the branch point, or
    * it says ``(cherry picked from commit <sha>)`` and ``<sha>`` is on
      ``master``, or
    * it carries a ``Forward-port: not-needed (<reason>)`` trailer.

    Exits 1 and lists the commits that fail. Used as a hard gate in
    ``release.yml`` before any tag on ``master``.

``backport``
    Creates a branch from the maintenance branch and runs ``git cherry-pick -x``.

Examples::

    uv run python dev/release_lines.py check --maintenance origin/v2.3.x
    uv run python dev/release_lines.py check --all-lines
    uv run python dev/release_lines.py backport 1a2b3c4 --to v2.3.x

Standard library only, so it also runs in a bare CI checkout.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

CHANGELOG_ID = re.compile(r"^Changelog-Id:\s*([0-9a-fA-F]+)\s*$", re.MULTILINE)
CHERRY_PICKED = re.compile(r"\(cherry picked from commit ([0-9a-f]{7,40})\)")
NOT_NEEDED = re.compile(r"^Forward-port:\s*not-needed\b", re.MULTILINE | re.IGNORECASE)

# Remote maintenance branches checked by ``--all-lines`` (v2.3.x, v2.4.x, ...).
# v1.x is left out on purpose: it predates this scheme and has diverged.
DEFAULT_LINE_PATTERN = "refs/remotes/origin/v2.*.x"


def git(*args: str, cwd: Path | None = None) -> str:
    """Run git and return stdout (stripped). Raises CalledProcessError on failure."""
    result = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return result.stdout.strip()


@dataclass
class Commit:
    sha: str
    subject: str
    message: str
    changelog_ids: set[str] = field(default_factory=set)
    picked_from: list[str] = field(default_factory=list)
    not_needed: bool = False

    @classmethod
    def from_message(cls, sha: str, message: str) -> "Commit":
        return cls(
            sha=sha,
            subject=message.splitlines()[0] if message else "",
            message=message,
            changelog_ids={m.lower() for m in CHANGELOG_ID.findall(message)},
            picked_from=CHERRY_PICKED.findall(message),
            not_needed=bool(NOT_NEEDED.search(message)),
        )


def read_commits(rev_range: str, cwd: Path | None = None) -> list[Commit]:
    """Non-merge commits in ``rev_range`` (any ``git rev-list`` expression), oldest first."""
    shas = git("rev-list", "--no-merges", "--reverse", rev_range, cwd=cwd).split()
    return [Commit.from_message(sha, git("log", "-1", "--format=%B", sha, cwd=cwd)) for sha in shas]


def is_ancestor(sha: str, ref: str, cwd: Path | None = None) -> bool:
    result = subprocess.run(["git", "merge-base", "--is-ancestor", sha, ref], cwd=cwd, capture_output=True, text=True)
    return result.returncode == 0


def missing_on_main(maintenance: str, main: str, cwd: Path | None = None) -> list[Commit]:
    """Commits on ``maintenance`` (after the branch point) that ``main`` lacks."""
    base = git("merge-base", maintenance, main, cwd=cwd)
    main_ids: set[str] = set()
    for commit in read_commits(f"{base}..{main}", cwd=cwd):
        main_ids |= commit.changelog_ids

    missing = []
    for commit in read_commits(f"{base}..{maintenance}", cwd=cwd):
        if commit.not_needed:
            continue
        if commit.changelog_ids and commit.changelog_ids <= main_ids:
            continue
        if commit.picked_from and all(is_ancestor(sha, main, cwd=cwd) for sha in commit.picked_from):
            continue
        missing.append(commit)
    return missing


def maintenance_lines(pattern: str = DEFAULT_LINE_PATTERN, cwd: Path | None = None) -> list[str]:
    out = git("for-each-ref", "--format=%(refname:short)", pattern, cwd=cwd)
    return [line for line in out.splitlines() if line]


def cmd_check(args: argparse.Namespace) -> int:
    lines = list(args.maintenance or [])
    if args.all_lines:
        lines += maintenance_lines(args.pattern)
    if not lines:
        print("release_lines: no maintenance branch to check; nothing to do.")
        return 0

    failed = False
    for line in lines:
        missing = missing_on_main(line, args.main)
        if not missing:
            print(f"release_lines: {line}: every fix is on {args.main}.")
            continue
        failed = True
        print(f"release_lines: {line}: {len(missing)} commit(s) missing on {args.main}:")
        for commit in missing:
            ids = ", ".join(sorted(commit.changelog_ids)) or "no Changelog-Id"
            print(f"  {commit.sha[:10]}  {commit.subject}  [{ids}]")
    if failed:
        print(
            "\nForward-port each one to master (same Changelog-Id), or add a\n"
            "'Forward-port: not-needed (<reason>)' trailer on the maintenance commit."
        )
    return 1 if failed else 0


def cmd_backport(args: argparse.Namespace) -> int:
    if git("status", "--porcelain"):
        print("release_lines: working tree is not clean; commit or stash first.")
        return 1
    sha = git("rev-parse", "--verify", f"{args.sha}^{{commit}}")
    target = args.to
    branch = args.branch or f"backport-{target}-{sha[:8]}"
    start = f"origin/{target}" if not args.local else target
    git("fetch", "origin", target)
    git("switch", "-c", branch, start)
    result = subprocess.run(["git", "cherry-pick", "-x", sha], capture_output=True, text=True)
    if result.returncode != 0:
        print(result.stdout + result.stderr)
        print(
            f"release_lines: cherry-pick of {sha[:10]} onto {target} stopped on conflicts.\n"
            "Resolve in favour of the maintenance code, then 'git cherry-pick --continue'."
        )
        return 1
    print(f"release_lines: {branch} has {sha[:10]} on top of {target}. Push it and open a PR to {target}.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="list maintenance commits that are missing on master")
    check.add_argument("--maintenance", action="append", help="maintenance ref, e.g. origin/v2.3.x (repeatable)")
    check.add_argument("--all-lines", action="store_true", help="check every branch matching --pattern")
    check.add_argument("--pattern", default=DEFAULT_LINE_PATTERN, help="ref pattern for --all-lines")
    check.add_argument("--main", default="origin/master", help="main line ref (default origin/master)")
    check.set_defaults(func=cmd_check)

    backport = sub.add_parser("backport", help="cherry-pick -x a master commit onto a maintenance branch")
    backport.add_argument("sha", help="commit on master (usually the squash-merge commit)")
    backport.add_argument("--to", required=True, help="maintenance branch, e.g. v2.3.x")
    backport.add_argument("--branch", help="name of the new branch (default backport-<to>-<sha>)")
    backport.add_argument("--local", action="store_true", help="start from the local branch, not origin/<to>")
    backport.set_defaults(func=cmd_backport)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
