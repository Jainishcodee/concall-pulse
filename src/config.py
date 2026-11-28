"""Configuration and tracked company universe for the concall pipeline."""

from pathlib import Path
from typing import List, Optional

from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict


class TrackedCompany(BaseModel):
    """A company tracked across NSE and BSE."""

    name: str
    nse_symbol: str
    bse_scrip_code: str
    sector: str


DEFAULT_COMPANIES: List[TrackedCompany] = [
    TrackedCompany(
        name="HDFC Bank Limited",
        nse_symbol="HDFCBANK",
        bse_scrip_code="500180",
        sector="Banking",
    ),
    TrackedCompany(
        name="ICICI Bank Limited",
        nse_symbol="ICICIBANK",
        bse_scrip_code="532174",
        sector="Banking",
    ),
    TrackedCompany(
        name="Tata Consultancy Services Limited",
        nse_symbol="TCS",
        bse_scrip_code="532540",
        sector="IT",
    ),
    TrackedCompany(
        name="Infosys Limited",
        nse_symbol="INFY",
        bse_scrip_code="500209",
        sector="IT",
    ),
    TrackedCompany(
        name="Tata Motors Limited",
        nse_symbol="TATAMOTORS",
        bse_scrip_code="500570",
        sector="Auto",
    ),
    TrackedCompany(
        name="Mahindra & Mahindra Limited",
        nse_symbol="M&M",
        bse_scrip_code="500520",
        sector="Auto",
    ),
    TrackedCompany(
        name="Sun Pharmaceutical Industries Limited",
        nse_symbol="SUNPHARMA",
        bse_scrip_code="524715",
        sector="Pharma",
    ),
    TrackedCompany(
        name="Dr. Reddy's Laboratories Limited",
        nse_symbol="DRREDDY",
        bse_scrip_code="500124",
        sector="Pharma",
    ),
]


class Settings(BaseSettings):
    """Application settings loaded from environment variables / .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm_provider: str = "gemini"
    llm_api_key: Optional[str] = None
    llm_model: str = "gemini-2.5-flash"
    llm_base_url: Optional[str] = None

    poll_interval_seconds: int = 60
    data_dir: Path = Path("./data")
    log_level: str = "INFO"
    host: str = "0.0.0.0"
    port: int = 8000

    # Chunking parameters for long transcripts
    chunk_max_chars: int = 24000
    chunk_overlap_chars: int = 1200

    # Rate limiting for exchange APIs
    nse_min_delay_sec: float = 1.0
    bse_min_delay_sec: float = 0.6


settings = Settings()
