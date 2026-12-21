"""
Phase 7 — Cross-Subnet Rotation Tracker.

Detects when validators are moving stake between subnets within the same epoch
window. This is a high-signal indicator because:

  - Smart money (top-ranked validators) moving OUT = Tier 1 exit signal
  - Smart money moving IN = confirms entry thesis (complements consensus signal)

Algorithm:
  1. Group validator_stake_snapshots into epoch buckets (7200-block windows)
  2. For each (validator, netuid), compare current bucket vs previous bucket
  3. Classify as 'entering' (+20% stake change OR new position) or
     'exiting' (-20% stake change), with a minimum 50 TAO absolute threshold
  4. Upsert rotation signals to validator_rotation_signals
  5. Count how many top-30 validators are exiting each subnet → subnet_scores.smart_money_exiting

Thresholds:
  ENTER_PCT  +20%  entering threshold
  EXIT_PCT   -20%  exiting threshold
  MIN_TAO     50   ignore tiny positions (noise filter)
  TOP_RANK    30   'smart money' = alpha_rank ≤ 30
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from src.db.models import _RotationSignal

log = logging.getLogger(__name__)

ENTER_PCT = 0.20   # +20% stake = entering signal
EXIT_PCT  = -0.20  # -20% stake = exiting signal
MIN_TAO   = 50.0   # minimum absolute change to be counted
TOP_RANK  = 30     # alpha_rank threshold for "smart money"
EPOCH_BLOCKS = 7_200


def detect_rotations(session: Session, current_block: int) -> int:
    """
    Detect and store validator rotation signals for the current epoch.

    Uses the latest epoch bucket present in validator_stake_snapshots rather
    than deriving from current_block, so the detector works even when stake data
    lags behind the chain (e.g. during API rate-limit outages).

    Returns the number of rotation events upserted.
    """
    # Use the latest epoch bucket that has actual stake data
    latest_block_sql = text("""
        SELECT MAX(block_number) FROM validator_stake_snapshots WHERE netuid != 0
    """)
    latest_block = session.execute(latest_block_sql).scalar() or current_block
    current_epoch = (latest_block // EPOCH_BLOCKS) * EPOCH_BLOCKS
    prev_epoch    = current_epoch - EPOCH_BLOCKS

    # ── 1. Pull stake for last 2 epoch buckets ────────────────────────────────
    sql = text("""
        WITH epoch_stakes AS (
            SELECT
                validator_hotkey,
                netuid,
                (block_number / :epoch_blocks) * :epoch_blocks AS epoch_block,
                MAX(stake_tao)  AS stake_tao
            FROM validator_stake_snapshots
            WHERE netuid != 0
              AND block_number >= :min_block
              AND stake_tao IS NOT NULL
            GROUP BY validator_hotkey, netuid,
                     (block_number / :epoch_blocks) * :epoch_blocks
        ),
        paired AS (
            SELECT
                cur.validator_hotkey,
                cur.netuid,
                cur.epoch_block,
                cur.stake_tao                  AS stake_tao,
                prv.stake_tao                  AS prev_stake_tao,
                cur.stake_tao - COALESCE(prv.stake_tao, 0) AS delta_tao,
                CASE
                    WHEN prv.stake_tao IS NULL OR prv.stake_tao = 0 THEN NULL
                    ELSE (cur.stake_tao - prv.stake_tao) / prv.stake_tao
                END AS delta_pct
            FROM epoch_stakes cur
            LEFT JOIN epoch_stakes prv
                   ON prv.validator_hotkey = cur.validator_hotkey
                  AND prv.netuid = cur.netuid
                  AND prv.epoch_block = cur.epoch_block - :epoch_blocks
            WHERE cur.epoch_block = :current_epoch
        )
        SELECT
            p.validator_hotkey,
            p.netuid,
            p.epoch_block,
            p.stake_tao,
            p.prev_stake_tao,
            p.delta_tao,
            p.delta_pct,
            v.alpha_rank
        FROM paired p
        JOIN validators v ON v.hotkey = p.validator_hotkey
        WHERE
            -- New position entering (no prior epoch)
            (p.prev_stake_tao IS NULL AND p.stake_tao >= :min_tao)
            OR
            -- Significant increase
            (p.delta_pct IS NOT NULL AND p.delta_pct >= :enter_pct AND p.delta_tao >= :min_tao)
            OR
            -- Significant decrease
            (p.delta_pct IS NOT NULL AND p.delta_pct <= :exit_pct AND ABS(p.delta_tao) >= :min_tao)
    """)

    rows = session.execute(sql, {
        "epoch_blocks":   EPOCH_BLOCKS,
        "min_block":      prev_epoch,
        "current_epoch":  current_epoch,
        "enter_pct":      ENTER_PCT,
        "exit_pct":       EXIT_PCT,
        "min_tao":        MIN_TAO,
    }).mappings().all()

    if not rows:
        log.info("No rotation signals detected for epoch %d", current_epoch)
        return 0

    now = datetime.now(timezone.utc)
    records = []
    for r in rows:
        delta_pct = float(r["delta_pct"]) if r["delta_pct"] is not None else None
        prev = float(r["prev_stake_tao"]) if r["prev_stake_tao"] is not None else None

        if prev is None:
            direction = "entering"
        elif delta_pct is not None and delta_pct >= ENTER_PCT:
            direction = "entering"
        else:
            direction = "exiting"

        records.append({
            "epoch_block":     int(r["epoch_block"]),
            "validator_hotkey": r["validator_hotkey"],
            "netuid":           int(r["netuid"]),
            "direction":        direction,
            "stake_tao":        float(r["stake_tao"]) if r["stake_tao"] is not None else None,
            "prev_stake_tao":   prev,
            "delta_tao":        float(r["delta_tao"]) if r["delta_tao"] is not None else None,
            "delta_pct":        round(delta_pct * 100, 4) if delta_pct is not None else None,
            "alpha_rank":       r["alpha_rank"],
            "detected_at":      now,
        })

    # ── 2. Upsert rotation signals ────────────────────────────────────────────
    upsert_count = 0
    for rec in records:
        stmt = (
            pg_insert(_RotationSignal)
            .values(**rec)
            .on_conflict_do_update(
                constraint="uq_rotation_val_netuid_epoch",
                set_={k: rec[k] for k in rec if k not in ("validator_hotkey", "netuid", "epoch_block")},
            )
        )
        session.execute(stmt)
        upsert_count += 1

    session.flush()

    # ── 3. Update subnet_scores.smart_money_exiting ───────────────────────────
    update_sql = text("""
        UPDATE subnet_scores ss
        SET smart_money_exiting = sub.exiting_count
        FROM (
            SELECT netuid, COUNT(*) AS exiting_count
            FROM validator_rotation_signals
            WHERE direction = 'exiting'
              AND alpha_rank <= :top_rank
              AND epoch_block >= :current_epoch - :epoch_blocks * 3
            GROUP BY netuid
        ) sub
        WHERE ss.netuid = sub.netuid
          AND ss.id = (
              SELECT id FROM subnet_scores
              WHERE netuid = ss.netuid
              ORDER BY scored_at DESC
              LIMIT 1
          )
    """)
    session.execute(update_sql, {
        "top_rank":      TOP_RANK,
        "current_epoch": current_epoch,
        "epoch_blocks":  EPOCH_BLOCKS,
    })
    session.flush()

    entering = sum(1 for r in records if r["direction"] == "entering")
    exiting  = sum(1 for r in records if r["direction"] == "exiting")
    log.info(
        "Rotation signals: %d total (%d entering, %d exiting) for epoch %d",
        upsert_count, entering, exiting, current_epoch,
    )
    return upsert_count
