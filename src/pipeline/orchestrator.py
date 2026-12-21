"""
Pipeline orchestrator — one full epoch pull.

Each step is wrapped in try/except so a single 404 or bad endpoint
never kills the whole run. Steps that fail are logged and skipped;
the run is marked 'partial' if some steps fail, 'success' if all pass.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from src.api_clients.taostats import TaoStatsClient
from src.api_clients.subtensor import SubtensorClient
from src.api_clients.substrate_rpc import SubstrateRPCClient
from src.db.connection import get_session
from src.db.models import PipelineRun
from src.scoring_engine import score_all_subnets
from src.pipeline.validator_ingest import ingest_validator_subnet_positions
from src.pipeline.metagraph_ingest import ingest_metagraph
from src.scoring.validator_scorer import score_all_validators
from src.scoring.consensus_detector import detect_consensus
from src.scoring.rotation_detector import detect_rotations
from src.pipeline.position_tracker import run_position_tracker
from src.pipeline.ingestion import (
    ingest_coldkey_distribution,
    ingest_deregistration_ranks,
    ingest_pool_snapshots,
    ingest_subnet_emissions,
    ingest_subnet_meta,
    ingest_validator_emissions,
    ingest_validator_stakes,
    ingest_validator_weights,
    upsert_subnets,
    upsert_validators,
)

log = logging.getLogger(__name__)


def _try(step_name: str, fn, *args, **kwargs):
    """Run fn(*args, **kwargs), log and return [] on any exception."""
    try:
        result = fn(*args, **kwargs)
        return result if result is not None else []
    except Exception as exc:
        log.warning("Step '%s' failed (skipping): %s", step_name, exc)
        return []


_RAO_PER_TAO = 1_000_000_000


def _rpc_pool_rows(block_number: int, states: dict) -> list[dict]:
    """Convert SubstrateRPCClient pool states into ingest_pool_snapshots row format."""
    rows = []
    for netuid, s in states.items():
        tao_rao = s["tao_reserve_rao"]
        alpha_rao = s["alpha_reserve_rao"]
        price = (tao_rao / alpha_rao) if alpha_rao else None
        rows.append({
            "netuid":        netuid,
            "block_number":  block_number,
            "total_tao":     tao_rao,
            "alpha_in_pool": alpha_rao,
            "price":         price,
        })
    return rows


class EpochPipeline:

    def __init__(self) -> None:
        self.ts = TaoStatsClient()
        self.bt = SubtensorClient()
        self.rpc = SubstrateRPCClient()

    def run(self) -> dict[str, int]:
        started = datetime.now(timezone.utc)
        run_record_id: int | None = None
        counts: dict[str, int] = {}
        failed_steps: list[str] = []

        with get_session() as session:
            run = PipelineRun(run_type="live", status="running", started_at=started)
            session.add(run)
            session.flush()
            run_record_id = run.id

        try:
            # ── 1. Pool snapshots — RPC-first, TaoStats fallback ──────────────
            # RPC reads SubnetTAO + SubnetAlphaIn directly from Finney chain via
            # OnFinality archive node (free, no API credits). TaoStats is only
            # used if the chain node is unreachable.
            pool_rows: list[dict] = []
            pool_source = "none"
            current_block = 0

            log.info("Fetching pool state via on-chain RPC...")
            try:
                self.rpc.connect()
                rpc_block = self.rpc.get_current_block()
                if rpc_block:
                    states = self.rpc.get_pool_states_at(rpc_block)
                    if states:
                        pool_rows = _rpc_pool_rows(rpc_block, states)
                        current_block = rpc_block
                        pool_source = "rpc"
                        log.info(
                            "RPC pool fetch: %d subnets at block %d",
                            len(pool_rows), current_block,
                        )
            except Exception as exc:
                log.warning("RPC pool fetch failed, trying TaoStats: %s", exc)
            finally:
                try:
                    self.rpc.close()
                except Exception:
                    pass

            if not pool_rows:
                log.info("Falling back to TaoStats for pool data...")
                pool_rows = _try("pool_latest", self.ts.get_pool_latest)
                if pool_rows:
                    pool_source = "taostats"
                    current_block = self.ts.get_current_block() or 0

            log.info("Epoch pull at block %d (source: %s)", current_block, pool_source)

            if pool_rows:
                # Only upsert subnet names when source has them (TaoStats rows have names;
                # RPC rows don't — existing names in DB are preserved as-is)
                if pool_source == "taostats":
                    with get_session() as session:
                        counts["subnets"] = upsert_subnets(session, pool_rows)
                    log.info("Upserted %d subnets from pool data", counts["subnets"])
                else:
                    counts["subnets"] = 0

                with get_session() as session:
                    counts["pool_snapshots"] = ingest_pool_snapshots(session, pool_rows)
                log.info("Inserted %d pool rows (source: %s)", counts["pool_snapshots"], pool_source)
            else:
                failed_steps.append("pool_latest")
                counts["subnets"] = 0
                counts["pool_snapshots"] = 0

            # ── 1b. Subnet on-chain metadata ──────────────────────────────────
            # Fetch once per epoch: active validators/miners, tempo, registration date, etc.
            log.info("Fetching subnet on-chain metadata...")
            subnet_meta_rows = _try("subnet_meta", self.ts.get_subnet_meta)
            if subnet_meta_rows:
                with get_session() as session:
                    counts["subnet_meta"] = ingest_subnet_meta(session, subnet_meta_rows)
                log.info("Subnet metadata updated for %d subnets", counts["subnet_meta"])
            else:
                counts["subnet_meta"] = 0

            # ── 2. Subnet emissions ───────────────────────────────────────────
            log.info("Fetching subnet emissions...")
            emission_rows = _try("subnet_emissions", self.ts.get_subnet_emissions)
            if emission_rows:
                with get_session() as session:
                    counts["subnet_emissions"] = ingest_subnet_emissions(
                        session, emission_rows, pool_rows=pool_rows or []
                    )
                log.info("Inserted %d emission rows", counts["subnet_emissions"])
            else:
                failed_steps.append("subnet_emissions")
                counts["subnet_emissions"] = 0

            # ── 3. Deregistration risk ────────────────────────────────────────
            log.info("Fetching deregistration ranks...")
            dereg_rows = _try("deregistration", self.ts.get_deregistration_ranks)
            if dereg_rows:
                with get_session() as session:
                    counts["deregistration"] = ingest_deregistration_ranks(
                        session, dereg_rows, current_block
                    )
                log.info("Inserted %d deregistration rows", counts["deregistration"])
            else:
                failed_steps.append("deregistration")
                counts["deregistration"] = 0

            # ── 4. Validator list + stakes ────────────────────────────────────
            log.info("Fetching validator list...")
            validator_rows = _try("validator_list", self.ts.get_validator_list)
            if validator_rows:
                with get_session() as session:
                    counts["validators"] = upsert_validators(session, validator_rows)
                    counts["validator_stakes"] = ingest_validator_stakes(session, validator_rows)
                log.info(
                    "Upserted %d validators, inserted %d stake rows",
                    counts["validators"], counts["validator_stakes"],
                )
            else:
                failed_steps.append("validator_list")
                counts["validators"] = 0
                counts["validator_stakes"] = 0

            # ── 5. Validator weights ──────────────────────────────────────────
            log.info("Fetching validator weights...")
            weight_rows = _try("validator_weights", self.ts.get_validator_weights)
            if weight_rows:
                with get_session() as session:
                    counts["validator_weights"] = ingest_validator_weights(session, weight_rows)
                log.info("Inserted %d weight rows", counts["validator_weights"])
            else:
                failed_steps.append("validator_weights")
                counts["validator_weights"] = 0

            # ── 6. Validator metrics (emissions/rewards) ──────────────────────
            log.info("Fetching validator metrics...")
            val_emission_rows = _try("validator_metrics", self.ts.get_validator_metrics)
            if val_emission_rows:
                with get_session() as session:
                    counts["validator_emissions"] = ingest_validator_emissions(
                        session, val_emission_rows
                    )
                log.info("Inserted %d validator metric rows", counts["validator_emissions"])
            else:
                failed_steps.append("validator_metrics")
                counts["validator_emissions"] = 0

            # ── 7. Coldkey distribution — ONCE PER DAY only ───────────────────
            now_hour = datetime.now(timezone.utc).hour
            if now_hour < 2 and pool_rows:
                netuids = list({int(r["netuid"]) for r in pool_rows if r.get("netuid")})
                total_ck_rows = 0
                log.info("Daily coldkey pull for %d subnets...", len(netuids))
                for netuid in netuids:
                    ck_rows = _try(f"coldkey_{netuid}", self.ts.get_coldkey_stakes, netuid=netuid)
                    if ck_rows:
                        with get_session() as session:
                            total_ck_rows += ingest_coldkey_distribution(
                                session, ck_rows, current_block
                            )
                counts["coldkey_distribution"] = total_ck_rows
                log.info("Inserted %d coldkey rows", total_ck_rows)
            else:
                counts["coldkey_distribution"] = 0

            # ── 8. Scoring engine ─────────────────────────────────────────────
            log.info("Running scoring engine...")
            try:
                with get_session() as session:
                    counts["scored_subnets"] = score_all_subnets(session)
                log.info("Scored %d subnets", counts["scored_subnets"])
            except Exception as exc:
                log.warning("Scoring engine failed (skipping): %s", exc)
                counts["scored_subnets"] = 0

            # ── Phase 3A: Validator subnet positions ──────────────────────────
            # Per-subnet query strategy: scan each active subnet once and extract
            # all tracked validator hotkeys from the results.  This correctly
            # captures top validators (alpha_rank 1-5) who were invisible with the
            # old per-hotkey query (40k+ delegators buried subnet rows in pagination).
            log.info("Phase 3A: ingesting validator subnet positions...")
            try:
                active_netuids = (
                    [int(r["netuid"]) for r in pool_rows if r.get("netuid")]
                    if pool_rows else []
                )
                with get_session() as session:
                    counts["validator_positions"] = ingest_validator_subnet_positions(
                        session, self.ts, current_block,
                        active_netuids=active_netuids,
                    )
                log.info(
                    "Validator positions ingested: %d rows",
                    counts["validator_positions"],
                )
            except Exception as exc:
                log.warning("Validator position ingestion failed (skipping): %s", exc)
                counts["validator_positions"] = 0

            # ── Phase 3B: Validator scoring ───────────────────────────────────
            log.info("Phase 3B: scoring validators...")
            try:
                with get_session() as session:
                    counts["validator_scores"] = score_all_validators(
                        session, current_block
                    )
                log.info("Validator scores written: %d", counts["validator_scores"])
            except Exception as exc:
                log.warning("Validator scoring failed (skipping): %s", exc)
                counts["validator_scores"] = 0

            # ── Phase 3C: Consensus detection ─────────────────────────────────
            log.info("Phase 3C: detecting validator consensus...")
            try:
                with get_session() as session:
                    counts["consensus_signals"] = detect_consensus(
                        session, current_block
                    )
                log.info("Consensus signals: %d", counts["consensus_signals"])
            except Exception as exc:
                log.warning("Consensus detection failed (skipping): %s", exc)
                counts["consensus_signals"] = 0

            # ── Phase 7: Cross-subnet rotation tracker ────────────────────────
            log.info("Phase 7: detecting validator rotations...")
            try:
                with get_session() as session:
                    counts["rotation_signals"] = detect_rotations(
                        session, current_block
                    )
                log.info("Rotation signals: %d", counts["rotation_signals"])
            except Exception as exc:
                log.warning("Rotation detection failed (skipping): %s", exc)
                counts["rotation_signals"] = 0

            # ── Phase 5A: Metagraph ingest (vtrust / neuron quality) ──────────
            log.info("Phase 5A: ingesting metagraph (vtrust per subnet)...")
            try:
                # Uses separate TaoStats client instance to avoid rate-limit state
                # conflicts with the main pipeline's client. All API calls happen
                # inside ingest_metagraph before the DB session opens.
                with get_session() as session:
                    meta_aggregates = ingest_metagraph(
                        session, self.ts, current_block,
                        active_netuids=active_netuids,
                    )
                counts["metagraph_neurons"] = sum(
                    v.get("validator_count", 0) + v.get("miner_count", 0)
                    for v in meta_aggregates.values()
                )
                log.info(
                    "Metagraph ingest: %d subnets, %d neurons total",
                    len(meta_aggregates), counts["metagraph_neurons"],
                )

                # Re-score with vtrust data now available
                log.info("Phase 5A: re-scoring with vtrust data...")
                with get_session() as session:
                    counts["scored_subnets"] = score_all_subnets(session)
                log.info("Re-scored %d subnets (vtrust-aware)", counts["scored_subnets"])

            except Exception as exc:
                log.warning("Metagraph ingest failed (skipping): %s", exc)
                counts["metagraph_neurons"] = 0

            # ── Position tracker — close stops only; inserts require operator approval ──
            log.info("Position tracker: checking open trades...")
            try:
                tracker_counts = run_position_tracker(apply_open_signals=False)
                counts["positions_closed"]   = tracker_counts["positions_closed"]
                counts["positions_inserted"] = tracker_counts["positions_inserted"]
                log.info(
                    "Position tracker: closed=%d  new=%d (operator approval required)",
                    tracker_counts["positions_closed"],
                    tracker_counts["positions_inserted"],
                )
            except Exception as exc:
                log.warning("Position tracker failed (skipping): %s", exc)
                counts["positions_closed"]   = 0
                counts["positions_inserted"] = 0

            # ── Mark run complete ─────────────────────────────────────────────
            total_rows = sum(counts.values())
            status = "partial" if failed_steps else "success"
            with get_session() as session:
                run_obj = session.get(PipelineRun, run_record_id)
                if run_obj:
                    run_obj.status = status
                    run_obj.rows_inserted = total_rows
                    run_obj.to_block = current_block
                    run_obj.finished_at = datetime.now(timezone.utc)
                    if failed_steps:
                        run_obj.error_message = f"Failed steps: {failed_steps}"

            if failed_steps:
                log.warning(
                    "Epoch pull %s. rows=%d  failed_steps=%s  counts=%s",
                    status, total_rows, failed_steps, counts,
                )
            else:
                log.info(
                    "Epoch pull complete. rows=%d  counts=%s", total_rows, counts
                )

        except Exception as exc:
            log.exception("Epoch pull crashed: %s", exc)
            with get_session() as session:
                run_obj = session.get(PipelineRun, run_record_id)
                if run_obj:
                    run_obj.status = "failed"
                    run_obj.error_message = str(exc)[:2000]
                    run_obj.finished_at = datetime.now(timezone.utc)
            raise

        finally:
            self.ts.close()

        return counts

    def close(self) -> None:
        self.ts.close()
        self.bt.close()
        self.rpc.close()
