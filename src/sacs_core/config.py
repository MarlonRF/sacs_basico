"""Runtime configuration for local, compose, and production-like environments."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# The 9 states of the Brazilian Legal Amazon — used by the "amazonia" map scope.
AMAZONIA_LEGAL_UFS: frozenset[str] = frozenset(
    {"AC", "AP", "AM", "MA", "MT", "PA", "RO", "RR", "TO"}
)

# Valid values for ``Settings.map_scope`` (see the panel map builder).
MAP_SCOPES: frozenset[str] = frozenset({"alerts", "amazonia", "brasil"})


def _expand_project_root(value: str) -> str:
    return value.replace("${PROJECT_ROOT}", str(PROJECT_ROOT))


def _load_dotenv(path: Path | None = None) -> None:
    """Load project-local .env values without overriding the process environment."""
    path = path or PROJECT_ROOT / ".env"
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if not key or not value or key in os.environ:
            continue
        os.environ[key] = _expand_project_root(value)


@dataclass(frozen=True)
class Settings:
    env: str = "local"
    database_url: str = f"sqlite:///{PROJECT_ROOT / 'data' / 'runtime' / 'sacs.sqlite'}"
    synthetic_seed: int = 20260604
    synthetic_days: int = 45
    synthetic_municipalities: int = 12
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    panel_host: str = "127.0.0.1"
    panel_port: int = 8050
    mlflow_tracking_uri: str = "http://localhost:5000"
    alert_autopublish_max_severity: str = "orange"
    # Panel map configuration.
    map_scope: str = "brasil"  # "alerts" | "amazonia" | "brasil"
    map_style: str = "carto-positron"  # any Plotly MapLibre style; "white-bg" works offline
    map_autorefresh_seconds: int = 0  # 0 disables auto-refresh (synthetic data is static)
    # Optional runtime geometry simplification, in degrees (Douglas-Peucker). Default 0
    # (off): the shipped painel_geo.duckdb is expected to already carry simplified geometry.
    # Set e.g. 0.01 (~1 km) to simplify on the fly when pointed at full-detail geometry.
    map_simplify_tolerance: float = 0.0
    # Map rendering engine: "plotly" (Tier 1, embedded GeoJSON) or "maplibre" (Tier 2/3,
    # vector tiles via PMTiles). Default plotly until the maplibre path is validated.
    map_engine: str = "plotly"
    # PMTiles source for the maplibre engine. Dev default is the app's static mount
    # (data/ served at /geo); in prod point this at the GCS+CDN URL.
    pmtiles_url: str = "geo/municipios.pmtiles"
    # MapLibre basemap: "carto-positron" (world map, needs internet) or "none"
    # (plain background, fully offline).
    map_basemap: str = "carto-positron"

    @property
    def sqlite_path(self) -> Path:
        if not self.database_url.startswith("sqlite:///"):
            raise ValueError(
                "Only sqlite:/// URLs are implemented in the synthetic MVP. "
                "Postgres is available in compose infrastructure but not wired yet."
            )
        return Path(self.database_url.removeprefix("sqlite:///"))


@lru_cache
def get_settings() -> Settings:
    _load_dotenv()
    return Settings(
        env=os.environ.get("SACS_ENV", "local"),
        database_url=_expand_project_root(
            os.environ.get(
                "SACS_DATABASE_URL",
                f"sqlite:///{PROJECT_ROOT / 'data' / 'runtime' / 'sacs.sqlite'}",
            )
        ),
        synthetic_seed=int(os.environ.get("SACS_SYNTHETIC_SEED", "20260604")),
        synthetic_days=int(os.environ.get("SACS_SYNTHETIC_DAYS", "45")),
        synthetic_municipalities=int(os.environ.get("SACS_SYNTHETIC_MUNICIPALITIES", "12")),
        api_host=os.environ.get("SACS_API_HOST", "127.0.0.1"),
        api_port=int(os.environ.get("SACS_API_PORT", "8000")),
        panel_host=os.environ.get("SACS_PANEL_HOST", "127.0.0.1"),
        panel_port=int(os.environ.get("SACS_PANEL_PORT", "8050")),
        mlflow_tracking_uri=os.environ.get("MLFLOW_TRACKING_URI", "http://localhost:5000"),
        alert_autopublish_max_severity=os.environ.get(
            "SACS_ALERT_AUTOPUBLISH_MAX_SEVERITY",
            "orange",
        ),
        map_scope=os.environ.get("SACS_MAP_SCOPE", "brasil").strip().lower(),
        map_style=os.environ.get("SACS_MAP_STYLE", "carto-positron"),
        map_autorefresh_seconds=int(os.environ.get("SACS_MAP_AUTOREFRESH_SECONDS", "0")),
        map_simplify_tolerance=float(os.environ.get("SACS_MAP_SIMPLIFY_TOLERANCE", "0.0")),
        map_engine=os.environ.get("SACS_MAP_ENGINE", "plotly").strip().lower(),
        pmtiles_url=os.environ.get("SACS_PMTILES_URL", "geo/municipios.pmtiles"),
        map_basemap=os.environ.get("SACS_MAP_BASEMAP", "carto-positron"),
    )
