import pytest


@pytest.fixture
def codex_quota(tmp_path, monkeypatch):
    snapshot = tmp_path / "quota.json"
    snapshot.write_text('{"sampled_at":"2026-12-26T00:00:00Z","windows":[{"name":"5h","remaining_pct":100}]}')
    monkeypatch.setenv("TSAGENT_CODEX_QUOTA_FILE", str(snapshot))
