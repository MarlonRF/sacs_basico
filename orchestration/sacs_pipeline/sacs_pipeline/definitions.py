"""Dagster definitions for the synthetic SACS pipeline."""

from __future__ import annotations

from dagster import Definitions, asset

from sacs_core.synthetic import seed_database


@asset(group_name="synthetic", compute_kind="python")
def synthetic_alerts_seed() -> int:
    """Seed the synthetic alert database used by panel and inference services."""
    return seed_database()


defs = Definitions(assets=[synthetic_alerts_seed])

