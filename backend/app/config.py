import os
from pathlib import Path

from pydantic import BaseModel, Field


DEFAULT_AMD_EPYC_CATALOG_URLS = ",".join(
    "https://www.amd.com/en/products/processors/server/epyc/"
    f"{series}-series.html"
    for series in ("4004", "4005", "7002", "7003", "8004", "8005", "9004", "9005")
)

CATALOG_TOOL_NAME = "MasterList-Catalog-Discovery"
CATALOG_TOOL_VERSION = "1.0"
DEFAULT_CATALOG_CONTACT_ADDRESS = "masterlist-automation@example.invalid"


def default_catalog_user_agent(contact_address: str) -> str:
    """Honest tool identifier: tool name, version, and a contact address."""
    contact = (contact_address or "").strip()
    if contact:
        return f"{CATALOG_TOOL_NAME}/{CATALOG_TOOL_VERSION} (+contact: {contact})"
    return f"{CATALOG_TOOL_NAME}/{CATALOG_TOOL_VERSION}"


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
        "pricing.us-east-1.amazonaws.com,learn.microsoft.com,cloud.google.com"
    )
    source_fetch_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    source_fetch_max_bytes: int = Field(default=2 * 1024 * 1024, gt=0, le=20 * 1024 * 1024)
    source_fetch_retry_attempts: int = Field(default=3, ge=1, le=5)
    source_fetch_rate_limit_seconds: float = Field(default=1.0, ge=0, le=60)
    source_fetch_cache_ttl_seconds: int = Field(default=86400, ge=0)
    source_fetch_user_agent: str = "AMD-MasterList-EvidenceBot/1.0"
    catalog_contact_address: str = DEFAULT_CATALOG_CONTACT_ADDRESS
    catalog_user_agent: str = default_catalog_user_agent(
        DEFAULT_CATALOG_CONTACT_ADDRESS
    )
    amd_epyc_catalog_urls: str = DEFAULT_AMD_EPYC_CATALOG_URLS
    export_directory: str = str(
        Path.home() / ".amd_masterlist_automation" / "exports"
    )
    masterlist_artifact_dir: str = str(
        Path.home() / ".amd_masterlist_automation" / "masterlist_versions"
    )
    scheduler_enabled: bool = False
    scheduler_hour: int = Field(default=2, ge=0, le=23)
    scheduler_minute: int = Field(default=0, ge=0, le=59)
    scheduler_timezone: str = ""
    aws_ec2_pricing_region: str = "us-east-1"
    aws_ec2_pricing_url: str = ""
    aws_ec2_max_rows_scanned: int = Field(default=500000, ge=1)
    aws_ec2_max_instances: int = Field(default=500, ge=1, le=5000)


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
                "pricing.us-east-1.amazonaws.com,learn.microsoft.com,cloud.google.com"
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
        catalog_contact_address=os.getenv(
            "CATALOG_CONTACT_ADDRESS",
            DEFAULT_CATALOG_CONTACT_ADDRESS,
        ),
        catalog_user_agent=(
            os.getenv("CATALOG_USER_AGENT", "").strip()
            or default_catalog_user_agent(
                os.getenv(
                    "CATALOG_CONTACT_ADDRESS",
                    DEFAULT_CATALOG_CONTACT_ADDRESS,
                )
            )
        ),
        amd_epyc_catalog_urls=os.getenv(
            "AMD_EPYC_CATALOG_URLS",
            DEFAULT_AMD_EPYC_CATALOG_URLS,
        ),
        export_directory=os.getenv(
            "MASTERLIST_EXPORT_DIR",
            str(Path.home() / ".amd_masterlist_automation" / "exports"),
        ),
        masterlist_artifact_dir=os.getenv(
            "MASTERLIST_ARTIFACT_DIR",
            str(
                Path.home()
                / ".amd_masterlist_automation"
                / "masterlist_versions"
            ),
        ),
        scheduler_enabled=os.getenv("MASTERLIST_SCHEDULER_ENABLED", "")
        .strip()
        .casefold()
        in {"1", "true", "yes", "on"},
        scheduler_hour=int(os.getenv("MASTERLIST_SCHEDULER_HOUR", "2")),
        scheduler_minute=int(os.getenv("MASTERLIST_SCHEDULER_MINUTE", "0")),
        scheduler_timezone=os.getenv("MASTERLIST_SCHEDULER_TIMEZONE", "").strip(),
        aws_ec2_pricing_region=os.getenv("AWS_EC2_PRICING_REGION", "us-east-1").strip() or "us-east-1",
        aws_ec2_pricing_url=os.getenv("AWS_EC2_PRICING_URL", "").strip(),
        aws_ec2_max_rows_scanned=int(os.getenv("AWS_EC2_MAX_ROWS_SCANNED", "500000")),
        aws_ec2_max_instances=int(os.getenv("AWS_EC2_MAX_INSTANCES", "500")),
    )
