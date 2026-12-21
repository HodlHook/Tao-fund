"""One-time migration: create the backtest_trades table."""
from src.db.connection import engine
from src.db.models import BacktestTrade, Base

if __name__ == "__main__":
    Base.metadata.create_all(bind=engine, tables=[BacktestTrade.__table__])
    print("backtest_trades table created (or already exists).")
