import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, status
from pymongo.errors import PyMongoError
from fastapi.staticfiles import StaticFiles

from .config import Settings, get_settings
from .database.mongodb import (
    close_mongo_client,
    get_mongo_client,
    is_local_mongodb_uri,
    ping_database,
)
from .masterlist_analyzer import (
    FIELD_REFERENCE_KEYS,
    SYNTHETIC_DATABASE,
    generate_gap_report,
)
from .masterlist_suggestions import generate_suggestion_report

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    close_mongo_client()


app = FastAPI(
    title="AMD AI-Assisted MasterList Automation",
    description=(
        "Read-only MasterList gap analysis and candidate suggestions for "
        "synthetic EPWD benchmark data."
    ),
    lifespan=lifespan,
)

FRONTEND_DIRECTORY = Path(__file__).resolve().parents[2] / "frontend"
app.mount(
    "/ui",
    StaticFiles(directory=FRONTEND_DIRECTORY, html=True),
    name="cpu-run-desk",
)


@app.get("/health", tags=["health"])
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/db", tags=["health"])
def database_health_check() -> dict[str, str]:
    try:
        ping_database()
    except (PyMongoError, ValueError) as exc:
        logger.exception("MongoDB health check failed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MongoDB is unavailable",
        ) from exc

    return {"status": "ok", "database": "connected"}


def _local_synthetic_database() -> tuple[Any, Settings]:
    settings = get_settings()
    if settings.mongodb_source_database != SYNTHETIC_DATABASE:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Refusing to analyze a database other than the synthetic source.",
        )
    if not is_local_mongodb_uri(settings.mongodb_uri):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Refusing to connect to a non-local MongoDB server.",
        )
    return get_mongo_client()[SYNTHETIC_DATABASE], settings


@app.get("/masterlist/gaps", tags=["masterlist"])
def masterlist_gaps(
    collection: str,
    field_path: str,
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict[str, Any]:
    if (collection, field_path) not in FIELD_REFERENCE_KEYS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Collection or field_path is not in the analyzer allowlist.",
        )

    try:
        database, settings = _local_synthetic_database()
        return generate_gap_report(
            database,
            collection,
            field_path,
            limit,
            masterlist_path=Path(settings.masterlist_path),
        )
    except PyMongoError as exc:
        logger.exception("MasterList gap analysis failed to read MongoDB")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Synthetic MongoDB source is unavailable.",
        ) from exc
    except (OSError, ValueError) as exc:
        logger.exception("MasterList gap analysis failed to load references")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MasterList reference data could not be loaded.",
        ) from exc


@app.get("/masterlist/suggestions", tags=["masterlist"])
def masterlist_suggestions(
    collection: str,
    field_path: str,
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict[str, Any]:
    if (collection, field_path) not in FIELD_REFERENCE_KEYS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Collection or field_path is not in the analyzer allowlist.",
        )
    try:
        database, settings = _local_synthetic_database()
        return generate_suggestion_report(
            database,
            collection,
            field_path,
            limit,
            masterlist_path=Path(settings.masterlist_path),
        )
    except PyMongoError as exc:
        logger.exception("MasterList suggestions failed to read MongoDB")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Synthetic MongoDB source is unavailable.",
        ) from exc
    except (OSError, ValueError) as exc:
        logger.exception("MasterList suggestions failed to load references")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MasterList reference data could not be loaded.",
        ) from exc
