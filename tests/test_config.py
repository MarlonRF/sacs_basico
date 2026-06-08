from __future__ import annotations

import os

from sacs_core.config import _load_dotenv


def test_load_dotenv_sets_missing_values(monkeypatch, tmp_path):
    monkeypatch.delenv("SACS_MAP_ENGINE", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("SACS_MAP_ENGINE=maplibre\nEMPTY_VALUE=\n", encoding="utf-8")

    _load_dotenv(env_file)

    assert os.environ["SACS_MAP_ENGINE"] == "maplibre"
    assert "EMPTY_VALUE" not in os.environ


def test_load_dotenv_does_not_override_process_env(monkeypatch, tmp_path):
    monkeypatch.setenv("SACS_MAP_ENGINE", "plotly")
    env_file = tmp_path / ".env"
    env_file.write_text("SACS_MAP_ENGINE=maplibre\n", encoding="utf-8")

    _load_dotenv(env_file)

    assert os.environ["SACS_MAP_ENGINE"] == "plotly"
