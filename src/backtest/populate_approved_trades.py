"""
Load approved_strategy_trades.csv into backtest_trades.

This is the chart-safe loader for the approved stack.

Usage:
  python -m src.backtest.populate_approved_trades
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from src.db.models import BacktestTrade, Base

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)

CSV_PATH = Path("data/backtest/approved_strategy_trades.csv")
C_TRADES_PATH = Path("data/backtest/strategy_c_trades.csv")
C_SIZE_TAO = 0.5


def _database_url() -> str:
    if "DATABASE_URL" in os.environ:
        return os.environ["DATABASE_URL"]
    return str(URL.create(
        "postgresql",
        username="tao",
        password=os.environ.get("POSTGRES_PASSWORD", ""),
        host="localhost",
        port=5432,
        database="tao_fund",
    ))


def _clean_date(value) -> object | None:
    if pd.isna(value) or not str(value).strip():
        return None
    return pd.Timestamp(value).date()


def _clean_float(value) -> float | None:
    if pd.isna(value) or not str(value).strip():
        return None
    return float(value)


def _return_from_pnl(pnl: float | None, size_tao: float) -> float | None:
    if pnl is None or size_tao == 0:
        return None
    return pnl / size_tao


def _approved_row_to_trade(row) -> dict:
    size_tao = float(row["size_tao"])
    pnl = _clean_float(row["pnl"])
    realized_tao = _clean_float(row["realized_tao"]) if "realized_tao" in row else 0.0
    partial_take_profit = (
        str(row["partial_take_profit"]).strip().lower() == "true"
        if "partial_take_profit" in row and not pd.isna(row["partial_take_profit"])
        else False
    )
    return {
        "strategy": str(row["strategy"]),
        "netuid": int(row["netuid"]),
        "entry_date": _clean_date(row["entry_date"]),
        "exit_date": _clean_date(row["exit_date"]),
        "entry_price": float(row["entry_price"]),
        "exit_price": _clean_float(row["exit_price"]),
        "size_tao": size_tao,
        "pnl": pnl,
        # Store decimal return consistently. CSV return_pct has had mixed units;
        # pnl/size_tao is the source of truth for portfolio math.
        "return_pct": _return_from_pnl(pnl, size_tao),
        "status": str(row["status"]),
        "realized_tao": realized_tao or 0.0,
        "remaining_alpha_qty": (size_tao / float(row["entry_price"]) * 0.5) if partial_take_profit else None,
        "partial_take_profit": partial_take_profit,
        "partial_take_profit_date": None,
        "partial_take_profit_price": None,
    }


def _strategy_c_row_to_trade(row, size_tao: float = C_SIZE_TAO) -> dict:
    realized_return = _clean_float(row["Return"]) if "Return" in row else None
    pnl = (realized_return * size_tao) if realized_return is not None else _clean_float(row["PnL"])
    return {
        "strategy": "C",
        "netuid": int(row["Column"]),
        "entry_date": _clean_date(row["Entry Timestamp"]),
        "exit_date": _clean_date(row["Exit Timestamp"]),
        "entry_price": float(row["Avg Entry Price"]),
        "exit_price": _clean_float(row["Avg Exit Price"]),
        "size_tao": size_tao,
        "pnl": pnl,
        "return_pct": realized_return if realized_return is not None else _return_from_pnl(pnl, size_tao),
        "status": str(row["Status"]),
        "realized_tao": 0.0,
        "remaining_alpha_qty": None,
        "partial_take_profit": False,
        "partial_take_profit_date": None,
        "partial_take_profit_price": None,
    }


def load_trade_rows(
    csv_path: Path = CSV_PATH,
    include_c: bool = True,
    c_csv_path: Path = C_TRADES_PATH,
) -> list[dict]:
    if not csv_path.exists():
        log.error("CSV not found: %s", csv_path)
        sys.exit(1)

    df = pd.read_csv(csv_path)
    rows = [_approved_row_to_trade(row) for _, row in df.iterrows()]

    if include_c:
        if c_csv_path.exists():
            c_df = pd.read_csv(c_csv_path)
            rows.extend(_strategy_c_row_to_trade(row) for _, row in c_df.iterrows())
            log.info("Loaded %d Strategy C trades from %s", len(c_df), c_csv_path)
        else:
            log.warning("Strategy C CSV not found at %s. Run strategy_c_backtest before approved sync.", c_csv_path)

    return rows


def run(
    csv_path: Path = CSV_PATH,
    replace: bool = True,
    include_c: bool = True,
    c_csv_path: Path = C_TRADES_PATH,
) -> None:
    engine = create_engine(_database_url(), pool_pre_ping=True)
    Base.metadata.create_all(bind=engine, tables=[BacktestTrade.__table__])

    rows = load_trade_rows(csv_path=csv_path, include_c=include_c, c_csv_path=c_csv_path)
    log.info("Loaded %d approved trades from %s", len(rows), csv_path)

    with engine.begin() as conn:
        if replace:
            # Keep execution-ledger audit rows intact. The FK is ON DELETE SET NULL,
            # so replacing generated backtest rows should not erase approvals/fills.
            conn.execute(text("DELETE FROM backtest_trades"))

        inserted = 0
        for row in rows:
            result = conn.execute(text("""
                INSERT INTO backtest_trades
                    (strategy, netuid, entry_date, exit_date, entry_price, exit_price,
                     size_tao, pnl, return_pct, status, realized_tao,
                     remaining_alpha_qty, partial_take_profit,
                     partial_take_profit_date, partial_take_profit_price)
                VALUES
                    (:strategy, :netuid, :entry_date, :exit_date, :entry_price, :exit_price,
                     :size_tao, :pnl, :return_pct, :status, :realized_tao,
                     :remaining_alpha_qty, :partial_take_profit,
                     :partial_take_profit_date, :partial_take_profit_price)
                ON CONFLICT ON CONSTRAINT uq_bt_strategy_netuid_entry
                DO UPDATE SET
                    exit_date = EXCLUDED.exit_date,
                    entry_price = EXCLUDED.entry_price,
                    exit_price = EXCLUDED.exit_price,
                    size_tao = EXCLUDED.size_tao,
                    pnl = EXCLUDED.pnl,
                    return_pct = EXCLUDED.return_pct,
                    status = EXCLUDED.status,
                    realized_tao = EXCLUDED.realized_tao,
                    remaining_alpha_qty = EXCLUDED.remaining_alpha_qty,
                    partial_take_profit = EXCLUDED.partial_take_profit,
                    partial_take_profit_date = EXCLUDED.partial_take_profit_date,
                    partial_take_profit_price = EXCLUDED.partial_take_profit_price
            """), {
                "strategy": row["strategy"],
                "netuid": row["netuid"],
                "entry_date": row["entry_date"],
                "exit_date": row["exit_date"],
                "entry_price": row["entry_price"],
                "exit_price": row["exit_price"],
                "size_tao": row["size_tao"],
                "pnl": row["pnl"],
                "return_pct": row["return_pct"],
                "status": row["status"],
                "realized_tao": row["realized_tao"],
                "remaining_alpha_qty": row["remaining_alpha_qty"],
                "partial_take_profit": row["partial_take_profit"],
                "partial_take_profit_date": row["partial_take_profit_date"],
                "partial_take_profit_price": row["partial_take_profit_price"],
            })
            inserted += result.rowcount

    log.info("Approved chart sync complete. Rows touched: %d", inserted)


def main() -> None:
    parser = argparse.ArgumentParser(description="Populate backtest_trades from approved strategy CSV")
    parser.add_argument("--csv-path", default=str(CSV_PATH))
    parser.add_argument("--c-csv-path", default=str(C_TRADES_PATH))
    parser.add_argument("--append", action="store_true", help="Append/upsert instead of truncating first")
    parser.add_argument("--no-c", action="store_true", help="Do not merge Strategy C trades")
    args = parser.parse_args()
    run(
        csv_path=Path(args.csv_path),
        replace=not args.append,
        include_c=not args.no_c,
        c_csv_path=Path(args.c_csv_path),
    )


if __name__ == "__main__":
    main()
