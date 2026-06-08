from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from sacs_core.analysis import artifacts


def _write_minimal_artifacts(base: Path) -> None:
    base.mkdir(parents=True)
    pd.DataFrame({"temp_media": [28.0], "obitos_medios": [10.0]}).to_parquet(
        base / artifacts.RAW_BINS
    )
    pd.DataFrame(
        {
            "exposure": [28.0, 29.0],
            "lag": [0, 1],
            "rr": [1.0, 1.1],
            "rr_lo": [0.9, 1.0],
            "rr_hi": [1.1, 1.2],
        }
    ).to_parquet(base / artifacts.RR_SURFACE)
    pd.DataFrame(
        {"exposure": [28.0], "rr": [1.0], "rr_lo": [0.9], "rr_hi": [1.1]}
    ).to_parquet(base / artifacts.RR_CUMULATIVE)
    pd.DataFrame({"lag": [0], "rr": [1.0], "rr_lo": [0.9], "rr_hi": [1.1]}).to_parquet(
        base / artifacts.LAG_AT_EXTREME
    )
    pd.DataFrame({"exposure": [28.0], "rr_fitted": [1.0], "rr_true": [1.0]}).to_parquet(
        base / artifacts.VALIDATION
    )
    (base / artifacts.META).write_text(json.dumps({"mmt": 29.5}), encoding="utf-8")
    (base / artifacts.EXPLORE_SUMMARY).write_text(
        json.dumps({"n_municipios": 1, "sus": {}, "clima": {}}),
        encoding="utf-8",
    )


def test_loaders_return_none_when_analysis_dir_is_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("SACS_ANALYSIS_DIR", str(tmp_path / "missing"))
    artifacts.clear_artifact_cache()

    assert artifacts.artifacts_available() is False
    assert artifacts.load_meta() is None
    assert artifacts.load_explore_summary() is None
    assert artifacts.load_raw_bins() is None
    assert artifacts.load_rr_surface() is None
    assert artifacts.load_rr_cumulative() is None
    assert artifacts.load_lag_at_extreme() is None
    assert artifacts.load_validation() is None


def test_loaders_read_json_and_parquet_artifacts(tmp_path, monkeypatch):
    analysis_dir = tmp_path / "analysis"
    _write_minimal_artifacts(analysis_dir)
    monkeypatch.setenv("SACS_ANALYSIS_DIR", str(analysis_dir))
    artifacts.clear_artifact_cache()

    assert artifacts.artifacts_available() is True
    assert artifacts.load_meta() == {"mmt": 29.5}
    assert artifacts.load_explore_summary()["n_municipios"] == 1
    assert list(artifacts.load_raw_bins().columns) == ["temp_media", "obitos_medios"]
    assert list(artifacts.load_rr_surface().columns) == [
        "exposure",
        "lag",
        "rr",
        "rr_lo",
        "rr_hi",
    ]

