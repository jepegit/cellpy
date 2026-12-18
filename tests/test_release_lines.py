"""Tests for dev/release_lines.py (forward-port check between release lines)."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest


def _load_module():
    # dev/ is a scripts directory, not a package: load the file by path.
    script = Path(__file__).resolve().parents[1] / "dev" / "release_lines.py"
    spec = importlib.util.spec_from_file_location("release_lines", script)
    module = importlib.util.module_from_spec(spec)
    sys.modules["release_lines"] = module
    spec.loader.exec_module(module)
    return module


rl = _load_module()


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def _commit(repo: Path, name: str, message: str) -> str:
    (repo / name).write_text(message)
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """master with a v2.3.0 tag, and v2.3.x branched at that tag."""
    _git(tmp_path, "init", "-q", "-b", "master")
    _git(tmp_path, "config", "user.name", "test")
    _git(tmp_path, "config", "user.email", "test@example.invalid")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    _commit(tmp_path, "base.txt", "initial")
    _git(tmp_path, "tag", "v2.3.0")
    _git(tmp_path, "branch", "v2.3.x", "v2.3.0")
    _commit(tmp_path, "feature.txt", "2.4 feature\n\nChangelog-Id: aaaaaaaaaaaa")
    return tmp_path


def _missing(repo: Path) -> list[str]:
    return [c.subject for c in rl.missing_on_main("v2.3.x", "master", cwd=repo)]


def test_cherry_picked_fix_counts_as_forward_ported(repo):
    fix = _commit(repo, "fix.txt", "fix bug\n\nChangelog-Id: bbbbbbbbbbbb")
    _git(repo, "switch", "-q", "v2.3.x")
    _git(repo, "cherry-pick", "-x", fix)
    assert _missing(repo) == []


def test_fix_on_maintenance_only_is_reported(repo):
    _git(repo, "switch", "-q", "v2.3.x")
    _commit(repo, "fix.txt", "fix only on 2.3\n\nChangelog-Id: cccccccccccc")
    assert _missing(repo) == ["fix only on 2.3"]


def test_separate_master_fix_with_same_changelog_id_counts(repo):
    _git(repo, "switch", "-q", "v2.3.x")
    _commit(repo, "fix.txt", "fix on 2.3\n\nChangelog-Id: dddddddddddd")
    _git(repo, "switch", "-q", "master")
    _commit(repo, "fix-master.txt", "same fix, rewritten for master\n\nChangelog-Id: dddddddddddd")
    assert _missing(repo) == []


def test_squash_with_several_ids_covers_a_subset(repo):
    _commit(repo, "squash.txt", "squash\n\nChangelog-Id: 111111111111\n\nChangelog-Id: 222222222222")
    _git(repo, "switch", "-q", "v2.3.x")
    _commit(repo, "fix.txt", "part of it\n\nChangelog-Id: 222222222222")
    assert _missing(repo) == []


def test_not_needed_trailer_is_accepted(repo):
    _git(repo, "switch", "-q", "v2.3.x")
    _commit(repo, "history.txt", "docs(history): record 2.3.1\n\nForward-port: not-needed (release prep)")
    assert _missing(repo) == []


def test_commit_without_trailers_is_reported(repo):
    _git(repo, "switch", "-q", "v2.3.x")
    _commit(repo, "x.txt", "quick fix")
    assert _missing(repo) == ["quick fix"]


def test_cmd_check_exit_codes_and_all_lines(repo, monkeypatch, capsys):
    monkeypatch.chdir(repo)
    args = ["check", "--all-lines", "--pattern", "refs/heads/v2.*.x", "--main", "master"]
    assert rl.main(args) == 0

    _git(repo, "switch", "-q", "v2.3.x")
    _commit(repo, "fix.txt", "unported fix\n\nChangelog-Id: eeeeeeeeeeee")
    assert rl.main(args) == 1
    assert "unported fix" in capsys.readouterr().out


def test_cmd_check_without_lines_is_a_no_op(repo, monkeypatch):
    monkeypatch.chdir(repo)
    assert rl.main(["check", "--all-lines", "--pattern", "refs/heads/nothing-*", "--main", "master"]) == 0


def test_backport_creates_branch_with_cherry_pick(repo, monkeypatch):
    fix = _commit(repo, "fix.txt", "fix bug\n\nChangelog-Id: ffffffffffff")
    monkeypatch.chdir(repo)
    # No remote in the test repo: start from the local maintenance branch.
    monkeypatch.setattr(rl, "git", _no_fetch(rl.git))
    assert rl.main(["backport", fix, "--to", "v2.3.x", "--local", "--branch", "bp"]) == 0
    assert _git(repo, "branch", "--show-current") == "bp"
    assert f"(cherry picked from commit {fix})" in _git(repo, "log", "-1", "--format=%B")


def _no_fetch(real_git):
    def wrapper(*args, **kwargs):
        if args and args[0] == "fetch":
            return ""
        return real_git(*args, **kwargs)

    return wrapper
