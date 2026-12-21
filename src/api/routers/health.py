from fastapi import APIRouter
from sqlalchemy import text

from src.api.schemas import HealthResponse
from src.db.connection import get_session

router = APIRouter()


@router.get("/health", response_model=HealthResponse)
def health():
    try:
        with get_session() as session:
            latest_block = session.execute(
                text("SELECT MAX(block_number) FROM subnet_pool_snapshots")
            ).scalar()
            latest_scored = session.execute(
                text("SELECT MAX(scored_at) FROM subnet_scores")
            ).scalar()
        db_status = "ok"
    except Exception as exc:
        return HealthResponse(status="degraded", db=str(exc),
                              latest_block=None, latest_scored_at=None)

    return HealthResponse(
        status="ok",
        db=db_status,
        latest_block=int(latest_block) if latest_block else None,
        latest_scored_at=str(latest_scored) if latest_scored else None,
    )
