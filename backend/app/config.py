import os
from pathlib import Path

from pydantic import BaseModel, Field


class Settings(BaseModel):
    mongodb_uri: str = "mongodb://localhost:27017"
    mongodb_database: str = "amd_ai_data_hygiene"
    mongodb_source_database: str = "compute_benchmark_dw_synthetic"
    mongodb_hygiene_database: str = "compute_benchmark_hygiene_synthetic"
    masterlist_path: str = "sample_data/MasterList_v3.xlsx"
    masterlist_reference_files: str = ""
    masterlist_manufacturer_aliases: str = ""
    mongodb_server_selection_timeout_ms: int = Field(default=5000, gt=0)
    official_source_domains: str = (
        "amd.com,intel.com,dell.com,aws.amazon.com,"
        "learn.microsoft.com,cloud.google.com"
    )
    source_fetch_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    source_fetch_max_bytes: int = Field(default=2 * 1024 * 1024, gt=0, le=20 * 1024 * 1024)
    source_fetch_retry_attempts: int = Field(default=3, ge=1, le=5)
    source_fetch_rate_limit_seconds: float = Field(default=1.0, ge=0, le=60)
    source_fetch_cache_ttl_seconds: int = Field(default=86400, ge=0)
    source_fetch_user_agent: str = "AMD-MasterList-EvidenceBot/1.0"
    export_directory: str = str(
        Path.home() / ".amd_masterlist_automation" / "exports"
    )


def get_settings() -> Settings:
    return Settings(
        mongodb_uri=os.getenv("MONGODB_URI", "mongodb://localhost:27017"),
        mongodb_database=os.getenv(
            "MONGODB_DATABASE", "amd_ai_data_hygiene"
        ),
        mongodb_source_database=os.getenv(
            "MONGODB_SOURCE_DATABASE", "compute_benchmark_dw_synthetic"
        ),
        mongodb_hygiene_database=os.getenv(
            "MONGODB_HYGIENE_DATABASE", "compute_benchmark_hygiene_synthetic"
        ),
        masterlist_path=os.getenv(
            "MASTERLIST_PATH", "sample_data/MasterList_v3.xlsx"
        ),
        masterlist_reference_files=os.getenv(
            "MASTERLIST_REFERENCE_FILES", ""
        ),
        masterlist_manufacturer_aliases=os.getenv(
            "MASTERLIST_MANUFACTURER_ALIASES", ""
        ),
        mongodb_server_selection_timeout_ms=int(
            os.getenv("MONGODB_SERVER_SELECTION_TIMEOUT_MS", "5000")
        ),
        official_source_domains=os.getenv(
            "OFFICIAL_SOURCE_DOMAINS",
            (
                "amd.com,intel.com,dell.com,aws.amazon.com,"
                "learn.microsoft.com,cloud.google.com"
            ),
        ),
        source_fetch_timeout_seconds=float(
            os.getenv("SOURCE_FETCH_TIMEOUT_SECONDS", "10")
        ),
        source_fetch_max_bytes=int(
            os.getenv("SOURCE_FETCH_MAX_BYTES", str(2 * 1024 * 1024))
        ),
        source_fetch_retry_attempts=int(
            os.getenv("SOURCE_FETCH_RETRY_ATTEMPTS", "3")
        ),
        source_fetch_rate_limit_seconds=float(
            os.getenv("SOURCE_FETCH_RATE_LIMIT_SECONDS", "1")
        ),
        source_fetch_cache_ttl_seconds=int(
            os.getenv("SOURCE_FETCH_CACHE_TTL_SECONDS", "86400")
        ),
        source_fetch_user_agent=os.getenv(
            "SOURCE_FETCH_USER_AGENT",
            "AMD-MasterList-EvidenceBot/1.0",
        ),
        export_directory=os.getenv(
            "MASTERLIST_EXPORT_DIR",
            str(Path.home() / ".amd_masterlist_automation" / "exports"),
        ),
    )
