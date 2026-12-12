"""AUditor FastAPI application entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import cases, documents, exports, extraction, health, phase3
from app.config import settings
from app.db.init_db import init_db


def ensure_storage_directories() -> None:
    """Create local workspace storage folders if missing."""
    settings.STORAGE_ROOT.mkdir(parents=True, exist_ok=True)
    for subdir in ("uploads", "pages", "crops", "exports", "cache"):
        (settings.STORAGE_ROOT / subdir).mkdir(parents=True, exist_ok=True)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ensure_storage_directories()
    init_db()
    yield


def create_app() -> FastAPI:
    application = FastAPI(
        title=f"{settings.APP_NAME} API",
        version="0.1.0-phase1",
        description=(
            "AUditor — AI-Powered IPO Note and Investment Working Automation "
            "(AU Small Finance Bank DCM / AUreka UC2)."
        ),
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    application.include_router(health.router)
    application.include_router(cases.router)
    application.include_router(documents.router)
    application.include_router(extraction.router)
    application.include_router(phase3.router)
    application.include_router(exports.router)
    return application


app = create_app()
