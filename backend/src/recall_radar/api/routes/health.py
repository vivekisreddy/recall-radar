from fastapi import APIRouter, Response, status
from sqlalchemy import text

from recall_radar import __version__
from recall_radar.api.deps import DbSession
from recall_radar.api.schemas import Health

router = APIRouter(tags=["ops"])


@router.get("/healthz", response_model=Health)
def healthz(response: Response, db: DbSession) -> Health:
    """Liveness + database check. Load balancers and uptime monitors hit this."""
    try:
        db.execute(text("SELECT 1"))
        database = "ok"
    except Exception:
        database = "unreachable"
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return Health(
        status="ok" if database == "ok" else "degraded", database=database, version=__version__
    )
