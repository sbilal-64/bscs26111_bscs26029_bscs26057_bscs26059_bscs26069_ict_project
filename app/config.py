"""Application-wide constants and paths (SPEC.md section 4)."""

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
STATIC_DIR = BASE_DIR / "app" / "static"
DB_PATH = DATA_DIR / "outage.db"
MODEL_PATH = DATA_DIR / "model.joblib"

SEED = 42
N_AREAS = 36
N_DAYS = 90
DATA_START = "2026-07-01"
METERS_PER_AREA = 20
CITY_BBOX = (31.40, 74.20, 31.60, 74.45)
CRITICALITY = {
    "residential": 1.0,
    "commercial": 1.5,
    "industrial": 2.0,
    "hospital_zone": 3.0,
}
TIER_THRESHOLDS = (10.6, 17.0)
IMPACT_REF_STORM = (90.0, 60.0)
IMPACT_REF_PATH = DATA_DIR / "impact_ref.json"
PIPELINE_INTERVAL_SEC = 30
PIPELINE_DEBOUNCE_SEC = 3
REFIT_MIN_NEW_EVENTS = 1
REFIT_INTERVAL_MIN = 10
DISPATCH_DELAY_SEC = 8
CLUSTER_MIN_REPORTS = 3
CLUSTER_WINDOW_H = 2
BEFORE_AFTER_WINDOW_DAYS = 14
EFFECTIVE_REDUCTION_PCT = 30
