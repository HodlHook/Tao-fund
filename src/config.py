"""
Central configuration — reads from environment / .env file.
All other modules import from here; nothing reads os.environ directly.
"""

from __future__ import annotations

from datetime import date
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Database ──────────────────────────────────────────────────────────────
    database_url: str = "postgresql://tao:changeme@localhost:5432/tao_fund"

    # ── TaoStats API ──────────────────────────────────────────────────────────
    taostats_api_key: str = ""
    taostats_api_key_backfill: str = ""   # second key for historical backfill
    taostats_base_url: str = "https://api.taostats.io"
    # Free tier: 5 req/min.  Target 3 req/min to leave headroom.
    taostats_rate_limit_rps: float = 0.05   # ~1 req / 20 s

    # ── Bittensor ─────────────────────────────────────────────────────────────
    subtensor_endpoint: str = "wss://entrypoint-finney.opentensor.ai:443"

    # ── Pipeline ──────────────────────────────────────────────────────────────
    # dTAO went live on Bittensor mainnet (Finney) on Feb 14 2025
    dtao_launch_date: date = date(2025, 2, 14)
    poll_interval_seconds: int = 4320   # ~1 epoch
    # Max subnets to expect; guards against unexpected API responses
    max_subnets: int = 256

    # ── Trading safety limits ────────────────────────────────────────────────
    trading_max_new_tao: float = 2.0
    trading_max_total_open_tao: float = 100.0
    trading_max_new_positions: int = 4
    wallet_execution_enabled: bool = False

    # ── Logging ───────────────────────────────────────────────────────────────
    log_level: str = "INFO"


settings = Settings()
