from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = ROOT.parents[1]



def test_lag_docs_keep_runtime_vault_external_boundary() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    secret_boundary = (ROOT / "docs/operations/secret-boundary-and-e2e.md").read_text(encoding="utf-8")
    native_deployment = (REPO_ROOT / "docs/operations/native-deployment.md").read_text(encoding="utf-8")
    data_readme = (REPO_ROOT / "data/README.md").read_text(encoding="utf-8")

    assert "external bootstrap only" in readme
    assert "wm-secret" in readme and "wm-secret-run" in readme
    assert "LAG는 `/runtime-vault/*` route family" in readme

    assert "Phase 1 runtime-vault owner는 `infra/runtime-vault/`" in secret_boundary
    assert "external bootstrap consumer" in secret_boundary
    assert "wm-secret-run -- <gateway command>" in secret_boundary

    assert "Shared runtime-vault bootstrap utility (`infra/runtime-vault`)" in native_deployment
    assert "dedicated ACL user" in native_deployment
    assert "`runtime_vault` namespace" in native_deployment
    assert "Shared runtime-vault trust matrix" in native_deployment

    assert "wm-secret-run -- <batch command>" in data_readme
    assert "env-only consumer" in data_readme
