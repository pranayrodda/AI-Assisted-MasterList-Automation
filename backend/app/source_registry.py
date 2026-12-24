"""Official source registry: kind classification, allowlisting, and seeding."""

from __future__ import annotations

from hashlib import sha256
from typing import Any
from urllib.parse import urlsplit

from pymongo import ASCENDING
from pymongo.database import Database

from .config import Settings
from .masterlist_upload_store import (
    UPLOAD_BATCH_COLLECTION,
    UPLOAD_ENTRIES_COLLECTION,
)
from .source_fetching import (
    SourceFetchError,
    _allowed_domains,
    validate_source_url,
)
from .spec_extraction import get_extractor


SOURCE_REGISTRY_COLLECTION = "source_registry"

KIND_PRODUCT = "product"
KIND_CATALOG = "catalog"
KIND_ANNOUNCEMENT = "announcement"
SOURCE_KINDS = (KIND_PRODUCT, KIND_CATALOG, KIND_ANNOUNCEMENT)

STATUS_ACTIVE = "active"
STATUS_BLOCKED = "blocked"

ADDED_FROM_UPLOADED_REFERENCE_LIST = "uploaded_reference_list"
ADDED_FROM_AMD_CATALOG_CONFIG = "amd_epyc_catalog_config"
ADDED_FROM_AMD_CATALOG_DISCOVERY = "amd_epyc_catalog_discovery"

_ANNOUNCEMENT_SEGMENTS = {
    "blog",
    "blogs",
    "news",
    "newsroom",
    "press-release",
    "press-releases",
}
_ANNOUNCEMENT_MARKERS = (
    "/blog/",
    "/blogs/",
    "/news/",
    "/newsroom/",
    "/press-release",
    "/press-releases/",
    "/announcing",
)
_CATALOG_MARKERS = (
    "/instance-types",
    "/machine-resource/",
    "/machine-types",
    "/general-purpose-machines",
    "/cpu-platforms",
    "/virtual-machines/sizes",
    "/products/servers",
    "/servers",
)
_CATALOG_INDEX_FILES = {"index.html", "index.htm", "index.php"}


def extract_hostname(raw_url: Any) -> str | None:
    if not isinstance(raw_url, str) or not raw_url.strip():
        return None
    try:
        hostname = urlsplit(raw_url.strip()).hostname
    except ValueError:
        return None
    if not hostname:
        return None
    return hostname.rstrip(".").casefold()


def classify_source_kind(raw_url: str) -> str:
    """Classify a URL as product, catalog, or announcement by path shape."""
    try:
        path = urlsplit((raw_url or "").strip()).path or "/"
    except ValueError:
        return KIND_PRODUCT
    lowered = path.casefold()
    segments = [segment for segment in lowered.split("/") if segment]
    if not segments:
        return KIND_CATALOG
    if (
        segments[0] in _ANNOUNCEMENT_SEGMENTS
        or any(marker in lowered for marker in _ANNOUNCEMENT_MARKERS)
    ):
        return KIND_ANNOUNCEMENT
    last_segment = segments[-1]
    if (
        path.endswith("/")
        or any(marker in lowered for marker in _CATALOG_MARKERS)
        or "series" in last_segment
        or last_segment in _CATALOG_INDEX_FILES
    ):
        return KIND_CATALOG
    return KIND_PRODUCT


def registry_id_for(url: str, list_type: str | None) -> str:
    digest = sha256(
        f"{url}|{list_type or ''}".encode("utf-8")
    ).hexdigest()
    return digest[:24]


def _matching_allowed_domain(
    hostname: str,
    configured_domains: str | tuple[str, ...] | list[str],
) -> str | None:
    for candidate in _allowed_domains(configured_domains):
        if hostname == candidate or hostname.endswith(f".{candidate}"):
            return candidate
    return None


def describe_source(
    raw_url: str,
    configured_domains: str | tuple[str, ...] | list[str],
) -> dict[str, Any]:
    """Return allowlist/status facts for a raw source URL."""
    stripped = raw_url.strip() if isinstance(raw_url, str) else ""
    hostname = extract_hostname(stripped)
    if not stripped or hostname is None:
        return {
            "url": stripped,
            "domain": "",
            "hostname": "",
            "allowlisted": False,
            "status": STATUS_BLOCKED,
            "block_reason": "invalid_url",
        }
    allowed_domain = _matching_allowed_domain(hostname, configured_domains)
    if allowed_domain is None:
        return {
            "url": stripped,
            "domain": hostname,
            "hostname": hostname,
            "allowlisted": False,
            "status": STATUS_BLOCKED,
            "block_reason": "domain_not_allowed",
        }
    try:
        validated = validate_source_url(stripped, configured_domains)
    except SourceFetchError as exc:
        return {
            "url": stripped,
            "domain": allowed_domain,
            "hostname": hostname,
            "allowlisted": True,
            "status": STATUS_BLOCKED,
            "block_reason": exc.category,
        }
    return {
        "url": validated.canonical_url,
        "domain": validated.domain,
        "hostname": validated.hostname,
        "allowlisted": True,
        "status": STATUS_ACTIVE,
        "block_reason": None,
    }


def build_source_document(
    raw_url: str,
    list_type: str | None,
    *,
    kind: str | None = None,
    added_from: str,
    configured_domains: str | tuple[str, ...] | list[str],
    force_block_reason: str | None = None,
) -> dict[str, Any]:
    described = describe_source(raw_url, configured_domains)
    allowlisted = bool(described["allowlisted"])
    status = described["status"]
    block_reason = described["block_reason"]
    if force_block_reason:
        status = STATUS_BLOCKED
        block_reason = force_block_reason
    resolved_kind = kind or classify_source_kind(described["url"])
    extractor_name = None
    if (
        allowlisted
        and status == STATUS_ACTIVE
        and resolved_kind == KIND_PRODUCT
    ):
        extractor = get_extractor(described["domain"], list_type)
        if extractor is not None:
            extractor_name = extractor.name
    return {
        "registry_id": registry_id_for(described["url"], list_type),
        "url": described["url"],
        "domain": described["domain"],
        "hostname": described["hostname"],
        "kind": resolved_kind,
        "list_type": list_type,
        "allowlisted": allowlisted,
        "extractor": extractor_name,
        "added_from": added_from,
        "status": status,
        "block_reason": block_reason,
    }


def ensure_source_registry_indexes(database: Database) -> None:
    registry = database[SOURCE_REGISTRY_COLLECTION]
    registry.create_index("registry_id", unique=True)
    registry.create_index([("domain", ASCENDING), ("kind", ASCENDING)])
    registry.create_index("list_type")


def register_source(
    database: Database,
    raw_url: str,
    *,
    list_type: str | None,
    added_from: str,
    configured_domains: str | tuple[str, ...] | list[str],
    kind: str | None = None,
    force_block_reason: str | None = None,
) -> dict[str, Any]:
    document = build_source_document(
        raw_url,
        list_type,
        kind=kind,
        added_from=added_from,
        configured_domains=configured_domains,
        force_block_reason=force_block_reason,
    )
    database[SOURCE_REGISTRY_COLLECTION].update_one(
        {"registry_id": document["registry_id"]},
        {"$set": document},
        upsert=True,
    )
    return document


def summarize_registry_documents(
    documents: list[dict[str, Any]],
) -> dict[str, Any]:
    by_kind = {kind: 0 for kind in SOURCE_KINDS}
    by_status: dict[str, int] = {STATUS_ACTIVE: 0, STATUS_BLOCKED: 0}
    by_list_type: dict[str, int] = {}
    by_domain: dict[str, int] = {}
    by_extractor: dict[str, int] = {}
    by_block_reason: dict[str, int] = {}
    allowlisted = 0
    for document in documents:
        kind = document.get("kind")
        by_kind[kind] = by_kind.get(kind, 0) + 1
        status = document.get("status")
        by_status[status] = by_status.get(status, 0) + 1
        list_type = document.get("list_type") or "unknown"
        by_list_type[list_type] = by_list_type.get(list_type, 0) + 1
        domain = document.get("domain") or "unknown"
        by_domain[domain] = by_domain.get(domain, 0) + 1
        extractor = document.get("extractor") or "none"
        by_extractor[extractor] = by_extractor.get(extractor, 0) + 1
        block_reason = document.get("block_reason")
        if block_reason:
            by_block_reason[block_reason] = (
                by_block_reason.get(block_reason, 0) + 1
            )
        if document.get("allowlisted"):
            allowlisted += 1
    return {
        "total": len(documents),
        "allowlisted": allowlisted,
        "blocked": by_status.get(STATUS_BLOCKED, 0),
        "by_kind": dict(sorted(by_kind.items())),
        "by_status": dict(sorted(by_status.items())),
        "by_list_type": dict(sorted(by_list_type.items())),
        "by_domain": dict(sorted(by_domain.items())),
        "by_extractor": dict(sorted(by_extractor.items())),
        "by_block_reason": dict(sorted(by_block_reason.items())),
    }


def seed_source_registry(
    database: Database,
    settings: Settings,
    *,
    entries: list[dict[str, Any]] | None = None,
    batches: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Seed the registry from the source URL columns of uploaded reference lists."""
    if entries is None:
        entries = list(database[UPLOAD_ENTRIES_COLLECTION].find({}))
    if batches is None:
        batches = list(database[UPLOAD_BATCH_COLLECTION].find({}))
    batch_labels: dict[str, str] = {}
    for batch in batches:
        batch_id = batch.get("batch_id")
        if not isinstance(batch_id, str) or not batch_id:
            continue
        filename = batch.get("filename")
        batch_labels[batch_id] = (
            filename.strip()
            if isinstance(filename, str) and filename.strip()
            else batch_id
        )
    grouped: dict[tuple[str, str | None], set[str]] = {}
    for entry in entries:
        source_url = entry.get("source_url")
        if not isinstance(source_url, str) or not source_url.strip():
            continue
        list_type = (
            entry.get("list_type")
            if isinstance(entry.get("list_type"), str)
            else None
        )
        labels = grouped.setdefault((source_url.strip(), list_type), set())
        batch_id = entry.get("batch_id")
        if isinstance(batch_id, str) and batch_id:
            labels.add(batch_labels.get(batch_id, batch_id))
    documents_by_id: dict[str, dict[str, Any]] = {}
    for (url, list_type), labels in sorted(
        grouped.items(),
        key=lambda item: (item[0][0], item[0][1] or ""),
    ):
        added_from = ADDED_FROM_UPLOADED_REFERENCE_LIST
        if labels:
            added_from = (
                f"{ADDED_FROM_UPLOADED_REFERENCE_LIST}:"
                f"{'+'.join(sorted(labels))}"
            )
        document = build_source_document(
            url,
            list_type,
            added_from=added_from,
            configured_domains=settings.official_source_domains,
        )
        documents_by_id[document["registry_id"]] = document
    registry = database[SOURCE_REGISTRY_COLLECTION]
    for document in documents_by_id.values():
        registry.update_one(
            {"registry_id": document["registry_id"]},
            {"$set": document},
            upsert=True,
        )
    return summarize_registry_documents(list(documents_by_id.values()))


def summarize_source_registry(database: Database) -> dict[str, Any]:
    documents = list(database[SOURCE_REGISTRY_COLLECTION].find({}))
    return summarize_registry_documents(documents)


__all__ = [
    "ADDED_FROM_AMD_CATALOG_CONFIG",
    "ADDED_FROM_AMD_CATALOG_DISCOVERY",
    "ADDED_FROM_UPLOADED_REFERENCE_LIST",
    "KIND_ANNOUNCEMENT",
    "KIND_CATALOG",
    "KIND_PRODUCT",
    "SOURCE_KINDS",
    "SOURCE_REGISTRY_COLLECTION",
    "STATUS_ACTIVE",
    "STATUS_BLOCKED",
    "build_source_document",
    "classify_source_kind",
    "describe_source",
    "ensure_source_registry_indexes",
    "extract_hostname",
    "register_source",
    "registry_id_for",
    "seed_source_registry",
    "summarize_registry_documents",
    "summarize_source_registry",
]
