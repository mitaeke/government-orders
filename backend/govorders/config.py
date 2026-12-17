"""Runtime configuration (environment variables prefixed ``GOVORDERS_``)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
PACKAGE_DIR = Path(__file__).resolve().parent
PACKAGE_DATA_DIR = PACKAGE_DIR / "data"

# A normal desktop browser User-Agent. We identify as an ordinary visitor and keep to
# a polite request rate; we do not impersonate TLS fingerprints or automate a browser.
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0 Safari/537.36"
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="GOVORDERS_", env_file=".env", extra="ignore")

    # Storage
    var_dir: Path = Field(default=REPO_ROOT / "var", description="Runtime data (database, document store).")
    corpus_dir: Path = Field(default=REPO_ROOT / "corpus", description="Raw captured corpus (git-ignored).")
    db_url: str | None = Field(default=None, description="SQLAlchemy URL; defaults to SQLite in var_dir.")

    # Network etiquette
    user_agent: str = DEFAULT_USER_AGENT
    min_interval_s: float = Field(default=1.0, description="Minimum seconds between requests to one host.")
    timeout_s: float = 45.0
    max_retries: int = 4

    # Sources
    enable_bse: bool = True
    enable_nse: bool = True
    # The NSE JSON API (www.nseindia.com/api/...) is blocked from many cloud IPs; off by default.
    enable_nse_api: bool = False

    # Classification
    govt_threshold_pct: float = Field(
        default=24.0, description="Govt shareholding at or above which an awarder is GOVT_LINKED."
    )
    include_financial_investors: bool = False

    # Worker
    history_days: int = Field(default=30, description="Days of history the worker fetches when it first starts.")
    worker_tiers: str = Field(default="order,hint,generic",
                              description="Triage tiers the worker reads (without 'generic': ~90% less disk).")

    # Text extraction
    enable_ocr: bool = True
    fresh_days: int = Field(default=90, ge=1, description="Orders of this many days, up to the newest one, are "
                            "'fresh'; older ones are 'historical' (the dashboard's two order tabs).")
    tesseract_cmd: str = "tesseract"

    # API
    admin_token: str | None = None
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    @property
    def database_url(self) -> str:
        if self.db_url:
            return self.db_url
        self.var_dir.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{self.var_dir / 'govorders.db'}"

    @property
    def docstore_dir(self) -> Path:
        return self.var_dir / "docs"


@lru_cache
def get_settings() -> Settings:
    return Settings()
