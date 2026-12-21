"""
Bittensor subtensor client — secondary data source.

Used for:
  - Metagraph queries (stake, trust, rank per validator per subnet)
  - Block-level accuracy when TaoStats lags
  - Cross-verification of TaoStats data

The bittensor SDK connects to a subtensor node via WebSocket.
Public endpoint: wss://entrypoint-finney.opentensor.ai:443

NOTE: metagraph.sync() is slow (~10-30s per subnet on public node).
We only call it for subnets that changed significantly since last epoch,
or when TaoStats data is unavailable.
"""

from __future__ import annotations

import logging
from typing import Any

from src.config import settings

log = logging.getLogger(__name__)


class SubtensorClient:
    """
    Thin wrapper around the bittensor SDK for metagraph queries.

    Lazy-initialised — does not connect until first query.
    Falls back gracefully if bittensor SDK is not installed or node is down.
    """

    def __init__(self) -> None:
        self._subtensor: Any = None
        self._connected = False

    def _connect(self) -> bool:
        """Attempt to connect to subtensor node.  Returns True on success."""
        if self._connected:
            return True
        try:
            import bittensor as bt  # noqa: PLC0415
            self._subtensor = bt.subtensor(network=settings.subtensor_endpoint)
            self._connected = True
            log.info("Connected to subtensor at %s", settings.subtensor_endpoint)
            return True
        except Exception as exc:
            log.warning(
                "Cannot connect to subtensor (%s). Blockchain queries will be skipped.",
                exc,
            )
            return False

    def get_current_block(self) -> int | None:
        """Current block number on the Finney network."""
        if not self._connect():
            return None
        try:
            return self._subtensor.get_current_block()
        except Exception as exc:
            log.warning("subtensor.get_current_block failed: %s", exc)
            return None

    def get_metagraph(self, netuid: int) -> dict[str, list] | None:
        """
        Fetch full metagraph for a subnet.

        Returns a dict with parallel arrays (one entry per neuron):
          hotkeys, coldkeys, stake, rank, trust, emission, active
        Returns None if the query fails.
        """
        if not self._connect():
            return None
        try:
            import bittensor as bt  # noqa: PLC0415
            mg = self._subtensor.metagraph(netuid=netuid, lite=False)
            mg.sync(subtensor=self._subtensor)
            return {
                "hotkeys": [str(h) for h in mg.hotkeys],
                "coldkeys": [str(c) for c in mg.coldkeys],
                "stake": [float(s) for s in mg.S],       # stake in TAO
                "rank": [float(r) for r in mg.R],
                "trust": [float(t) for t in mg.T],
                "emission": [float(e) for e in mg.E],    # in RAO; divide by 1e9 for TAO
                "active": [bool(a) for a in mg.active],
                "n": int(mg.n),
                "block": int(mg.block),
            }
        except Exception as exc:
            log.warning("metagraph query failed for netuid=%d: %s", netuid, exc)
            return None

    def get_all_netuids(self) -> list[int] | None:
        """Return list of all registered subnet netuids."""
        if not self._connect():
            return None
        try:
            return self._subtensor.get_subnets()
        except Exception as exc:
            log.warning("get_subnets failed: %s", exc)
            return None

    def close(self) -> None:
        self._connected = False
        self._subtensor = None
