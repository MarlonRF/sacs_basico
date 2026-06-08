"""Load precomputed DLNM/exploration artifacts for the panel.

The panel runtime intentionally only reads parquet/JSON outputs generated offline.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ANALYSIS_DIR = PROJECT_ROOT / "data" / "analysis"

RAW_BINS = "raw_bins.parquet"
RR_SURFACE = "rr_surface.parquet"
RR_CUMULATIVE = "rr_cumulative.parquet"
LAG_AT_EXTREME = "lag_at_extreme.parquet"
VALIDATION = "validation.parquet"
META = "meta.json"
EXPLORE_SUMMARY = "explore_summary.json"

REQUIRED_FILES = (
    RAW_BINS,
    RR_SURFACE,
    RR_CUMULATIVE,
    LAG_AT_EXTREME,
    VALIDATION,
    META,
    EXPLORE_SUMMARY,
)


def analysis_dir() -> Path:
    configured = os.environ.get("SACS_ANALYSIS_DIR")
    if not configured:
        return DEFAULT_ANALYSIS_DIR
    path = Path(configured).expanduser()
    return path if path.is_absolute() else PROJECT_ROOT / path


def _path(filename: str) -> Path:
    return analysis_dir() / filename


def _load_json(filename: str) -> dict[str, Any] | None:
    path = _path(filename)
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _load_parquet(filename: str) -> pd.DataFrame | None:
    path = _path(filename)
    if not path.exists():
        return None
    return pd.read_parquet(path)


@lru_cache(maxsize=1)
def artifacts_available() -> bool:
    return all(_path(filename).exists() for filename in REQUIRED_FILES)


@lru_cache(maxsize=1)
def load_meta() -> dict[str, Any] | None:
    return _load_json(META)


@lru_cache(maxsize=1)
def load_explore_summary() -> dict[str, Any] | None:
    return _load_json(EXPLORE_SUMMARY)


@lru_cache(maxsize=1)
def load_raw_bins() -> pd.DataFrame | None:
    return _load_parquet(RAW_BINS)


@lru_cache(maxsize=1)
def load_rr_surface() -> pd.DataFrame | None:
    return _load_parquet(RR_SURFACE)


@lru_cache(maxsize=1)
def load_rr_cumulative() -> pd.DataFrame | None:
    return _load_parquet(RR_CUMULATIVE)


@lru_cache(maxsize=1)
def load_lag_at_extreme() -> pd.DataFrame | None:
    return _load_parquet(LAG_AT_EXTREME)


@lru_cache(maxsize=1)
def load_validation() -> pd.DataFrame | None:
    return _load_parquet(VALIDATION)


def clear_artifact_cache() -> None:
    """Clear loader caches; useful when tests change SACS_ANALYSIS_DIR."""
    artifacts_available.cache_clear()
    load_meta.cache_clear()
    load_explore_summary.cache_clear()
    load_raw_bins.cache_clear()
    load_rr_surface.cache_clear()
    load_rr_cumulative.cache_clear()
    load_lag_at_extreme.cache_clear()
    load_validation.cache_clear()

