from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256

from backend.app.catalog_comparison import (
    CATEGORY_EXISTING_CHANGED,
    CATEGORY_EXISTING_VERIFIED,
    CATEGORY_NEW_PRODUCT,
    CATEGORY_ORDER,
    CATEGORY_UNVERIFIABLE,
    RECALL_GAP_CATALOG_FETCH_FAILED,
    RECALL_GAP_NOT_IN_CONFIGURED_CATALOGS,
    RECALL_GAP_POSSIBLE_NAMING_MISMATCH,
    compare_catalog_products,
    is_amd_source_url,
    load_amd_cpu_reference_entries,
)
from backend.app.catalog_discovery import (
    CatalogProduct,
    ProductEvidence,
    sku_identity_key,
)
from backend.app.masterlist_upload_store import (
    UPLOAD_BATCH_COLLECTION,
    UPLOAD_ENTRIES_COLLECTION,
)
from backend.app.spec_extraction import (
    AmdCpuExtractor,
    SnapshotDocument,
    run_extractor,
)
from backend.app.source_fetching import validate_source_url
from tests.review_fakes import ALLOWED, MemoryDatabase


AMD_EPYC_BASE = "https://www.amd.com/en/products/processors/server/epyc"
PRODUCT_9654_URL = f"{AMD_EPYC_BASE}/9004/amd-epyc-9654"
PRODUCT_9654P_URL = f"{AMD_EPYC_BASE}/9004/amd-epyc-9654p"
PRODUCT_9754_URL = f"{AMD_EPYC_BASE}/9004/amd-epyc-9754"
PRODUCT_9754S_URL = f"{AMD_EPYC_BASE}/9004/amd-epyc-9754s"
PRODUCT_9554_URL = f"{AMD_EPYC_BASE}/9004/amd-epyc-9554"
PRODUCT_4124P_URL = f"{AMD_EPYC_BASE}/4005/amd-epyc-4124p"
INTEL_SOURCE_URL = (
    "https://www.intel.com/content/www/us/en/products/docs/processors/"
    "xeon/8592-plus.html"
)
FIXED_TIME = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)


def _page(
    model_line: str,
    *,
    cores: str = "96",
    threads: str = "192",
    base: str = "2.4GHz",
    boost: str = "Up to 3.7GHz",
    l3: str = "384MB",
    tdp: str = "360W",
    socket: str = "Socket\nSP5",
) -> str:
    return "\n".join(
        [
            model_line,
            "Product Family",
            "AMD EPYC™ 9004 Series",
            "Product Line",
            model_line,
            "# of CPU Cores",
            cores,
            "# of Threads",
            threads,
            "Max. Boost Clock",
            boost,
            "Base Clock",
            base,
            "L3 Cache",
            l3,
            "Default TDP",
            tdp,
            socket,
        ]
    )


def _product_evidence(
    model: str,
    *,
    slug: str,
    page_text: str,
) -> ProductEvidence:
    url = f"{AMD_EPYC_BASE}/9004/{slug}"
    source = validate_source_url(url, ALLOWED)
    snapshot = {
        "snapshot_id": f"snapshot-{slug}",
        "canonical_url": source.canonical_url,
        "final_url": source.canonical_url,
        "fetched_at": FIXED_TIME,
        "content_hash": sha256(page_text.encode("utf-8")).hexdigest(),
        "cleaned_page_text": page_text,
        "fetch_status": "success",
        "parser_version": "html-text-v1",
    }
    extraction = run_extractor(
        AmdCpuExtractor(),
        SnapshotDocument.from_document(snapshot),
        extracted_at=FIXED_TIME,
    )
    extraction_document = {
        "extraction_id": (
            f"{snapshot['snapshot_id']}:amd_cpu:{extraction.parser_version}"
        ),
        "batch_id": None,
        "snapshot_id": snapshot["snapshot_id"],
        "source_url": source.canonical_url,
        "final_url": source.canonical_url,
        "snapshot_content_hash": snapshot["content_hash"],
        "snapshot_parser_version": "html-text-v1",
        "extractor": extraction.extractor_name,
        "parser_version": extraction.parser_version,
        "extracted_at": FIXED_TIME,
        "page_identity": None,
        "attributes": {
            attribute: evidence.to_dict(attribute)
            for attribute, evidence in extraction.attributes.items()
        },
    }
    return ProductEvidence(
        product=CatalogProduct(
            url=source.canonical_url,
            model=model,
            model_key=sku_identity_key(model)[0],
        ),
        snapshot_id=snapshot["snapshot_id"],
        snapshot_hash=snapshot["content_hash"],
        source_url=source.canonical_url,
        final_url=source.canonical_url,
        extraction_document=extraction_document,
        error_reason=None,
    )


def _db_with_entries(
    entries: list[dict],
) -> MemoryDatabase:
    database = MemoryDatabase()
    database[UPLOAD_BATCH_COLLECTION].insert_one(
        {
            "batch_id": "batch-1",
            "filename": "MasterList_v3_CPUModel.xlsx",
            "processing_status": "completed",
        }
    )
    for row_number, entry in enumerate(entries, start=1):
        fields = entry.get("fields")
        product_key = entry.get("product_key", (fields or {}).get("CPUModel"))
        database[UPLOAD_ENTRIES_COLLECTION].insert_one(
            {
                "_id": entry.get("entry_id", f"entry-{row_number}"),
                "batch_id": "batch-1",
                "list_type": entry.get("list_type", "CPU"),
                "row_number": row_number,
                "product_key": product_key,
                "original_fields": fields,
                "source_url": entry.get("source_url", PRODUCT_9654_URL),
                "verification_status": "pending",
                "uploaded_at": FIXED_TIME,
            }
        )
    return database


def _by_category(
    findings: list[dict],
    category: str,
) -> list[dict]:
    return [row for row in findings if row["category"] == category]


def test_identity_edge_9754_and_9754s_are_distinct_products() -> None:
    database = _db_with_entries(
        [
            {
                "fields": {
                    "CPUModel": "AMD EPYC 9754",
                    "No.ofCores": "128",
                    "L3Cache": "256 MB",
                    "CPUSocket": "SP5",
                },
                "source_url": PRODUCT_9754_URL,
            }
        ]
    )
    references = load_amd_cpu_reference_entries(database)
    product_9754 = _product_evidence(
        "AMD EPYC 9754",
        slug="amd-epyc-9754",
        page_text=_page("AMD EPYC™ 9754", cores="128", l3="256MB"),
    )
    product_9754s = _product_evidence(
        "AMD EPYC 9754S",
        slug="amd-epyc-9754s",
        page_text=_page("AMD EPYC™ 9754S", cores="128", l3="256MB"),
    )
    assert sku_identity_key("AMD EPYC 9754")[0] == "9754"
    assert sku_identity_key("AMD EPYC 9754S")[0] == "9754s"
    assert sku_identity_key("AMD EPYC 9754")[0] != sku_identity_key(
        "AMD EPYC 9754S"
    )[0]

    result = compare_catalog_products(
        [product_9754, product_9754s],
        references,
    )

    new_rows = _by_category(result.findings, CATEGORY_NEW_PRODUCT)
    assert len(new_rows) == 1
    new_row = new_rows[0]
    assert new_row["model"] == "AMD EPYC 9754S"
    assert new_row["field"] == "processor_model"
    assert new_row["old_value"] == ""
    assert new_row["new_value"] == "AMD EPYC 9754S"
    assert new_row["reason"] == "no_exact_identity_match_in_reference_list"
    assert new_row["source_url"] == PRODUCT_9754S_URL
    assert new_row["snapshot_hash"] == sha256(
        _page("AMD EPYC™ 9754S", cores="128", l3="256MB").encode("utf-8")
    ).hexdigest()
    assert "9754S" in new_row["evidence_snippet"]
    # Fuzzy matching may suggest the near neighbour but never decides.
    assert any(
        suggestion.startswith("AMD EPYC 9754 (")
        for suggestion in new_row["candidate_suggestions"]
    )
    assert not [
        row
        for row in result.findings
        if row["model"] == "AMD EPYC 9754S"
        and row["category"]
        in {CATEGORY_EXISTING_VERIFIED, CATEGORY_EXISTING_CHANGED}
    ]
    verified_rows = _by_category(result.findings, CATEGORY_EXISTING_VERIFIED)
    assert len(verified_rows) == 4
    assert {row["model"] for row in verified_rows} == {"AMD EPYC 9754"}
    assert _by_category(result.findings, CATEGORY_EXISTING_CHANGED) == []
    assert _by_category(result.findings, CATEGORY_UNVERIFIABLE) == []
    assert result.metrics["products_discovered"] == 2
    assert result.metrics["matched_to_existing"] == 1
    assert result.metrics["new_product_proposals"] == 1
    assert result.metrics["reference_entries_total"] == 1
    assert result.metrics["reference_entries_matched"] == 1
    assert result.metrics["recall"] == 1.0


def test_identity_edge_9654_and_9654p_are_distinct_products() -> None:
    database = _db_with_entries(
        [
            {
                "fields": {
                    "CPUModel": "AMD EPYC 9654",
                    "No.ofCores": "64",
                    "L3Cache": "384 MB",
                    "CPUSocket": "Socket SP5",
                },
                "source_url": PRODUCT_9654_URL,
            }
        ]
    )
    references = load_amd_cpu_reference_entries(database)
    page_9654 = _page("AMD EPYC™ 9654")
    product_9654 = _product_evidence(
        "AMD EPYC 9654",
        slug="amd-epyc-9654",
        page_text=page_9654,
    )
    product_9654p = _product_evidence(
        "AMD EPYC 9654P",
        slug="amd-epyc-9654p",
        page_text=_page("AMD EPYC™ 9654P"),
    )

    result = compare_catalog_products(
        [product_9654, product_9654p],
        references,
    )

    new_rows = _by_category(result.findings, CATEGORY_NEW_PRODUCT)
    assert len(new_rows) == 1
    assert new_rows[0]["model"] == "AMD EPYC 9654P"
    assert new_rows[0]["new_value"] == "AMD EPYC 9654P"
    assert any(
        suggestion.startswith("AMD EPYC 9654 (")
        for suggestion in new_rows[0]["candidate_suggestions"]
    )
    assert not [
        row
        for row in result.findings
        if row["model"] == "AMD EPYC 9654P"
        and row["category"] != CATEGORY_NEW_PRODUCT
    ]

    changed_rows = _by_category(result.findings, CATEGORY_EXISTING_CHANGED)
    assert len(changed_rows) == 1
    changed = changed_rows[0]
    assert changed["model"] == "AMD EPYC 9654"
    assert changed["field"] == "core_count"
    assert changed["old_value"] == "64"
    assert changed["new_value"] == "96"
    assert changed["source_url"] == PRODUCT_9654_URL
    assert changed["evidence_snippet"] == "# of CPU Cores\n96"
    assert changed["snapshot_hash"] == sha256(
        page_9654.encode("utf-8")
    ).hexdigest()
    assert changed["reason"] == "values_differ"

    verified_rows = _by_category(result.findings, CATEGORY_EXISTING_VERIFIED)
    assert len(verified_rows) == 3
    assert {row["model"] for row in verified_rows} == {"AMD EPYC 9654"}
    assert {row["field"] for row in verified_rows} == {
        "processor_model",
        "l3_cache",
        "socket",
    }
    assert result.metrics["matched_to_existing"] == 1
    assert result.metrics["existing_changed"] == 1
    assert result.metrics["new_product_proposals"] == 1


def test_page_identity_sku_mismatch_is_unverifiable() -> None:
    database = _db_with_entries(
        [
            {
                "fields": {
                    "CPUModel": "AMD EPYC 9654",
                    "No.ofCores": "96",
                    "L3Cache": "384 MB",
                    "CPUSocket": "SP5",
                },
                "source_url": PRODUCT_9654_URL,
            }
        ]
    )
    references = load_amd_cpu_reference_entries(database)
    mismatched_page = _page("AMD EPYC™ 9654P")
    product = _product_evidence(
        "AMD EPYC 9654",
        slug="amd-epyc-9654",
        page_text=mismatched_page,
    )

    result = compare_catalog_products([product], references)

    unverifiable_rows = _by_category(
        result.findings,
        CATEGORY_UNVERIFIABLE,
    )
    assert len(unverifiable_rows) == 1
    row = unverifiable_rows[0]
    assert row["model"] == "AMD EPYC 9654"
    assert row["field"] == "processor_model"
    assert (
        row["reason"]
        == "page_identity_identity_mismatch:sku_mismatch"
    )
    assert "9654P" in row["evidence_snippet"]
    assert row["snapshot_hash"] == sha256(
        mismatched_page.encode("utf-8")
    ).hexdigest()
    assert _by_category(result.findings, CATEGORY_EXISTING_CHANGED) == []
    assert _by_category(result.findings, CATEGORY_EXISTING_VERIFIED) == []
    assert result.metrics["matched_to_existing"] == 0
    assert result.metrics["unverifiable"] == 1
    assert result.metrics["unverifiable_products"] == 1


def test_categories_metrics_recall_and_determinism() -> None:
    database = _db_with_entries(
        [
            {
                "fields": {
                    "CPUModel": "AMD EPYC 9654",
                    "No.ofCores": "96",
                    "L3Cache": "384 MB",
                    "CPUSocket": "Socket SP5",
                },
                "source_url": PRODUCT_9654_URL,
            },
            {
                "fields": {
                    "CPUModel": "AMD EPYC 9754",
                    "No.ofCores": "128",
                    "L3Cache": "256 MB",
                    "CPUSocket": "SP5",
                },
                "source_url": PRODUCT_9754_URL,
            },
            {
                "fields": {
                    "CPUModel": "Intel Xeon 8592+",
                    "No.ofCores": "64",
                    "L3Cache": "320 MB",
                },
                "source_url": INTEL_SOURCE_URL,
            },
            {
                "fields": {"CPUModel": "AMD Instinct MI300X"},
                "source_url": "https://www.amd.com/en/products/accelerators/instinct/mi300/mi300x.html",
                "list_type": "GPU",
            },
            {
                "fields": {"CPUModel": "AMD EPYC 9554"},
                "source_url": "https://www.dell.com/en-us/shop/server-processors/amd-epyc-9554",
            },
        ]
    )
    references = load_amd_cpu_reference_entries(database)
    assert [entry["product_key"] for entry in references] == [
        "AMD EPYC 9654",
        "AMD EPYC 9754",
    ]
    assert is_amd_source_url("https://www.amd.com/en/products/x.html")
    assert is_amd_source_url("https://amd.com/en/products/x.html")
    assert is_amd_source_url("https://sub.amd.com/x.html")
    assert not is_amd_source_url(INTEL_SOURCE_URL)
    assert not is_amd_source_url("https://www.amd.com.evil.example/x.html")
    assert not is_amd_source_url(None)

    page_9654 = _page("AMD EPYC™ 9654")
    page_9754 = _page("AMD EPYC™ 9754", cores="128", l3="512MB")
    products = [
        _product_evidence(
            "AMD EPYC 9654",
            slug="amd-epyc-9654",
            page_text=page_9654,
        ),
        _product_evidence(
            "AMD EPYC 9754",
            slug="amd-epyc-9754",
            page_text=page_9754,
        ),
        _product_evidence(
            "AMD EPYC 9754S",
            slug="amd-epyc-9754s",
            page_text=_page("AMD EPYC™ 9754S", cores="128", l3="256MB"),
        ),
        ProductEvidence(
            product=CatalogProduct(
                url=PRODUCT_4124P_URL,
                model="AMD EPYC 4124P",
                model_key="4124p",
            ),
            snapshot_id=None,
            snapshot_hash="",
            source_url=PRODUCT_4124P_URL,
            final_url=None,
            extraction_document=None,
            error_reason="fetch_failed:http_404",
        ),
    ]

    result = compare_catalog_products(products, references)

    assert result.run_id.startswith("run-")
    assert set(result.metrics) >= {
        "products_discovered",
        "matched_to_existing",
        "existing_verified",
        "existing_changed",
        "new_product_proposals",
        "unverifiable",
        "reference_entries_total",
        "reference_entries_matched",
        "recall",
        "recall_display",
    }
    assert result.metrics["products_discovered"] == 4
    assert result.metrics["matched_to_existing"] == 2
    assert len(_by_category(result.findings, CATEGORY_EXISTING_VERIFIED)) == 7
    changed_rows = _by_category(result.findings, CATEGORY_EXISTING_CHANGED)
    assert len(changed_rows) == 1
    assert changed_rows[0]["model"] == "AMD EPYC 9754"
    assert changed_rows[0]["field"] == "l3_cache"
    assert changed_rows[0]["old_value"] == "256 MB"
    assert changed_rows[0]["new_value"] == "512 MB"
    assert changed_rows[0]["evidence_snippet"] == "L3 Cache\n512MB"
    assert len(_by_category(result.findings, CATEGORY_NEW_PRODUCT)) == 1
    unverifiable_rows = _by_category(result.findings, CATEGORY_UNVERIFIABLE)
    assert len(unverifiable_rows) == 1
    assert unverifiable_rows[0]["reason"] == "fetch_failed:http_404"
    assert unverifiable_rows[0]["model"] == "AMD EPYC 4124P"
    assert unverifiable_rows[0]["snapshot_hash"] == ""
    assert result.metrics["existing_changed"] == 1
    assert result.metrics["new_product_proposals"] == 1
    assert result.metrics["unverifiable"] == 1
    assert result.metrics["reference_entries_total"] == 2
    assert result.metrics["reference_entries_matched"] == 2
    assert result.metrics["recall"] == 1.0
    assert result.metrics["recall_display"] == "2/2 (100.00%)"
    expected_categories = {
        CATEGORY_EXISTING_VERIFIED,
        CATEGORY_EXISTING_CHANGED,
        CATEGORY_NEW_PRODUCT,
        CATEGORY_UNVERIFIABLE,
    }
    assert {row["category"] for row in result.findings} == expected_categories
    assert set(CATEGORY_ORDER) == expected_categories
    for row in result.findings:
        assert set(
            {
                "category",
                "list_type",
                "model",
                "field",
                "old_value",
                "new_value",
                "source_url",
                "evidence_snippet",
                "snapshot_hash",
                "run_id",
            }
        ).issubset(row)
        assert row["run_id"] == result.run_id
        assert row["list_type"] == "CPU"

    rerun = compare_catalog_products(list(reversed(products)), references)
    assert rerun.findings == result.findings
    assert rerun.run_id == result.run_id
    assert rerun.metrics == result.metrics


def test_unverifiable_reasons_for_identity_and_field_gaps() -> None:
    database = _db_with_entries(
        [
            {
                "fields": {
                    "CPUModel": "AMD EPYC 9554",
                    "No.ofCores": "N/A",
                    "L3Cache": "256 MB",
                },
                "source_url": PRODUCT_9554_URL,
            }
        ]
    )
    references = load_amd_cpu_reference_entries(database)
    products = [
        _product_evidence(
            "AMD EPYC",
            slug="amd-epyc-missing",
            page_text=_page("AMD EPYC™ 9654"),
        ),
        _product_evidence(
            "EPYC 9654 / EPYC 9654P",
            slug="amd-epyc-ambiguous",
            page_text=_page("AMD EPYC™ 9654"),
        ),
        _product_evidence(
            "AMD EPYC 9554",
            slug="amd-epyc-9554-no-identity",
            page_text="# of CPU Cores\n64\nSocket\nSP5",
        ),
        _product_evidence(
            "AMD EPYC 9554",
            slug="amd-epyc-9554",
            page_text=_page("AMD EPYC™ 9554", cores="64", l3="256MB"),
        ),
    ]

    result = compare_catalog_products(products, references)

    unverifiable = _by_category(result.findings, CATEGORY_UNVERIFIABLE)
    reasons = {(row["model"], row["field"], row["reason"]) for row in unverifiable}
    assert (
        "AMD EPYC",
        "processor_model",
        "catalog_model_identity:model_has_no_sku",
    ) in reasons
    assert (
        "EPYC 9654 / EPYC 9654P",
        "processor_model",
        "catalog_model_identity:ambiguous_model_identity",
    ) in reasons
    assert (
        "AMD EPYC 9554",
        "processor_model",
        "page_identity_cannot_verify:product_identity_missing",
    ) in reasons
    assert (
        "AMD EPYC 9554",
        "core_count",
        "original_value_missing",
    ) in reasons
    core_row = next(row for row in unverifiable if row["field"] == "core_count")
    assert core_row["old_value"] == "N/A"
    assert core_row["new_value"] == ""
    assert result.metrics["products_discovered"] == 4
    assert result.metrics["matched_to_existing"] == 1
    assert result.metrics["unverifiable"] == 4
    assert result.metrics["unverifiable_products"] == 3
    assert result.metrics["reference_entries_total"] == 1
    assert result.metrics["reference_entries_matched"] == 1


def test_matched_entry_without_mapped_fields_is_unverifiable() -> None:
    database = _db_with_entries(
        [
            {
                "fields": {"Foo": "bar"},
                "product_key": "AMD EPYC 9554",
                "source_url": PRODUCT_9554_URL,
            }
        ]
    )
    references = load_amd_cpu_reference_entries(database)
    product = _product_evidence(
        "AMD EPYC 9554",
        slug="amd-epyc-9554",
        page_text=_page("AMD EPYC™ 9554", cores="64", l3="256MB"),
    )

    result = compare_catalog_products([product], references)

    findings = result.findings
    assert len(findings) == 1
    assert findings[0]["category"] == CATEGORY_UNVERIFIABLE
    assert findings[0]["field"] == "processor_model"
    assert findings[0]["reason"] == "no_mapped_reference_fields"
    assert result.metrics["matched_to_existing"] == 1
    assert result.metrics["unverifiable"] == 1
    assert result.metrics["unverifiable_products"] == 0


def test_recall_is_none_without_amd_reference_entries() -> None:
    product = _product_evidence(
        "AMD EPYC 9654",
        slug="amd-epyc-9654",
        page_text=_page("AMD EPYC™ 9654"),
    )

    result = compare_catalog_products([product], [])

    assert _by_category(result.findings, CATEGORY_NEW_PRODUCT)[0][
        "candidate_suggestions"
    ] == []
    assert result.metrics["reference_entries_total"] == 0
    assert result.metrics["reference_entries_matched"] == 0
    assert result.metrics["recall"] is None
    assert result.metrics["recall_display"] == "0/0"
    assert result.recall_gaps == []


def test_recall_gap_reasons_and_suggestions() -> None:
    catalog_7001_url = f"{AMD_EPYC_BASE}/7001-series.html"
    database = _db_with_entries(
        [
            {
                "fields": {"CPUModel": "AMD EPYC 9654"},
                "source_url": PRODUCT_9654_URL,
            },
            {
                "fields": {"CPUModel": "AMD EPYC 4124P"},
                "source_url": PRODUCT_4124P_URL,
            },
            {
                "fields": {"CPUModel": "AMD EPYC 9654X"},
                "source_url": PRODUCT_9654_URL,
            },
            {
                "fields": {"CPUModel": "AMD EPYC 7281"},
                "source_url": f"{AMD_EPYC_BASE}/7001/amd-epyc-7281",
            },
            {
                "fields": {"CPUModel": "AMD EPYC 7601"},
                "source_url": catalog_7001_url,
            },
        ]
    )
    references = load_amd_cpu_reference_entries(database)
    assert len(references) == 5
    products = [
        _product_evidence(
            "AMD EPYC 9654",
            slug="amd-epyc-9654",
            page_text=_page("AMD EPYC™ 9654"),
        ),
        ProductEvidence(
            product=CatalogProduct(
                url=PRODUCT_4124P_URL,
                model="AMD EPYC 4124P",
                model_key="4124p",
            ),
            snapshot_id=None,
            snapshot_hash="",
            source_url=PRODUCT_4124P_URL,
            final_url=None,
            extraction_document=None,
            error_reason="fetch_failed:http_403",
        ),
    ]
    catalog_failures = [
        {
            "catalog_url": catalog_7001_url,
            "error_category": "fetch_failed:http_403",
        }
    ]

    result = compare_catalog_products(
        products,
        references,
        catalog_failures=catalog_failures,
    )

    gaps = result.recall_gaps
    assert len(gaps) == 4
    by_model = {row["model"]: row for row in gaps}
    assert set(by_model) == {
        "AMD EPYC 4124P",
        "AMD EPYC 7281",
        "AMD EPYC 7601",
        "AMD EPYC 9654X",
    }
    # Matching model whose catalog fetch failed: fetch failure, not a gap
    # in coverage. The failed model is suggested, never matched.
    assert by_model["AMD EPYC 4124P"]["reason"] == (
        RECALL_GAP_CATALOG_FETCH_FAILED
    )
    assert by_model["AMD EPYC 4124P"]["candidate_suggestion"] == (
        "AMD EPYC 4124P"
    )
    # Entry sourced from a catalog URL that failed to fetch.
    assert by_model["AMD EPYC 7601"]["reason"] == (
        RECALL_GAP_CATALOG_FETCH_FAILED
    )
    assert by_model["AMD EPYC 7601"]["candidate_suggestion"] == ""
    # Near neighbour exists; the closest discovered model is a suggestion
    # only and never decides identity.
    assert by_model["AMD EPYC 9654X"]["reason"] == (
        RECALL_GAP_POSSIBLE_NAMING_MISMATCH
    )
    assert by_model["AMD EPYC 9654X"]["candidate_suggestion"] == (
        "AMD EPYC 9654 (0.89)"
    )
    assert by_model["AMD EPYC 7281"]["reason"] == (
        RECALL_GAP_NOT_IN_CONFIGURED_CATALOGS
    )
    assert by_model["AMD EPYC 7281"]["candidate_suggestion"] == ""
    for row in gaps:
        assert row["list_type"] == "CPU"
        assert row["run_id"] == result.run_id
        assert row["batch_id"] == "batch-1"
        assert isinstance(row["row_number"], int)
        assert row["source_url"].startswith("https://www.amd.com/")

    assert result.metrics["reference_entries_total"] == 5
    assert result.metrics["reference_entries_matched"] == 1
    assert result.metrics["recall"] == 0.2
    assert result.metrics["recall_display"] == "1/5 (20.00%)"
    assert result.metrics["recall_gaps"] == 4
    assert result.metrics["recall_gap_not_in_configured_catalogs"] == 1
    assert result.metrics["recall_gap_possible_naming_mismatch"] == 1
    assert result.metrics["recall_gap_catalog_fetch_failed"] == 2

    rerun = compare_catalog_products(
        list(reversed(products)),
        references,
        catalog_failures=catalog_failures,
    )
    assert rerun.recall_gaps == result.recall_gaps
    assert rerun.metrics == result.metrics
