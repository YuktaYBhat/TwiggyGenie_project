"""All settings in one place, read from environment variables (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# .../TwiggyGenie_Project/backend/app/core/config.py -> project root is 3 levels up.
ROOT = Path(__file__).resolve().parents[3]


def _load_dotenv() -> None:
    """Read local env files if present. Real environment variables take priority."""
    for path in (ROOT / ".env.local", ROOT / ".env"):
        if not path.exists():
            continue
        # utf-8-sig also copes with the marker some Windows editors add to files.
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _database_url() -> str:
    url = os.getenv("DATABASE_URL") or f"sqlite:///{(ROOT / 'twiggy.db').as_posix()}"
    # Neon and Supabase hand out postgres:// URLs; SQLAlchemy needs the driver name.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    return default if not raw else raw.strip().lower() in {"1", "true", "yes", "on"}


def _num(name: str, default: float) -> float:
    return float(os.getenv(name) or default)


_load_dotenv()


@dataclass
class Settings:
    database_url: str = _database_url()
    data_dir: Path = Path(os.getenv("DATA_DIR") or ROOT / "twiggy_genie_v1")
    web_dist: Path = Path(os.getenv("WEB_DIST") or ROOT / "web" / "dist")

    confirmation_ttl_seconds: int = int(_num("CONFIRMATION_TTL_SECONDS", 600))
    large_order_threshold: int = int(_num("LARGE_ORDER_THRESHOLD", 2000))
    sim_stage_seconds: float = _num("SIM_STAGE_SECONDS", 20)
    delivery_speed_kmph: float = _num("DELIVERY_SPEED_KMPH", 25)
    max_delivery_km: float = _num("MAX_DELIVERY_KM", 25)
    # is_open=false is always enforced. Opening hours are opt-in so that automated
    # tests give the same result at any time of day.
    enforce_open_hours: bool = _bool("ENFORCE_OPEN_HOURS", False)
    enable_eval_endpoint: bool = _bool("ENABLE_EVAL_ENDPOINT", True)

    llm_api_key: str = os.getenv("LLM_API_KEY", "")
    llm_base_url: str = (os.getenv("LLM_BASE_URL")
                         or "https://generativelanguage.googleapis.com/v1beta/openai").rstrip("/")
    llm_model: str = os.getenv("LLM_MODEL") or "gemini-3.8-flash"
    # USD per million tokens, only used for the cost figure in traces and evals.
    llm_input_price: float = _num("LLM_INPUT_PRICE_PER_M", 0.75)
    llm_output_price: float = _num("LLM_OUTPUT_PRICE_PER_M", 3.75)


settings = Settings()
