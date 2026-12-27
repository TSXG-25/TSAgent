"""Real Git transport between temporary repositories, with a local SSH stand-in."""

import os
from pathlib import Path
import subprocess

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/mini_git.sh"


def git(repo, *args):
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


def commit(repo, text):
    (repo / "app.txt").write_text(text)
    git(repo, "add", "app.txt")
    git(repo, "-c", "user.name=Test", "-c", "user.email=test@localhost", "commit", "-qm", text)
    return git(repo, "rev-parse", "HEAD")


def sync(action, local, *name, success=True):
    result = subprocess.run([SCRIPT, action, local, *name], capture_output=True, text=True)
    output = result.stdout + result.stderr
    assert (result.returncode == 0) == success, output
    return output


@pytest.fixture
def repos(tmp_path, monkeypatch):
    tmp_path = tmp_path.resolve()
    local = tmp_path / "mac" / "demo"
    mini = tmp_path / "mini"
    local.mkdir(parents=True)
    mini.mkdir()
    ssh = tmp_path / "ssh"
    ssh.write_text("""#!/bin/bash
set -eu
while [ "$#" -gt 0 ] && [ "$1" != "${TSAGENT_MINI_SSH_HOST:-aelia-mini}" ]; do shift; done
test "$#" -gt 0
shift
export HOME="$FAKE_MINI_HOME"
cd "$HOME"
if [ "$#" -eq 0 ]; then exec bash; fi
exec bash -c "$*"
""")
    ssh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(local.parent))
    monkeypatch.setenv("FAKE_MINI_HOME", str(mini))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_SSH_COMMAND", "ssh")
    monkeypatch.setenv("GIT_SSH_VARIANT", "ssh")
    monkeypatch.delenv("TSAGENT_MINI_SSH_HOST", raising=False)
    monkeypatch.delenv("TSAGENT_MINI_PROJECTS_DIR", raising=False)
    git(local, "init", "-q", "-b", "main")
    commit(local, "baseline")
    return local, mini / "Projects" / local.name


def test_push_commits_only_and_fast_forwards(repos):
    local, remote = repos
    (local / "app.txt").write_text("unsaved")
    output = sync("push", local)
    assert "仅同步已提交内容，未提交改动留在本地" in output
    assert str(remote) in output
    assert (local / "app.txt").read_text() == "unsaved"
    assert (remote / "app.txt").read_text() == "baseline"
    assert git(remote, "rev-parse", "HEAD") == git(local, "rev-parse", "HEAD")
    updated = commit(local, "update")
    sync("push", local)
    assert git(remote, "rev-parse", "refs/remotes/mac/main") == updated
    assert git(remote, "rev-parse", "HEAD") == updated
    assert (remote / "app.txt").read_text() == "update"


def test_push_new_branch_with_custom_root_and_name(repos, tmp_path, monkeypatch):
    local, _ = repos
    root = tmp_path / "Mini Projects"
    monkeypatch.setenv("TSAGENT_MINI_PROJECTS_DIR", str(root))
    monkeypatch.setenv("TSAGENT_MINI_SSH_HOST", "test-mini")
    sync("push", local, "demo-2")
    git(local, "switch", "-qc", "feature/demo")
    tip = commit(local, "feature")
    sync("push", local, "demo-2")
    remote = root / "demo-2"
    assert git(remote, "branch", "--show-current") == "feature/demo"
    assert git(remote, "rev-parse", "HEAD") == tip
    assert git(remote, "show", "main:app.txt") == "baseline"


@pytest.mark.parametrize("path", ["app.txt", "untracked.txt"])
def test_push_preserves_dirty_mini(repos, path):
    local, remote = repos
    sync("push", local)
    (remote / path).write_text("keep me")
    old_refs = git(remote, "show-ref")
    commit(local, "local change")
    sync("push", local, success=False)
    assert git(remote, "show-ref") == old_refs
    assert (remote / path).read_text() == "keep me"


def test_fast_forward_does_not_overwrite_an_ignored_mini_file(repos):
    local, remote = repos
    sync("push", local)
    (remote / ".git/info/exclude").write_text("private.txt\n")
    (remote / "private.txt").write_text("local to Mini")
    (local / "private.txt").write_text("incoming")
    git(local, "add", "private.txt")
    commit(local, "new file")
    sync("push", local, success=False)
    assert (remote / "private.txt").read_text() == "local to Mini"
    assert git(remote, "log", "-1", "--format=%s") == "baseline"


@pytest.mark.parametrize("current", ["main", "other"])
def test_push_rejects_divergent_target_even_on_other_branch(repos, current):
    local, remote = repos
    sync("push", local)
    tip = commit(remote, "mini change")
    if current != "main":
        git(remote, "switch", "-qc", current, "HEAD~1")
    commit(local, "local change")
    assert "pull" in sync("push", local, success=False)
    assert git(remote, "rev-parse", "main") == tip
    assert git(remote, "branch", "--show-current") == current


def test_status_is_read_only_and_pull_fetches_candidates_without_checkout(repos):
    local, remote = repos
    sync("push", local)
    git(remote, "switch", "-qc", "item/42/v2")
    candidate = commit(remote, "candidate fix")
    (local / "app.txt").write_text("my edits")
    git(local, "add", "app.txt")
    (local / "app.txt").write_text("later edits")
    (local / "notes").write_text("private")
    before = git(local, "show-ref"), git(remote, "show-ref")
    status = sync("status", local)
    assert "main" in status and "item/42/v2" in status and candidate[:7] in status
    assert (git(local, "show-ref"), git(remote, "show-ref")) == before
    report = sync("pull", local)
    assert "mini/item/42/v2" in report and "candidate fix" in report and candidate[:7] in report
    assert git(local, "rev-parse", "refs/remotes/mini/item/42/v2") == candidate
    assert git(local, "rev-parse", "refs/remotes/mini/main") == git(remote, "rev-parse", "main")
    assert git(local, "branch", "--show-current") == "main"
    assert git(local, "show", "HEAD:app.txt") == "baseline"
    assert git(local, "show", ":app.txt") == "my edits"
    assert (local / "app.txt").read_text() == "later edits"
    assert (local / "notes").read_text() == "private"


def test_invalid_names_and_uncommitted_repositories_cannot_create_projects(repos):
    local, remote = repos
    for name in ("../escape", "a..b", "foo/bar", "bad;name", "."):
        sync("push", local, name, success=False)
    empty = local.parent / "empty"
    empty.mkdir()
    sync("push", empty, success=False)
    git(empty, "init", "-q")
    sync("push", empty, success=False)
    assert not remote.parent.exists()
