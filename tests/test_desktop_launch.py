"""Finder launches start without shell profiles. Never use a real SSH host here."""

import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("launcher", ["TSAgent-Local.command", "TSAgent-Mini.command"])
def test_launcher_uses_nvm_and_refuses_interactive_auth(tmp_path, launcher):
    nvm = tmp_path / ".nvm"
    node = nvm / "versions/node/v22.20.0/bin"
    node.mkdir(parents=True)
    (nvm / "nvm.sh").write_text('nvm() { echo "$NVM_DIR/versions/node/v22.20.0/bin/node"; }\n')
    for program in ("node", "codex", "curl"):
        (node / program).symlink_to("/usr/bin/false")
    ssh = node / "ssh"
    ssh.write_text("""#!/bin/bash
echo "$*" > "$HOME/ssh-options"
echo 'Permission denied (publickey)' >&2
exit 255
""")
    ssh.chmod(0o755)
    (tmp_path / "scripts").symlink_to(ROOT / "scripts")
    (tmp_path / "apps/desktop").mkdir(parents=True)
    (tmp_path / ".venv/bin").mkdir(parents=True)
    (tmp_path / ".venv/bin/python").symlink_to("/usr/bin/false")
    (tmp_path / launcher).write_bytes((ROOT / launcher).read_bytes())
    result = subprocess.run(
        ["/bin/bash", "--noprofile", "--norc", launcher, "--check"], cwd=tmp_path,
        env={"HOME": str(tmp_path), "PATH": os.defpath, "TSAGENT_MINI_SSH_HOST": "test.invalid"},
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 255, result.stderr
    options = (tmp_path / "ssh-options").read_text()
    assert "BatchMode=yes" in options and "ConnectTimeout=12" in options
    assert "StrictHostKeyChecking=yes" in options and "ExitOnForwardFailure=yes" in options
    assert "Permission denied" in result.stderr and "ssh-add" in result.stderr
