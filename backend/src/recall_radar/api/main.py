"""FastAPI entry point. Run locally with:  uv run uvicorn recall_radar.api.main:app --reload

How the pieces fit:
    middleware.py   request ID + access log on every request
    errors.py       one error shape, ApiError for routes to raise
    deps.py         DbSession, CurrentUser, OptionalUser for routes to declare
    routes/*.py     one router per area, all mounted under /api/v1 below
"""

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from recall_radar import __version__
from recall_radar.api.errors import register_error_handlers
from recall_radar.api.middleware import RequestContextMiddleware
from recall_radar.api.routes import auth, health, items, matches, recalls
from recall_radar.config import get_settings
from recall_radar.log_config import configure_logging

# Add a new area: create routes/<area>.py with `router = APIRouter(prefix="/<area>")`, add it here.
api_v1 = APIRouter(prefix="/api/v1")
api_v1.include_router(auth.router)
api_v1.include_router(items.router)
api_v1.include_router(recalls.router)
api_v1.include_router(matches.router)


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title="Recall Radar API",
        version=__version__,
        description="Find out if anything you own has been recalled.",
    )
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )
    register_error_handlers(app)

    app.include_router(health.router)  # /healthz stays at the root for load balancers
    app.include_router(api_v1)
    return app


app = create_app()
