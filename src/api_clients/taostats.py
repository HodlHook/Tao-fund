"""
TaoStats REST API client.

Base URL:   https://api.taostats.io
Auth:       Authorization: <api_key>   (header)
Rate limit: 5 req/min on free tier — we pace to ~1 req/12 s (0.08 RPS).

All public endpoints used here are documented at docs.taostats.io.
If TaoStats adds/changes endpoints, update ENDPOINT_* constants below.

Response convention: TaoStats wraps results in:
  { "data": [...], "pagination": { "current_page": 1, "total_pages": N, ... } }
This client transparently paginates and returns the full data list.
"""

from __future__ import annotations

import logging
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from src.config import settings

log = logging.getLogger(__name__)

# Shared wall-clock timestamp of the last successful TaoStats request.
# Written on every request so new client instances (after Docker restarts)
# still respect the previous run's pacing instead of firing immediately.
_RATE_STATE_FILE = Path("/tmp/taostats_last_request")


# ── Endpoint paths ────────────────────────────────────────────────────────────
# Versioned endpoints from TaoStats API v1.
# NOTE: TaoStats occasionally version-bumps endpoints; check docs.taostats.io
# if you get 404s and update these constants.

EP_POOL_LATEST          = "/api/dtao/pool/latest/v1"           # ✅ confirmed
EP_POOL_HISTORY         = "/api/dtao/pool/history/v1"
EP_VALIDATOR_LIST       = "/api/dtao/validator/latest/v1"      # ✅ confirmed
EP_VALIDATOR_METRICS    = "/api/validator/metrics/latest/v1"   # ✅ confirmed (reward data)
EP_SUBNET_EMISSION      = "/api/dtao/subnet_emission/v1"       # ✅ confirmed (underscore)
EP_DEREG_RANK           = "/api/subnet/pruning/latest/v1"      # ✅ confirmed
EP_COLDKEY_STAKES       = "/api/dtao/stake_balance/latest/v1"  # ✅ confirmed (underscore)
EP_VALIDATOR_WEIGHTS    = "/api/validator/weights/latest/v2"   # ✅ confirmed (v2)
# Phase 3 — same endpoint, filtered by hotkey to get per-subnet positions
EP_STAKE_BY_HOTKEY      = "/api/dtao/stake_balance/latest/v1"  # filter: ?hotkey=<ss58>
# Phase 5 — on-chain subnet metadata (validators/miners count, tempo, immunity, etc.)
EP_SUBNET_META          = "/api/subnet/latest/v1"
# Phase 5 — metagraph: per-neuron vtrust, trust, consensus, rank, dividends
EP_METAGRAPH            = "/api/metagraph/latest/v1"           # filter: ?netuid=X


class TaoStatsError(Exception):
    """Raised when TaoStats returns an error response."""


class TaoStatsClient:
    """
    Synchronous TaoStats API client with rate limiting, retries, and
    transparent pagination.

    Usage:
        client = TaoStatsClient()
        pools = client.get_pool_latest()        # list of dicts
        history = client.get_pool_history(netuid=3, from_block=1000000)
    """

    def __init__(self, api_key: str | None = None) -> None:
        self._base = settings.taostats_base_url.rstrip("/")
        self._headers = {
            "Authorization": api_key or settings.taostats_api_key,
            "Accept": "application/json",
        }
        self._min_request_gap = 1.0 / settings.taostats_rate_limit_rps

        # Seed _last_request_at from the shared state file so that a fresh
        # process (Docker restart, manual rerun) respects the previous run's
        # pacing and doesn't immediately hammer the API after a recent run.
        self._last_request_at: float = self._load_rate_state()

        self._client = httpx.Client(
            headers=self._headers,
            timeout=httpx.Timeout(30.0, connect=10.0),
            follow_redirects=True,
        )
        # Suppress per-request INFO lines from httpx (429s etc. are logged by us)
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("httpcore").setLevel(logging.WARNING)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "TaoStatsClient":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    # ── Private helpers ───────────────────────────────────────────────────────

    @staticmethod
    def _load_rate_state() -> float:
        """Return a monotonic-equivalent of the last-request wall clock time."""
        try:
            wall_last = float(_RATE_STATE_FILE.read_text().strip())
            # Convert: how long ago (in wall-clock seconds) was the last request?
            ago = time.time() - wall_last
            # Express as a monotonic timestamp so _pace() arithmetic works.
            return time.monotonic() - ago
        except Exception:
            return 0.0

    @staticmethod
    def _save_rate_state() -> None:
        try:
            _RATE_STATE_FILE.write_text(str(time.time()))
        except Exception:
            pass

    def _pace(self) -> None:
        """Enforce minimum inter-request gap to stay within rate limits."""
        elapsed = time.monotonic() - self._last_request_at
        gap = self._min_request_gap - elapsed
        if gap > 0:
            time.sleep(gap)

    @retry(
        retry=retry_if_exception_type((httpx.TimeoutException, httpx.NetworkError)),
        wait=wait_exponential(multiplier=2, min=4, max=60),
        stop=stop_after_attempt(5),
        reraise=True,
    )
    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict:
        """Single GET request with rate limiting and retry.

        429 responses are handled with an inner retry loop so they don't
        consume tenacity attempts (which are reserved for network errors).
        """
        self._pace()
        url = self._base + path

        for rate_attempt in range(8):
            try:
                resp = self._client.get(url, params=params)
                self._last_request_at = time.monotonic()
                self._save_rate_state()
            except (httpx.TimeoutException, httpx.NetworkError):
                self._last_request_at = time.monotonic()
                self._save_rate_state()
                raise

            if resp.status_code == 429:
                base = int(resp.headers.get("Retry-After", "60"))
                sleep_for = min(base * (2 ** rate_attempt), 600)
                log.warning(
                    "Rate limited (429) on %s — sleeping %ds (attempt %d/8)",
                    path, sleep_for, rate_attempt + 1,
                )
                time.sleep(sleep_for)
                self._pace()
                continue

            if not resp.is_success:
                raise TaoStatsError(
                    f"TaoStats {path} returned {resp.status_code}: {resp.text[:500]}"
                )

            return resp.json()

        raise TaoStatsError(f"Persistent rate limiting on {path} after 8 attempts")

    def _get_all_pages(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        page_size: int = 200,
        max_pages: int | None = None,
    ) -> list[dict]:
        """
        Paginate through TaoStats results and return merged data list.

        max_pages: stop after this many pages.
          - Live pipeline passes max_pages=1 (only latest epoch, 1 API call).
          - Backfill passes max_pages=None (fetch everything).
        """
        params = dict(params or {})
        params["limit"] = page_size
        params["page"] = 1

        all_data: list[dict] = []

        while True:
            body = self._get(path, params)
            data = body.get("data") or body.get("results") or []
            all_data.extend(data)

            pagination = body.get("pagination", {})
            current = pagination.get("current_page", 1)
            total = pagination.get("total_pages", 1)

            if current >= total or not data:
                break
            if max_pages is not None and current >= max_pages:
                break

            params["page"] = current + 1

        return all_data

    # ── Public API methods ────────────────────────────────────────────────────

    def get_pool_latest(self) -> list[dict]:
        """Latest AMM pool state for every subnet. 1 page = all 129 subnets."""
        return self._get_all_pages(EP_POOL_LATEST, max_pages=1)

    def get_pool_history(
        self,
        netuid: int | None = None,
        from_block: int | None = None,
        to_block: int | None = None,
        from_date: date | None = None,
        to_date: date | None = None,
        max_pages: int | None = None,
    ) -> list[dict]:
        """
        Historical pool snapshots.  Used for backfill.
        Filter by netuid, block range, or date range (use at most one pair).
        max_pages=1 for backfill (200 rows/day is enough for trend data).
        """
        params: dict[str, Any] = {}
        if netuid is not None:
            params["netuid"] = netuid
        if from_block is not None:
            params["block_start"] = from_block
        if to_block is not None:
            params["block_end"] = to_block
        if from_date is not None:
            params["start_date"] = from_date.isoformat()
        if to_date is not None:
            params["end_date"] = to_date.isoformat()
        return self._get_all_pages(EP_POOL_HISTORY, params, max_pages=max_pages)

    def get_validator_list(self, netuid: int | None = None, max_pages: int = 1) -> list[dict]:
        """
        Latest validator snapshot.
        max_pages=1 → live pipeline (top ~200 validators).
        Pass max_pages=None to get all validators (187+ pages).
        """
        params: dict[str, Any] = {}
        if netuid is not None:
            params["netuid"] = netuid
        return self._get_all_pages(EP_VALIDATOR_LIST, params, max_pages=max_pages)

    def get_top_validators(self, limit: int = 50) -> list[dict]:
        """
        Fetch the top `limit` validators by alpha rank (page 1 is already sorted
        by rank ascending). One API call for the first page (200 rows).
        Returns at most `limit` rows.
        """
        rows = self._get_all_pages(EP_VALIDATOR_LIST, {}, page_size=200, max_pages=1)
        return rows[:limit]

    def get_validator_subnet_stakes(self, hotkey: str, max_pages: int = 4) -> list[dict]:
        """
        Return (coldkey, netuid, balance) rows for a given validator hotkey.
        This reveals which subnets the validator is active in and total delegated stake.

        max_pages=4 → 800 rows maximum. For a validator in 126 subnets with ~6 top
        delegators each that's ~756 rows — enough to see all subnets without burning
        through the entire delegator list (which can be 40k+ rows for top validators).

        Confirmed fields: hotkey_name, hotkey, coldkey, netuid, subnet_rank,
        subnet_total_holders, balance (alpha RAO str), balance_as_tao (str RAO)
        """
        return self._get_all_pages(
            EP_STAKE_BY_HOTKEY,
            {"hotkey": hotkey},
            page_size=200,
            max_pages=max_pages,
        )

    def get_validator_metrics(self) -> list[dict]:
        """Latest reward/emission data for all validators. 1 page only."""
        return self._get_all_pages(EP_VALIDATOR_METRICS, max_pages=1)

    def get_subnet_emissions(
        self,
        netuid: int | None = None,
        from_block: int | None = None,
        to_block: int | None = None,
        max_pages: int | None = 1,
    ) -> list[dict]:
        """
        Per-subnet emission data.
        Live pipeline: max_pages=1 (default) — current epoch only.
        Backfill: pass max_pages=None to get all history.
        """
        params: dict[str, Any] = {}
        if netuid is not None:
            params["netuid"] = netuid
        if from_block is not None:
            params["block_start"] = from_block
        if to_block is not None:
            params["block_end"] = to_block
        return self._get_all_pages(EP_SUBNET_EMISSION, params, max_pages=max_pages)

    def get_deregistration_ranks(self) -> list[dict]:
        """Current subnet deregistration/pruning ranking. 1 page only."""
        return self._get_all_pages(EP_DEREG_RANK, max_pages=1)

    def get_coldkey_stakes(
        self,
        netuid: int | None = None,
        coldkey: str | None = None,
        max_pages: int = 1,
    ) -> list[dict]:
        """Coldkey stake distribution per subnet.
        max_pages=1 default (200 rows) is enough for top stakers.
        Pass max_pages=2 to catch validators ranked 201-400 in the subnet.
        """
        params: dict[str, Any] = {}
        if netuid is not None:
            params["netuid"] = netuid
        if coldkey:
            params["coldkey"] = coldkey
        return self._get_all_pages(EP_COLDKEY_STAKES, params, max_pages=max_pages)

    def get_validator_weights(
        self,
        netuid: int | None = None,
        hotkey: str | None = None,
        from_block: int | None = None,
        to_block: int | None = None,
        max_pages: int | None = 1,
    ) -> list[dict]:
        """
        Validator weight vectors.  Critical for overlap/convergence detection.
        """
        params: dict[str, Any] = {}
        if netuid is not None:
            params["netuid"] = netuid
        if hotkey:
            params["hotkey"] = hotkey
        if from_block is not None:
            params["block_start"] = from_block
        if to_block is not None:
            params["block_end"] = to_block
        return self._get_all_pages(EP_VALIDATOR_WEIGHTS, params, max_pages=max_pages)

    def get_subnet_meta(self) -> list[dict]:
        """
        On-chain subnet metadata for all subnets.
        Fields: netuid, active_validators, active_miners, active_keys,
        tempo, immunity_period, registration_cost, registration_timestamp,
        net_flow_1_day, net_flow_7_days, net_flow_30_days, etc.
        1 page captures all ~129 subnets.
        """
        return self._get_all_pages(EP_SUBNET_META, max_pages=1)

    def get_metagraph(self, netuid: int) -> list[dict]:
        """
        Per-neuron metagraph data for one subnet.
        Fields: hotkey, uid, vtrust (validator_trust), trust, consensus,
                incentive, dividends, rank, active, validator_permit, emission.
        Typically 2 pages (256 neurons max per subnet).
        """
        return self._get_all_pages(
            EP_METAGRAPH,
            {"netuid": netuid},
            page_size=200,
            max_pages=2,
        )

    def get_current_block(self) -> int:
        """
        Convenience: fetch the latest pool snapshot and extract the block number
        from the first row — gives us a cheap "what block are we at" signal.
        """
        data = self._get(EP_POOL_LATEST, {"limit": 1, "page": 1})
        rows = data.get("data") or []
        if rows:
            return int(rows[0].get("block_number", 0))
        return 0
