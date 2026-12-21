"""
Substrate RPC client — direct blockchain queries via WebSocket.

Used to backfill historical pool state (tao_reserve, alpha_reserve) at any
block height. TaoStats API cannot do this — its pool/history endpoint ignores
date filters and always returns the current block.

How it works:
  1. Connect to the public Finney WebSocket node
  2. Resolve block_number → block_hash (required for historical queries)
  3. Call query_map on SubnetTAO and SubnetAlphaIn at that block_hash
     → returns all 129 subnets' reserves in ONE round-trip each

Storage confirmed on Finney mainnet:
  Pallet:             SubtensorModule
  SubnetTAO(u16)   →  u64   TAO reserve in the pool (RAO)
  SubnetAlphaIn(u16) → u64  Alpha tokens in the pool (RAO)

Library: substrate-interface (pure Python, no Rust build required).
"""

from __future__ import annotations

import logging
import time
from typing import Any

log = logging.getLogger(__name__)

# OnFinality archive node — free tier, no API key, full historical state
# (public Finney node is pruned to ~256 blocks and cannot serve historical queries)
_DEFAULT_ENDPOINT = "wss://bittensor-finney.api.onfinality.io/public-ws"

# Retry config for transient WebSocket errors
_MAX_RETRIES = 3
_RETRY_DELAY = 5.0  # seconds between retries


class SubstrateRPCClient:
    """
    Thin wrapper around substrate-interface for pool-state queries.

    Usage:
        with SubstrateRPCClient() as client:
            states = client.get_pool_states_at(block_number=5_000_000)
            # states → {netuid: {"tao_reserve_rao": int, "alpha_reserve_rao": int}}
    """

    def __init__(self, endpoint: str = _DEFAULT_ENDPOINT) -> None:
        self._endpoint = endpoint
        self._substrate: Any = None

    # ── Connection ────────────────────────────────────────────────────────────

    def connect(self) -> None:
        """Open the WebSocket connection. Raises on failure."""
        from substrateinterface import SubstrateInterface  # noqa: PLC0415

        log.info("Connecting to Substrate node at %s …", self._endpoint)
        self._substrate = SubstrateInterface(
            url=self._endpoint,
            ss58_format=42,
            type_registry_preset="substrate-node-template",
            auto_reconnect=False,  # We handle reconnection ourselves
        )
        log.info("Connected. Chain: %s", self._substrate.chain)

    def _ensure_connected(self) -> None:
        """Connect if not already connected, or reconnect after errors."""
        if self._substrate is None:
            self.connect()

    def close(self) -> None:
        if self._substrate is not None:
            try:
                self._substrate.close()
            except Exception:
                pass
            self._substrate = None

    def __enter__(self) -> "SubstrateRPCClient":
        self.connect()
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    # ── Block queries ─────────────────────────────────────────────────────────

    def get_current_block(self) -> int | None:
        """Return the latest finalised block number, or None on error."""
        self._ensure_connected()
        try:
            block = self._substrate.get_block()
            return int(block["header"]["number"])
        except Exception as exc:
            log.warning("get_current_block failed: %s", exc)
            return None

    def get_block_hash(self, block_number: int) -> str | None:
        """
        Resolve a block number to its canonical block hash.
        Returns None if the block doesn't exist (e.g. future block).
        """
        self._ensure_connected()
        try:
            h = self._substrate.get_block_hash(block_id=block_number)
            return h
        except Exception as exc:
            log.warning("get_block_hash(%d) failed: %s", block_number, exc)
            return None

    # ── Pool state queries ────────────────────────────────────────────────────

    def get_pool_states_at(
        self, block_number: int
    ) -> dict[int, dict[str, int]] | None:
        """
        Query TAO and alpha reserves for ALL subnets at a given block.

        Returns a dict keyed by netuid:
            {
              0:  {"tao_reserve_rao": 0,          "alpha_reserve_rao": 0},
              1:  {"tao_reserve_rao": 450_000_000_000, "alpha_reserve_rao": 5_200_000_000_000},
              ...
            }

        Returns None if the block hash cannot be resolved or a fatal RPC error occurs.
        Individual missing netuids are silently omitted (they didn't exist yet).
        """
        self._ensure_connected()
        assert self._substrate is not None

        block_hash = self.get_block_hash(block_number)
        if block_hash is None:
            log.warning("Cannot resolve block hash for block %d — skipping", block_number)
            return None

        tao_map   = self._query_map_with_retry("SubnetTAO",   block_hash, block_number)
        alpha_map = self._query_map_with_retry("SubnetAlphaIn", block_hash, block_number)

        if tao_map is None:
            # Fatal — can't determine reserves without TAO side
            return None

        result: dict[int, dict[str, int]] = {}

        for netuid, tao_rao in tao_map.items():
            alpha_rao = alpha_map.get(netuid, 0) if alpha_map else 0
            result[netuid] = {
                "tao_reserve_rao":   tao_rao,
                "alpha_reserve_rao": alpha_rao,
            }

        return result

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _query_map_with_retry(
        self,
        storage_function: str,
        block_hash: str,
        block_number: int,
    ) -> dict[int, int] | None:
        """
        Call query_map on SubtensorModule.<storage_function> at block_hash.
        Returns a dict {netuid (int) → value_rao (int)}, or None on fatal error.
        Reconnects and retries up to _MAX_RETRIES times on transient errors.
        """
        for attempt in range(1, _MAX_RETRIES + 1):
            try:
                return self._do_query_map(storage_function, block_hash)
            except Exception as exc:
                log.warning(
                    "query_map %s at block %d failed (attempt %d/%d): %s",
                    storage_function, block_number, attempt, _MAX_RETRIES, exc,
                )
                if attempt < _MAX_RETRIES:
                    log.info("Reconnecting in %.0fs …", _RETRY_DELAY)
                    self.close()
                    time.sleep(_RETRY_DELAY)
                    try:
                        self.connect()
                    except Exception as conn_exc:
                        log.warning("Reconnect failed: %s", conn_exc)
        return None

    def _do_query_map(
        self, storage_function: str, block_hash: str
    ) -> dict[int, int]:
        """
        Execute query_map and decode results to {netuid: value_rao}.
        """
        assert self._substrate is not None
        raw = self._substrate.query_map(
            module="SubtensorModule",
            storage_function=storage_function,
            block_hash=block_hash,
        )
        out: dict[int, int] = {}
        for key, value in raw:
            netuid = int(key.value)
            rao    = int(value.value) if value.value is not None else 0
            out[netuid] = rao
        return out
