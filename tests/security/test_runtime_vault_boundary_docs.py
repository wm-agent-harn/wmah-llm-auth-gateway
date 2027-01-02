from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]



def test_lag_docs_keep_runtime_vault_external_boundary() -> None:
    configuration = (ROOT / "docs/configuration.md").read_text(encoding="utf-8")
    secret_boundary = (ROOT / "docs/operations/secret-boundary-and-e2e.md").read_text(encoding="utf-8")

    assert "external bootstrap only" in configuration
    assert "wmah-secret" in configuration and "wmah-secret-run" in configuration
    assert "LAG는 `/runtime-vault/*` route family" in configuration
    assert "https://github.com/wm-agent-harn/wmah-key-vault" in configuration

    assert "runtime-vault owner는 [`wmah-key-vault`]" in secret_boundary
    assert "external bootstrap consumer" in secret_boundary
    assert "wmah-secret-run -- <gateway command>" in secret_boundary
    assert "`runtime_vault` namespace" in secret_boundary
    assert "WM_RUNTIME_VAULT_RUNNER_PROVENANCE" in secret_boundary
    assert "ACL WHOAMI" in secret_boundary
