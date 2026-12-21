"""Quick probe — what TAO-level data is available."""
from src.backtest.hybrid_backtest import _engine, load_prices
import os, pandas as pd
from sqlalchemy import text

eng = _engine("localhost", 5432, "tao",
              os.environ.get("POSTGRES_PASSWORD", ""), "tao_fund")

with eng.connect() as c:
    # netuid=0 rows
    r = c.execute(text("SELECT COUNT(*) FROM subnet_pool_snapshots WHERE netuid=0 AND alpha_price_tao > 0")).scalar()
    print(f"netuid=0 rows: {r}")

    # all tables
    tabs = c.execute(text("SELECT table_name FROM information_schema.tables WHERE table_schema='public' ORDER BY table_name")).fetchall()
    print("Tables:", [t[0] for t in tabs])

    # ecosystem TVL per day (sum of all subnet TAO reserves)
    tvl = c.execute(text("""
        SELECT ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS day,
               COUNT(DISTINCT netuid) AS n_subnets,
               SUM(tao_reserve)::bigint AS total_tao
        FROM subnet_pool_snapshots
        WHERE netuid != 0 AND tao_reserve > 0
        GROUP BY 1 ORDER BY 1
        LIMIT 5
    """)).fetchall()
    print("\nEcosystem TVL sample (first 5 days):")
    for row in tvl: print(" ", row)

    # last 5 days
    tvl_last = c.execute(text("""
        SELECT ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS day,
               COUNT(DISTINCT netuid) AS n_subnets,
               SUM(tao_reserve)::bigint AS total_tao
        FROM subnet_pool_snapshots
        WHERE netuid != 0 AND tao_reserve > 0
        GROUP BY 1 ORDER BY 1 DESC
        LIMIT 5
    """)).fetchall()
    print("\nEcosystem TVL sample (last 5 days):")
    for row in tvl_last: print(" ", row)

if __name__ == "__main__":
    pass
