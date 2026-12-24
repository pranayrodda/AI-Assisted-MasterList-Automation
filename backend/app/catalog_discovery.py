"""Deterministic AMD EPYC catalog adapter and product evidence collection."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

from pymongo.database import Database

from .config import Settings
from .source_fetch_service import SNAPSHOT_COLLECTION
from .source_fetching import (
    PARSER_VERSION,
    FetchedPage,
    OfficialSourceFetcher,
    SourceFetchError,
    validate_source_url,
)
from .source_registry import (
    ADDED_FROM_AMD_CATALOG_CONFIG,
    ADDED_FROM_AMD_CATALOG_DISCOVERY,
    KIND_CATALOG,
    KIND_PRODUCT,
    STATUS_ACTIVE,
    register_source,
)
from .spec_extraction import (
    AttributeEvidence,
    ExtractionResult,
    SnapshotDocument,
    SpecificationExtractor,
    get_extractor,
    run_extractor,
    validate_attribute_evidence,
)
from .spec_extraction.amd_cpu import AmdCpuExtractor
from .spec_extraction.units import clean_display_text, extract_sku_tokens


LIST_TYPE_CPU = "CPU"
_AMD_DOMAIN = "amd.com"
_AMD_PRODUCT_SLUG_RE = re.compile(
    r"^amd-epyc-([a-z0-9]+)\.html?$",
    re.IGNORECASE,
)


def sku_identity_key(value: Any) -> tuple[str | None, str | None]:
    """Return (single SKU token, None) or (None, reason). Exact match only."""
    if not isinstance(value, str) or not value.strip():
        return None, "model_missing"
    tokens = extract_sku_tokens(value)
    if not tokens:
        return None, "model_has_no_sku"
    if len(tokens) > 1:
        return None, "ambiguous_model_identity"
    return next(iter(tokens)), None


@dataclass(frozen=True)
class CatalogProduct:
    url: str
    model: str
    model_key: str | None
    catalog_urls: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "model": self.model,
            "model_key": self.model_key,
            "catalog_urls": list(self.catalog_urls),
        }

    @classmethod
    def from_document(cls, document: dict[str, Any]) -> "CatalogProduct":
        url = str(document.get("url") or "").strip()
        model = clean_display_text(document.get("model") or "")
        stored_key = document.get("model_key")
        if isinstance(stored_key, str) and stored_key:
            model_key: str | None = stored_key
        else:
            model_key = sku_identity_key(model)[0]
        raw_catalog_urls = document.get("catalog_urls")
        catalog_urls = (
            tuple(str(item) for item in raw_catalog_urls if isinstance(item, str))
            if isinstance(raw_catalog_urls, list)
            else ()
        )
        return cls(
            url=url,
            model=model,
            model_key=model_key,
            catalog_urls=catalog_urls,
        )


@dataclass(frozen=True)
class ProductEvidence:
    product: CatalogProduct
    snapshot_id: str | None
    snapshot_hash: str
    source_url: str
    final_url: str | None
    extraction_document: dict[str, Any] | None
    error_reason: str | None


@dataclass(frozen=True)
class CatalogDiscoveryResult:
    catalog_sources: list[dict[str, Any]]
    products: list[CatalogProduct]
    failures: list[dict[str, Any]]
    snapshots_fetched: int
    snapshots_reused: int


class _CatalogHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.data_json_values: list[str] = []
        self.anchors: list[tuple[str, str]] = []
        self._anchor_href: str | None = None
        self._anchor_parts: list[str] = []

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        attr_map = {
            key.casefold(): (value or "")
            for key, value in attrs
        }
        if tag.casefold() == "a" and attr_map.get("href"):
            self._anchor_href = attr_map["href"]
            self._anchor_parts = []
        data_json = attr_map.get("data-json")
        if data_json and data_json.strip():
            self.data_json_values.append(data_json)

    def handle_data(self, data: str) -> None:
        if self._anchor_href is not None:
            self._anchor_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.casefold() == "a" and self._anchor_href is not None:
            self.anchors.append(
                (self._anchor_href, "".join(self._anchor_parts))
            )
            self._anchor_href = None
            self._anchor_parts = []


def parse_catalog_urls(configured: str) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    for part in (configured or "").split(","):
        candidate = part.strip()
        if not candidate:
            continue
        key = candidate.casefold()
        if key in seen:
            continue
        seen.add(key)
        urls.append(candidate)
    return urls


def _model_from_item(item: dict[str, Any]) -> str | None:
    elements = item.get("elements")
    if isinstance(elements, dict):
        name = elements.get("name")
        if isinstance(name, dict):
            for field in ("value", "displayValue", "formatValue"):
                candidate = name.get(field)
                if isinstance(candidate, str) and candidate.strip():
                    cleaned = clean_display_text(candidate)
                    if cleaned:
                        return cleaned
    for field in ("title", "description"):
        candidate = item.get(field)
        if isinstance(candidate, str) and candidate.strip():
            cleaned = clean_display_text(candidate)
            if extract_sku_tokens(cleaned):
                return cleaned
    return None


def _product_url_from_item(
    item: dict[str, Any],
    catalog_url: str,
) -> str | None:
    pages = item.get("productPages")
    value: str | None = None
    if isinstance(pages, dict):
        preferred = pages.get("en")
        if isinstance(preferred, str) and preferred.strip():
            value = preferred.strip()
        else:
            for key in sorted(pages):
                candidate = pages[key]
                if isinstance(candidate, str) and candidate.strip():
                    value = candidate.strip()
                    break
    elif isinstance(pages, str) and pages.strip():
        value = pages.strip()
    if value is None:
        return None
    return urljoin(catalog_url, value)


def _product_from_anchor(
    product_url: str,
    anchor_text: str,
    configured_domains: str | tuple[str, ...] | list[str],
) -> tuple[str, str] | None:
    try:
        validated = validate_source_url(product_url, configured_domains)
    except SourceFetchError:
        return None
    if validated.domain != _AMD_DOMAIN:
        return None
    path = urlsplit(validated.canonical_url).path
    if "/epyc/" not in path.casefold():
        return None
    filename = path.rsplit("/", 1)[-1]
    match = _AMD_PRODUCT_SLUG_RE.fullmatch(filename)
    if not match:
        return None
    slug_sku = match.group(1).casefold()
    cleaned_text = clean_display_text(anchor_text or "")
    text_tokens = extract_sku_tokens(cleaned_text)
    if text_tokens:
        if text_tokens != {slug_sku}:
            return None
        return cleaned_text, validated.canonical_url
    return f"AMD EPYC {slug_sku.upper()}", validated.canonical_url


def parse_catalog_products(
    html_text: str,
    catalog_url: str,
    configured_domains: str | tuple[str, ...] | list[str],
) -> list[CatalogProduct]:
    """Discover AMD EPYC product URLs and canonical model names from a catalog page."""
    parser = _CatalogHtmlParser()
    try:
        parser.feed(html_text or "")
        parser.close()
    except Exception:  # noqa: BLE001 - malformed HTML must not abort discovery
        pass
    raw_entries: list[tuple[str, str]] = []
    for data_json in parser.data_json_values:
        try:
            payload = json.loads(unescape(data_json))
        except (TypeError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        items = payload.get("items")
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            model = _model_from_item(item)
            product_url = _product_url_from_item(item, catalog_url)
            if model and product_url:
                raw_entries.append((model, product_url))
    for href, text in parser.anchors:
        parsed = _product_from_anchor(
            urljoin(catalog_url, href.strip()),
            text,
            configured_domains,
        )
        if parsed is not None:
            raw_entries.append(parsed)
    collected: dict[str, dict[str, Any]] = {}
    for model, product_url in raw_entries:
        try:
            validated = validate_source_url(product_url, configured_domains)
        except SourceFetchError:
            continue
        if validated.domain != _AMD_DOMAIN:
            continue
        if "/epyc/" not in validated.canonical_url.casefold():
            continue
        entry = collected.get(validated.canonical_url)
        if entry is None:
            collected[validated.canonical_url] = {
                "model": clean_display_text(model),
                "catalog_urls": {catalog_url},
            }
        else:
            cleaned = clean_display_text(model)
            if cleaned < entry["model"]:
                entry["model"] = cleaned
            entry["catalog_urls"].add(catalog_url)
    products: list[CatalogProduct] = []
    for url in sorted(collected):
        entry = collected[url]
        products.append(
            CatalogProduct(
                url=url,
                model=entry["model"],
                model_key=sku_identity_key(entry["model"])[0],
                catalog_urls=tuple(sorted(entry["catalog_urls"])),
            )
        )
    return products


def make_fetcher(
    settings: Settings,
    user_agent: str | None = None,
) -> OfficialSourceFetcher:
    return OfficialSourceFetcher(
        configured_domains=settings.official_source_domains,
        timeout_seconds=settings.source_fetch_timeout_seconds,
        max_bytes=settings.source_fetch_max_bytes,
        retry_attempts=settings.source_fetch_retry_attempts,
        rate_limit_seconds=settings.source_fetch_rate_limit_seconds,
        user_agent=user_agent or settings.catalog_user_agent,
    )


def latest_snapshot(
    database: Database,
    canonical_url: str,
    *,
    require_discovered_products: bool = False,
) -> dict[str, Any] | None:
    rows = list(
        database[SNAPSHOT_COLLECTION]
        .find(
            {
                "canonical_url": canonical_url,
                "fetch_status": "success",
            }
        )
        .sort([("fetched_at", -1), ("snapshot_id", -1)])
        .limit(25)
    )
    for snapshot in rows:
        if require_discovered_products and not isinstance(
            snapshot.get("discovered_products"),
            list,
        ):
            continue
        return snapshot
    return None


def _store_snapshot(
    database: Database,
    source_id: str,
    page: FetchedPage,
    *,
    discovered_products: list[CatalogProduct] | None = None,
) -> dict[str, Any]:
    snapshot: dict[str, Any] = {
        "snapshot_id": str(uuid4()),
        "source_id": source_id,
        "canonical_url": page.source.canonical_url,
        "final_url": page.final_url,
        "fetched_at": datetime.now(timezone.utc),
        "http_status": page.http_status,
        "content_hash": sha256(
            page.cleaned_text.encode("utf-8")
        ).hexdigest(),
        "cleaned_page_text": page.cleaned_text,
        "fetch_status": "success",
        "error_category": None,
        "parser_version": PARSER_VERSION,
        "cached": False,
    }
    if discovered_products is not None:
        snapshot["discovered_products"] = [
            product.to_dict() for product in discovered_products
        ]
    database[SNAPSHOT_COLLECTION].insert_one(snapshot)
    return snapshot


def _store_failure_snapshot(
    database: Database,
    source_id: str,
    canonical_url: str,
    category: str,
    http_status: int | None,
) -> dict[str, Any]:
    snapshot = {
        "snapshot_id": str(uuid4()),
        "source_id": source_id,
        "canonical_url": canonical_url,
        "fetched_at": datetime.now(timezone.utc),
        "http_status": http_status,
        "content_hash": sha256(b"").hexdigest(),
        "cleaned_page_text": "",
        "fetch_status": "failed",
        "error_category": category,
        "parser_version": PARSER_VERSION,
        "cached": False,
    }
    database[SNAPSHOT_COLLECTION].insert_one(snapshot)
    return snapshot


def _products_from_snapshot_document(
    snapshot: dict[str, Any],
) -> list[CatalogProduct]:
    raw_products = snapshot.get("discovered_products")
    products: list[CatalogProduct] = []
    if not isinstance(raw_products, list):
        return products
    for raw in raw_products:
        if not isinstance(raw, dict):
            continue
        product = CatalogProduct.from_document(raw)
        if product.url and product.model:
            products.append(product)
    products.sort(key=lambda product: (product.url, product.model))
    return products


def _register_blocked_catalog(
    database: Database,
    raw_url: str,
    settings: Settings,
) -> dict[str, Any] | None:
    if not raw_url.strip():
        return None
    registration = register_source(
        database,
        raw_url,
        list_type=LIST_TYPE_CPU,
        kind=KIND_CATALOG,
        added_from=ADDED_FROM_AMD_CATALOG_CONFIG,
        configured_domains=settings.official_source_domains,
    )
    if (
        registration["allowlisted"]
        and registration["status"] == STATUS_ACTIVE
        and registration["domain"] != _AMD_DOMAIN
    ):
        registration = register_source(
            database,
            raw_url,
            list_type=LIST_TYPE_CPU,
            kind=KIND_CATALOG,
            added_from=ADDED_FROM_AMD_CATALOG_CONFIG,
            configured_domains=settings.official_source_domains,
            force_block_reason="catalog_domain_not_supported",
        )
    return registration


def discover_catalogs(
    database: Database,
    settings: Settings,
    catalog_urls: list[str],
    *,
    fetcher: OfficialSourceFetcher | None = None,
    refresh: bool = False,
) -> CatalogDiscoveryResult:
    """Discover product page URLs from configured AMD EPYC catalog URLs."""
    products_by_url: dict[str, dict[str, Any]] = {}
    catalog_sources: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    snapshots_fetched = 0
    snapshots_reused = 0
    for raw_url in catalog_urls:
        registration = _register_blocked_catalog(
            database,
            raw_url,
            settings,
        )
        if registration is None:
            continue
        catalog_sources.append(registration)
        if (
            not registration["allowlisted"]
            or registration["status"] != STATUS_ACTIVE
        ):
            failures.append(
                {
                    "catalog_url": registration["url"],
                    "error_category": registration["block_reason"]
                    or "domain_not_allowed",
                }
            )
            continue
        canonical_url = registration["url"]
        current_products: list[CatalogProduct] | None = None
        if not refresh:
            snapshot = latest_snapshot(
                database,
                canonical_url,
                require_discovered_products=True,
            )
            if snapshot is not None:
                current_products = _products_from_snapshot_document(snapshot)
                snapshots_reused += 1
        if current_products is None:
            if fetcher is None:
                fetcher = make_fetcher(settings)
            try:
                page = fetcher.fetch_page(canonical_url)
            except SourceFetchError as exc:
                _store_failure_snapshot(
                    database,
                    registration["registry_id"],
                    canonical_url,
                    exc.category,
                    exc.http_status,
                )
                failures.append(
                    {
                        "catalog_url": canonical_url,
                        "error_category": exc.category,
                    }
                )
                continue
            current_products = parse_catalog_products(
                page.raw_html,
                canonical_url,
                settings.official_source_domains,
            )
            _store_snapshot(
                database,
                registration["registry_id"],
                page,
                discovered_products=current_products,
            )
            snapshots_fetched += 1
        for product in current_products:
            existing = products_by_url.get(product.url)
            if existing is None:
                products_by_url[product.url] = {
                    "model": product.model,
                    "model_key": product.model_key,
                    "catalog_urls": set(product.catalog_urls),
                }
                continue
            if product.model < existing["model"]:
                existing["model"] = product.model
                existing["model_key"] = product.model_key
            existing["catalog_urls"].update(product.catalog_urls)
    merged_products = [
        CatalogProduct(
            url=url,
            model=entry["model"],
            model_key=entry["model_key"],
            catalog_urls=tuple(sorted(entry["catalog_urls"])),
        )
        for url, entry in sorted(products_by_url.items())
    ]
    for product in merged_products:
        register_source(
            database,
            product.url,
            list_type=LIST_TYPE_CPU,
            kind=KIND_PRODUCT,
            added_from=ADDED_FROM_AMD_CATALOG_DISCOVERY,
            configured_domains=settings.official_source_domains,
        )
    failures.sort(
        key=lambda item: (
            item.get("catalog_url") or "",
            item.get("error_category") or "",
        )
    )
    return CatalogDiscoveryResult(
        catalog_sources=catalog_sources,
        products=merged_products,
        failures=failures,
        snapshots_fetched=snapshots_fetched,
        snapshots_reused=snapshots_reused,
    )


def _serialize_attributes(
    extraction: ExtractionResult,
    snapshot_text: str,
) -> dict[str, dict[str, Any]]:
    attributes: dict[str, dict[str, Any]] = {}
    for attribute, evidence in extraction.attributes.items():
        payload = evidence.to_dict(attribute)
        if payload.get("verified"):
            recheck = AttributeEvidence(
                value=payload.get("value"),
                normalized_value=payload.get("normalized_value"),
                display_value=payload.get("display_value"),
                supporting_text=payload.get("supporting_text"),
                extraction_method=payload.get("extraction_method"),
            )
            valid, reason = validate_attribute_evidence(
                snapshot_text,
                recheck,
            )
            if not valid:
                payload.update(
                    {
                        "verified": False,
                        "reason": reason,
                        "value": None,
                        "normalized_value": None,
                        "display_value": None,
                        "supporting_text": None,
                    }
                )
        attributes[attribute] = payload
    return attributes


def collect_product_evidence(
    database: Database,
    settings: Settings,
    products: list[CatalogProduct],
    *,
    fetcher: OfficialSourceFetcher | None = None,
    refresh: bool = False,
    extractor: SpecificationExtractor | None = None,
    limit: int | None = None,
) -> list[ProductEvidence]:
    """Fetch/ reuse snapshots for discovered products and extract verified specs."""
    ordered = sorted(
        products,
        key=lambda product: (
            product.model.casefold(),
            product.model,
            product.url,
        ),
    )
    if limit is not None:
        ordered = ordered[: max(0, limit)]
    active_extractor = (
        extractor
        or get_extractor(_AMD_DOMAIN, LIST_TYPE_CPU)
        or AmdCpuExtractor()
    )
    results: list[ProductEvidence] = []
    for product in ordered:
        registration = register_source(
            database,
            product.url,
            list_type=LIST_TYPE_CPU,
            kind=KIND_PRODUCT,
            added_from=ADDED_FROM_AMD_CATALOG_DISCOVERY,
            configured_domains=settings.official_source_domains,
        )
        if (
            not registration["allowlisted"]
            or registration["status"] != STATUS_ACTIVE
        ):
            results.append(
                ProductEvidence(
                    product=product,
                    snapshot_id=None,
                    snapshot_hash="",
                    source_url=registration["url"],
                    final_url=None,
                    extraction_document=None,
                    error_reason=(
                        "blocked_source:"
                        f"{registration['block_reason'] or 'domain_not_allowed'}"
                    ),
                )
            )
            continue
        canonical_url = registration["url"]
        snapshot: dict[str, Any] | None = None
        if not refresh:
            snapshot = latest_snapshot(database, canonical_url)
        if snapshot is None:
            if fetcher is None:
                fetcher = make_fetcher(settings)
            try:
                page = fetcher.fetch_page(canonical_url)
            except SourceFetchError as exc:
                failed = _store_failure_snapshot(
                    database,
                    registration["registry_id"],
                    canonical_url,
                    exc.category,
                    exc.http_status,
                )
                results.append(
                    ProductEvidence(
                        product=product,
                        snapshot_id=failed["snapshot_id"],
                        snapshot_hash="",
                        source_url=canonical_url,
                        final_url=None,
                        extraction_document=None,
                        error_reason=f"fetch_failed:{exc.category}",
                    )
                )
                continue
            snapshot = _store_snapshot(
                database,
                registration["registry_id"],
                page,
            )
        snapshot_text = str(snapshot.get("cleaned_page_text") or "")
        fetched_at = snapshot.get("fetched_at") or datetime(
            1970,
            1,
            1,
            tzinfo=timezone.utc,
        )
        extraction = run_extractor(
            active_extractor,
            SnapshotDocument.from_document(snapshot),
            extracted_at=fetched_at,
        )
        attributes = _serialize_attributes(extraction, snapshot_text)
        extraction_document = {
            "extraction_id": (
                f"{snapshot.get('snapshot_id')}:"
                f"{extraction.extractor_name}:{extraction.parser_version}"
            ),
            "batch_id": None,
            "snapshot_id": snapshot.get("snapshot_id"),
            "source_url": snapshot.get("canonical_url") or canonical_url,
            "final_url": snapshot.get("final_url") or canonical_url,
            "snapshot_content_hash": snapshot.get("content_hash"),
            "snapshot_parser_version": snapshot.get("parser_version"),
            "extractor": extraction.extractor_name,
            "parser_version": extraction.parser_version,
            "extracted_at": fetched_at,
            "page_identity": None,
            "attributes": attributes,
        }
        results.append(
            ProductEvidence(
                product=product,
                snapshot_id=str(snapshot.get("snapshot_id") or ""),
                snapshot_hash=str(snapshot.get("content_hash") or ""),
                source_url=str(
                    snapshot.get("canonical_url") or canonical_url
                ),
                final_url=snapshot.get("final_url"),
                extraction_document=extraction_document,
                error_reason=None,
            )
        )
    return results


__all__ = [
    "CatalogDiscoveryResult",
    "CatalogProduct",
    "LIST_TYPE_CPU",
    "ProductEvidence",
    "collect_product_evidence",
    "discover_catalogs",
    "latest_snapshot",
    "make_fetcher",
    "parse_catalog_products",
    "parse_catalog_urls",
    "sku_identity_key",
]
