from __future__ import annotations

from hashlib import sha256
from html import escape
import json

from backend.app.catalog_discovery import (
    CatalogProduct,
    _serialize_attributes,
    collect_product_evidence,
    discover_catalogs,
    parse_catalog_products,
    parse_catalog_urls,
    sku_identity_key,
)
from backend.app.config import Settings
from backend.app.source_fetch_service import SNAPSHOT_COLLECTION
from backend.app.source_fetching import (
    FetchedPage,
    SourceFetchError,
    clean_page_text,
    validate_source_url,
)
from backend.app.source_registry import (
    ADDED_FROM_AMD_CATALOG_CONFIG,
    ADDED_FROM_AMD_CATALOG_DISCOVERY,
    KIND_CATALOG,
    KIND_PRODUCT,
    SOURCE_REGISTRY_COLLECTION,
    STATUS_ACTIVE,
    STATUS_BLOCKED,
)
from backend.app.spec_extraction import (
    AttributeEvidence,
    ExtractionResult,
    SnapshotDocument,
    SpecificationExtractor,
)
from tests.review_fakes import ALLOWED, AMD_9654_PAGE, MemoryDatabase


CATALOG_9004_URL = (
    "https://www.amd.com/en/products/processors/server/epyc/9004-series.html"
)
CATALOG_9005_URL = (
    "https://www.amd.com/en/products/processors/server/epyc/9005-series.html"
)
INTEL_CATALOG_URL = (
    "https://www.intel.com/content/www/us/en/products/docs/processors/"
    "xeon/6th-gen-xeon-scalable-processors.html"
)
THIRD_PARTY_CATALOG_URL = "https://www.techpowerup.com/cpu-specs/"
AMD_EPYC_BASE = "https://www.amd.com/en/products/processors/server/epyc"
PRODUCT_9654_URL = f"{AMD_EPYC_BASE}/9004/amd-epyc-9654"
PRODUCT_9754S_URL = f"{AMD_EPYC_BASE}/9004/amd-epyc-9754s"
PRODUCT_9554_URL = f"{AMD_EPYC_BASE}/9004/amd-epyc-9554"
PRODUCT_9999_URL = f"{AMD_EPYC_BASE}/9005/amd-epyc-9999"
THIRD_PARTY_PRODUCT_URL = (
    "https://www.techpowerup.com/cpu-specs/epyc-9554.c3077"
)


class FakeFetcher:
    def __init__(self, pages: dict[str, str | Exception]) -> None:
        self.pages = dict(pages)
        self.requested: list[str] = []

    def fetch_page(self, raw_url: str) -> FetchedPage:
        self.requested.append(raw_url)
        if raw_url not in self.pages:
            raise AssertionError(f"unexpected fetch: {raw_url}")
        response = self.pages[raw_url]
        if isinstance(response, Exception):
            raise response
        source = validate_source_url(raw_url, ALLOWED)
        return FetchedPage(
            source=source,
            http_status=200,
            cleaned_text=clean_page_text(response),
            final_url=source.canonical_url,
            raw_html=response,
        )


class ExplodingFetcher:
    def __init__(self) -> None:
        self.requested: list[str] = []

    def fetch_page(self, raw_url: str) -> FetchedPage:
        self.requested.append(raw_url)
        raise AssertionError(f"snapshot should have been reused: {raw_url}")


def _settings() -> Settings:
    return Settings(
        mongodb_uri="mongodb://127.0.0.1:27017",
        official_source_domains=ALLOWED,
        source_fetch_rate_limit_seconds=0.0,
    )


def _catalog_html(items: list[dict], extra_html: str = "") -> str:
    payload = json.dumps({"items": items})
    return (
        "<html><body>"
        f'<div data-json="{escape(payload, quote=True)}"></div>'
        f"{extra_html}"
        "</body></html>"
    )


def _catalog_item(model: str, product_url: str) -> dict:
    return {
        "title": model,
        "productPages": {"en": product_url},
        "elements": {"name": {"value": model}},
    }


def _page_html(text: str) -> str:
    return f"<html><body>{text}</body></html>"


def _snapshot_documents(database: MemoryDatabase) -> list[dict]:
    return list(database[SNAPSHOT_COLLECTION].documents)


def _registry_documents(database: MemoryDatabase) -> dict[str, dict]:
    return {
        document["url"]: document
        for document in database[SOURCE_REGISTRY_COLLECTION].documents
    }


def test_parse_catalog_products_from_data_json_and_anchors() -> None:
    html = _catalog_html(
        [
            _catalog_item("AMD EPYC™ 9654", PRODUCT_9654_URL),
            _catalog_item("AMD EPYC™ 9754S", PRODUCT_9754S_URL),
            _catalog_item(
                "AMD EPYC™ 9999",
                "https://www.intel.com/content/www/us/en/products/xeon.html",
            ),
            _catalog_item(
                "AMD EPYC™ 8888",
                "https://www.techpowerup.com/cpu-specs/epyc-8888.c1",
            ),
        ],
        extra_html=(
            f'<a href="{AMD_EPYC_BASE}/9004/amd-epyc-9654p.html">'
            "AMD EPYC 9654P</a>"
            f'<a href="{AMD_EPYC_BASE}/9004/amd-epyc-9554.html">'
            "AMD EPYC 9654</a>"
            f'<a href="{AMD_EPYC_BASE}/4005/amd-epyc-4124p.html"></a>'
            '<a href="https://www.techpowerup.com/cpu-specs/epyc-9654.c1">'
            "AMD EPYC 9654</a>"
        ),
    )

    products = parse_catalog_products(html, CATALOG_9004_URL, ALLOWED)

    assert [
        (product.url, product.model, product.model_key) for product in products
    ] == [
        (
            f"{AMD_EPYC_BASE}/4005/amd-epyc-4124p.html",
            "AMD EPYC 4124P",
            "4124p",
        ),
        (PRODUCT_9654_URL, "AMD EPYC 9654", "9654"),
        (
            f"{AMD_EPYC_BASE}/9004/amd-epyc-9654p.html",
            "AMD EPYC 9654P",
            "9654p",
        ),
        (PRODUCT_9754S_URL, "AMD EPYC 9754S", "9754s"),
    ]
    for product in products:
        assert product.catalog_urls == (CATALOG_9004_URL,)


def test_parse_catalog_urls_dedupes_and_preserves_order() -> None:
    assert parse_catalog_urls(
        f" {CATALOG_9004_URL}, {CATALOG_9005_URL},{CATALOG_9004_URL} ,"
    ) == [CATALOG_9004_URL, CATALOG_9005_URL]


def test_discover_catalogs_fetches_only_allowlisted_amd_catalog() -> None:
    database = MemoryDatabase()
    settings = _settings()
    catalog_html = _catalog_html(
        [
            _catalog_item("AMD EPYC™ 9654", PRODUCT_9654_URL),
            _catalog_item("AMD EPYC™ 9754S", PRODUCT_9754S_URL),
        ]
    )
    fetcher = FakeFetcher({CATALOG_9004_URL: catalog_html})

    result = discover_catalogs(
        database,
        settings,
        [CATALOG_9004_URL, THIRD_PARTY_CATALOG_URL, INTEL_CATALOG_URL],
        fetcher=fetcher,
    )

    assert fetcher.requested == [CATALOG_9004_URL]
    assert result.snapshots_fetched == 1
    assert result.snapshots_reused == 0
    assert [(product.url, product.model_key) for product in result.products] == [
        (PRODUCT_9654_URL, "9654"),
        (PRODUCT_9754S_URL, "9754s"),
    ]
    assert result.failures == [
        {
            "catalog_url": INTEL_CATALOG_URL,
            "error_category": "catalog_domain_not_supported",
        },
        {
            "catalog_url": THIRD_PARTY_CATALOG_URL,
            "error_category": "domain_not_allowed",
        },
    ]

    registry = _registry_documents(database)
    assert registry[CATALOG_9004_URL]["kind"] == KIND_CATALOG
    assert registry[CATALOG_9004_URL]["status"] == STATUS_ACTIVE
    assert registry[CATALOG_9004_URL]["added_from"] == ADDED_FROM_AMD_CATALOG_CONFIG
    assert registry[THIRD_PARTY_CATALOG_URL]["allowlisted"] is False
    assert registry[THIRD_PARTY_CATALOG_URL]["status"] == STATUS_BLOCKED
    assert registry[INTEL_CATALOG_URL]["status"] == STATUS_BLOCKED
    assert (
        registry[INTEL_CATALOG_URL]["block_reason"]
        == "catalog_domain_not_supported"
    )
    for product_url in (PRODUCT_9654_URL, PRODUCT_9754S_URL):
        product_document = registry[product_url]
        assert product_document["kind"] == KIND_PRODUCT
        assert product_document["allowlisted"] is True
        assert product_document["status"] == STATUS_ACTIVE
        assert product_document["extractor"] == "amd_cpu"
        assert (
            product_document["added_from"] == ADDED_FROM_AMD_CATALOG_DISCOVERY
        )

    snapshots = _snapshot_documents(database)
    assert len(snapshots) == 1
    assert snapshots[0]["canonical_url"] == CATALOG_9004_URL
    assert [item["url"] for item in snapshots[0]["discovered_products"]] == [
        PRODUCT_9654_URL,
        PRODUCT_9754S_URL,
    ]


def test_discover_catalogs_records_catalog_fetch_failure() -> None:
    database = MemoryDatabase()
    settings = _settings()
    fetcher = FakeFetcher(
        {CATALOG_9005_URL: SourceFetchError("http_404", 404)}
    )

    result = discover_catalogs(
        database,
        settings,
        [CATALOG_9005_URL],
        fetcher=fetcher,
    )

    assert result.products == []
    assert result.failures == [
        {"catalog_url": CATALOG_9005_URL, "error_category": "http_404"}
    ]
    snapshots = _snapshot_documents(database)
    assert len(snapshots) == 1
    assert snapshots[0]["fetch_status"] == "failed"
    assert snapshots[0]["error_category"] == "http_404"
    assert snapshots[0]["content_hash"] == sha256(b"").hexdigest()


def test_discover_catalogs_reuses_catalog_snapshot_without_refetch() -> None:
    database = MemoryDatabase()
    settings = _settings()
    catalog_html = _catalog_html(
        [_catalog_item("AMD EPYC™ 9654", PRODUCT_9654_URL)]
    )
    first = discover_catalogs(
        database,
        settings,
        [CATALOG_9004_URL],
        fetcher=FakeFetcher({CATALOG_9004_URL: catalog_html}),
    )
    exploding = ExplodingFetcher()
    second = discover_catalogs(
        database,
        settings,
        [CATALOG_9004_URL],
        fetcher=exploding,
    )

    assert exploding.requested == []
    assert first.products == second.products
    assert first.snapshots_fetched == 1
    assert second.snapshots_fetched == 0
    assert second.snapshots_reused == 1
    assert len(_snapshot_documents(database)) == 1


def test_collect_product_evidence_verifies_every_value_in_page_text() -> None:
    database = MemoryDatabase()
    settings = _settings()
    product = CatalogProduct(
        url=PRODUCT_9654_URL,
        model="AMD EPYC 9654",
        model_key="9654",
    )
    fetcher = FakeFetcher({PRODUCT_9654_URL: _page_html(AMD_9654_PAGE)})

    results = collect_product_evidence(
        database,
        settings,
        [product],
        fetcher=fetcher,
    )

    assert fetcher.requested == [PRODUCT_9654_URL]
    assert len(results) == 1
    evidence = results[0]
    expected_hash = sha256(AMD_9654_PAGE.encode("utf-8")).hexdigest()
    assert evidence.error_reason is None
    assert evidence.source_url == PRODUCT_9654_URL
    assert evidence.snapshot_hash == expected_hash
    assert evidence.snapshot_id

    snapshots = _snapshot_documents(database)
    assert len(snapshots) == 1
    stored_text = snapshots[0]["cleaned_page_text"]
    assert stored_text == AMD_9654_PAGE
    assert snapshots[0]["content_hash"] == expected_hash

    extraction = evidence.extraction_document
    assert extraction is not None
    assert extraction["extractor"] == "amd_cpu"
    assert extraction["parser_version"] == "amd-cpu-text-v1"
    assert extraction["snapshot_content_hash"] == expected_hash
    assert extraction["source_url"] == PRODUCT_9654_URL
    assert extraction["final_url"] == PRODUCT_9654_URL
    assert extraction["extracted_at"] == snapshots[0]["fetched_at"]
    assert extraction["batch_id"] is None
    assert extraction["page_identity"] is None

    attributes = extraction["attributes"]
    for attribute in (
        "product_name",
        "processor_model",
        "core_count",
        "thread_count",
        "base_clock",
        "boost_clock",
        "l3_cache",
        "tdp",
        "socket",
    ):
        payload = attributes[attribute]
        assert payload["verified"] is True, attribute
        assert payload["reason"] is None
        value = payload["value"]
        supporting_text = payload["supporting_text"]
        assert isinstance(value, str) and value
        assert isinstance(supporting_text, str) and supporting_text
        # Every value must appear in the page text via its supporting snippet.
        assert supporting_text in stored_text
        assert value in supporting_text
        assert value in stored_text
        assert payload["extraction_method"]
        assert payload["snapshot_id"] == evidence.snapshot_id
        assert payload["source_url"] == PRODUCT_9654_URL
    assert attributes["core_count"]["value"] == "96"
    assert attributes["l3_cache"]["value"] == "384MB"
    assert attributes["socket"]["value"] == "SP5"


def test_socket_uses_platform_and_ignores_socket_count() -> None:
    database = MemoryDatabase()
    settings = _settings()
    page_text = "\n".join(
        [
            "AMD EPYC 9554",
            "Product Line",
            "AMD EPYC 9554",
            "# of CPU Cores",
            "64",
            "Platform",
            "SP5",
            "Socket Count",
            "1P",
            "L3 Cache",
            "256MB",
        ]
    )
    product = CatalogProduct(
        url=PRODUCT_9554_URL,
        model="AMD EPYC 9554",
        model_key="9554",
    )
    fetcher = FakeFetcher({PRODUCT_9554_URL: _page_html(page_text)})

    results = collect_product_evidence(
        database,
        settings,
        [product],
        fetcher=fetcher,
    )

    attributes = results[0].extraction_document["attributes"]
    socket = attributes["socket"]
    assert socket["verified"] is True
    assert socket["value"] == "SP5"
    assert socket["supporting_text"] == "Platform\nSP5"
    assert all(
        (payload.get("value") or "") != "Count"
        and "Socket Count" not in (payload.get("supporting_text") or "")
        for payload in attributes.values()
    )
    assert attributes["core_count"]["value"] == "64"
    assert attributes["l3_cache"]["value"] == "256MB"


def test_collect_product_evidence_blocks_non_allowlisted_and_records_failure() -> None:
    database = MemoryDatabase()
    settings = _settings()
    blocked_product = CatalogProduct(
        url=THIRD_PARTY_PRODUCT_URL,
        model="AMD EPYC 9554",
        model_key="9554",
    )
    failing_product = CatalogProduct(
        url=PRODUCT_9999_URL,
        model="AMD EPYC 9999",
        model_key="9999",
    )
    ok_product = CatalogProduct(
        url=PRODUCT_9654_URL,
        model="AMD EPYC 9654",
        model_key="9654",
    )
    fetcher = FakeFetcher(
        {
            PRODUCT_9654_URL: _page_html(AMD_9654_PAGE),
            PRODUCT_9999_URL: SourceFetchError("http_404", 404),
        }
    )

    results = collect_product_evidence(
        database,
        settings,
        [ok_product, blocked_product, failing_product],
        fetcher=fetcher,
    )

    by_model = {result.product.model: result for result in results}
    blocked = by_model["AMD EPYC 9554"]
    assert blocked.error_reason == "blocked_source:domain_not_allowed"
    assert blocked.snapshot_hash == ""
    assert blocked.snapshot_id is None
    assert blocked.extraction_document is None

    failed = by_model["AMD EPYC 9999"]
    assert failed.error_reason == "fetch_failed:http_404"
    assert failed.snapshot_hash == ""
    assert failed.snapshot_id
    assert failed.extraction_document is None

    ok = by_model["AMD EPYC 9654"]
    assert ok.error_reason is None

    assert THIRD_PARTY_PRODUCT_URL not in fetcher.requested
    assert fetcher.requested == [PRODUCT_9654_URL, PRODUCT_9999_URL]

    registry = _registry_documents(database)
    assert registry[THIRD_PARTY_PRODUCT_URL]["allowlisted"] is False
    assert registry[THIRD_PARTY_PRODUCT_URL]["status"] == STATUS_BLOCKED
    assert registry[THIRD_PARTY_PRODUCT_URL]["extractor"] is None
    assert registry[PRODUCT_9999_URL]["status"] == STATUS_ACTIVE

    failed_snapshots = [
        snapshot
        for snapshot in _snapshot_documents(database)
        if snapshot["fetch_status"] == "failed"
    ]
    assert len(failed_snapshots) == 1
    assert failed_snapshots[0]["canonical_url"] == PRODUCT_9999_URL
    assert failed_snapshots[0]["error_category"] == "http_404"


def test_collect_product_evidence_downgrades_fabricated_evidence() -> None:
    class FabricatedExtractor(SpecificationExtractor):
        name = "fabricated"
        parser_version = "fabricated-v1"
        domains = ("amd.com",)

        def extract(
            self,
            snapshot: SnapshotDocument,
        ) -> ExtractionResult:
            return ExtractionResult(
                extractor_name=self.name,
                parser_version=self.parser_version,
                attributes={
                    "core_count": AttributeEvidence(
                        value="128",
                        normalized_value=128,
                        display_value="128",
                        supporting_text="# of CPU Cores\n96",
                        extraction_method="fabricated",
                    ),
                    "tdp": AttributeEvidence(
                        value="360W",
                        normalized_value=360.0,
                        display_value="360 W",
                        supporting_text="Default TDP\n999W",
                        extraction_method="fabricated",
                    ),
                },
            )

    database = MemoryDatabase()
    settings = _settings()
    product = CatalogProduct(
        url=PRODUCT_9654_URL,
        model="AMD EPYC 9654",
        model_key="9654",
    )
    fetcher = FakeFetcher({PRODUCT_9654_URL: _page_html(AMD_9654_PAGE)})

    results = collect_product_evidence(
        database,
        settings,
        [product],
        fetcher=fetcher,
        extractor=FabricatedExtractor(),
    )

    attributes = results[0].extraction_document["attributes"]
    assert attributes["core_count"]["verified"] is False
    assert attributes["core_count"]["reason"] == "value_not_in_supporting_text"
    assert attributes["core_count"]["value"] is None
    assert attributes["core_count"]["supporting_text"] is None
    assert attributes["tdp"]["verified"] is False
    assert attributes["tdp"]["reason"] == "supporting_text_not_in_snapshot"
    assert attributes["tdp"]["value"] is None

    serialized = _serialize_attributes(
        ExtractionResult(
            extractor_name="manual",
            parser_version="manual-v1",
            attributes={
                "core_count": AttributeEvidence(
                    value="128",
                    normalized_value=128,
                    display_value="128",
                    supporting_text="# of CPU Cores\n96",
                    extraction_method="manual",
                    verified=True,
                ),
                "l3_cache": AttributeEvidence(
                    value="384MB",
                    normalized_value=384.0,
                    display_value="384 MB",
                    supporting_text="L3 Cache\n384MB",
                    extraction_method="manual",
                    verified=True,
                ),
            },
        ),
        AMD_9654_PAGE,
    )
    assert serialized["core_count"]["verified"] is False
    assert serialized["core_count"]["reason"] == "value_not_in_supporting_text"
    assert serialized["l3_cache"]["verified"] is True
    assert serialized["l3_cache"]["value"] == "384MB"


def test_collect_product_evidence_reuses_product_snapshots() -> None:
    database = MemoryDatabase()
    settings = _settings()
    product = CatalogProduct(
        url=PRODUCT_9654_URL,
        model="AMD EPYC 9654",
        model_key="9654",
    )
    first = collect_product_evidence(
        database,
        settings,
        [product],
        fetcher=FakeFetcher({PRODUCT_9654_URL: _page_html(AMD_9654_PAGE)}),
    )
    exploding = ExplodingFetcher()
    second = collect_product_evidence(
        database,
        settings,
        [product],
        fetcher=exploding,
    )

    assert exploding.requested == []
    assert len(_snapshot_documents(database)) == 1
    assert second[0].snapshot_id == first[0].snapshot_id
    assert second[0].snapshot_hash == first[0].snapshot_hash
    assert (
        second[0].extraction_document["attributes"]
        == first[0].extraction_document["attributes"]
    )
    assert (
        second[0].extraction_document["extracted_at"]
        == first[0].extraction_document["extracted_at"]
    )


def test_sku_identity_key_suffix_edge_cases() -> None:
    assert sku_identity_key("AMD EPYC 9754") == ("9754", None)
    assert sku_identity_key("AMD EPYC 9754S") == ("9754s", None)
    assert sku_identity_key("AMD EPYC 9654")[0] != sku_identity_key(
        "AMD EPYC 9654P"
    )[0]
    assert sku_identity_key("AMD EPYC 72F3") == ("72f3", None)
    assert sku_identity_key("AMD EPYC 72F3")[0] != sku_identity_key(
        "AMD EPYC 75F3"
    )[0]
    assert sku_identity_key("AMD EPYC 9654 / AMD EPYC 9654P") == (
        None,
        "ambiguous_model_identity",
    )
    assert sku_identity_key("AMD EPYC") == (None, "model_has_no_sku")
    assert sku_identity_key("") == (None, "model_missing")
