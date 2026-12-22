"""Regression checks for local credentials and generated files."""

import subprocess
from pathlib import Path

import pytest


def test_private_files_stay_local():
    root = Path(__file__).resolve().parents[1]
    if not (root / ".git").exists():
        pytest.skip("Requires a Git checkout")
    private = """
    client.json authorized_user.json token.json .env .env.local .env.production
    private.env .envrc credentials.json service-account.json client_secret_123.json
    token.pickle .config/gcloud/application_default_credentials.json secrets/password.txt
    api_key.txt key.pem key.p12 .streamlit/secrets.toml local.db local.db-wal
    local.sqlite3-shm local.sqlite-journal .venv/bin/python venv/bin/python
    __pycache__/x.pyc .pytest_cache/x .ruff_cache/x logs/app.log app.log.1
    data/raw.json exports/customer.json invoices.csv invoices.xlsx aging.pdf .DS_Store
    """.split()
    visible = ".env.example .env.dev.example AGENTS.md README.md requirements-dev.txt pyproject.toml tests/test_environment.py .gitignore docs/phase-2-google-sheets.md".split()
    ignored = subprocess.check_output(
        ["git", "check-ignore", "--no-index", "--stdin"],
        cwd=root,
        text=True,
        input="\n".join(private + visible) + "\n",
    )
    assert set(ignored.splitlines()) == set(private)
