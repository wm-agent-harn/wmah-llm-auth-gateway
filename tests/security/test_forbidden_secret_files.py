from __future__ import annotations

import inspect
from pathlib import Path

from llm_auth_gateway import config as config_module


FORBIDDEN_NAMES = {".env", "id_rsa", "credentials.json"}


def test_no_forbidden_secret_files_created_or_required() -> None:
    root = Path(__file__).resolve().parents[2]
    forbidden_paths = []
    for path in root.rglob("*"):
        if ".git" in path.parts or ".venv" in path.parts:
            continue
        if path.name in FORBIDDEN_NAMES or path.suffix == ".key":
            forbidden_paths.append(path.relative_to(root))

    assert forbidden_paths == []


def test_settings_disable_dotenv_and_file_secret_loading() -> None:
    source = inspect.getsource(config_module)
    assert "env_file=None" in source
    assert "_env_file=None" in source
    assert "secrets_dir" not in source
