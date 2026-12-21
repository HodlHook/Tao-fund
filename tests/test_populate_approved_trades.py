from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.backtest.populate_approved_trades import load_trade_rows


class PopulateApprovedTradesTests(unittest.TestCase):
    def test_approved_loader_computes_return_from_pnl_and_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "approved.csv"
            csv_path.write_text(
                "strategy,netuid,entry_date,exit_date,entry_price,exit_price,size_tao,pnl,return_pct,status,exit_reason\n"
                "C1,96,2025-10-09,2026-04-19,0.00243216,2.92902522,0.5,601.64500465,1203.290009,Open,STILL_OPEN\n",
                encoding="utf-8",
            )
            rows = load_trade_rows(csv_path=csv_path, include_c=False)
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0]["return_pct"], 1203.2900093, places=6)

    def test_loader_merges_strategy_c_vectorbt_csv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            approved = Path(tmp) / "approved.csv"
            c_csv = Path(tmp) / "strategy_c_trades.csv"
            approved.write_text(
                "strategy,netuid,entry_date,exit_date,entry_price,exit_price,size_tao,pnl,return_pct,status,exit_reason\n"
                "A,1,2025-01-01,2025-01-02,1.0,1.1,1.0,0.1,0.1,Closed,TRAIL_STOP\n",
                encoding="utf-8",
            )
            c_csv.write_text(
                "Column,Entry Timestamp,Exit Timestamp,Avg Entry Price,Avg Exit Price,Return,PnL,Status\n"
                "90,2025-03-01,2025-03-10,0.1,1.338,12.38,3.095,Closed\n",
                encoding="utf-8",
            )
            rows = load_trade_rows(csv_path=approved, include_c=True, c_csv_path=c_csv)
        self.assertEqual([r["strategy"] for r in rows], ["A", "C"])
        self.assertEqual(rows[1]["size_tao"], 0.5)
        self.assertAlmostEqual(rows[1]["pnl"], 6.19)
        self.assertAlmostEqual(rows[1]["return_pct"], 12.38)


if __name__ == "__main__":
    unittest.main()
