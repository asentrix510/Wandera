from fastapi import FastAPI

from app.api.routes.auth import router as auth_router
from app.api.routes.content_sources import router as content_sources_router
from app.api.routes.health import router as health_router
from app.api.routes.place_resolution import router as place_resolution_router
from app.core.config import settings


def create_app() -> FastAPI:
    app = FastAPI(title=settings.app_name)
    app.include_router(health_router, prefix=settings.api_v1_prefix, tags=["health"])
    app.include_router(auth_router, prefix=settings.api_v1_prefix)
    app.include_router(content_sources_router, prefix=settings.api_v1_prefix)
    app.include_router(place_resolution_router, prefix=settings.api_v1_prefix)
    return app


app = create_app()
