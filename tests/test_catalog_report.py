from __future__ import annotations

from hashlib import sha256
from html import escape
from io import BytesIO
import json
import zipfile

import pytest

import backend.run_catalog_report as catalog_cli
from backend.app.catalog_report import (
    FINDINGS_SHEET,
    RECALL_GAPS_SHEET,
    REPORT_HEADERS,
    SUMMARY_SHEET,
    build_catalog_report_xlsx,
    report_sha256,
)
from backend.app.catalog_run_store import (
    CATALOG_FINDINGS_COLLECTION,
    CATALOG_RUNS_COLLECTION,
)
from backend.app.config import Settings
from backend.app.masterlist_upload_store import UPLOAD_ENTRIES_COLLECTION
from backend.app.source_fetch_service import SNAPSHOT_COLLECTION
from backend.app.source_fetching import (
    FetchedPage,
    clean_page_text,
    validate_source_url,
)
from backend.app.source_registry import SOURCE_REGISTRY_COLLECTION
from backend.run_catalog_report import run_catalog_report
from tests.review_fakes import (
    ALLOWED,
    AMD_9654_PAGE,
    PROPOSED_CHANGE_FIELDS,
    MemoryDatabase,
    seed_batch,
    seed_entry,
)


CATALOG_9004_URL = (
    "https://www.amd.com/en/products/processors/server/epyc/9004-series.html"
)
PRODUCT_9654_URL = (
    "https://www.amd.com/en/products/processors/server/epyc/9004/amd-epyc-9654"
)
PRODUCT_9754S_URL = (
    "https://www.amd.com/en/products/processors/server/epyc/9004/"
    "amd-epyc-9754s"
)
BLOCKED_CATALOG_URL = "https://www.techpowerup.com/cpu-specs/"

PAGE_9754S = "\n".join(
    [
        "AMD EPYC™ 9754S",
        "Product Family",
        "AMD EPYC™ 9004 Series",
        "Product Line",
        "AMD EPYC™ 9754S",
        "# of CPU Cores",
        "128",
        "# of Threads",
        "256",
        "Max. Boost Clock",
        "Up to 3.1GHz",
        "Base Clock",
        "2.4GHz",
        "L3 Cache",
        "256MB",
        "Default TDP",
        "360W",
        "Socket",
        "SP5",
    ]
)


class FakeFetcher:
    def __init__(self, pages: dict[str, str]) -> None:
        self.pages = dict(pages)
        self.requested: list[str] = []

    def fetch_page(self, raw_url: str) -> FetchedPage:
        self.requested.append(raw_url)
        if raw_url not in self.pages:
            raise AssertionError(f"unexpected fetch: {raw_url}")
        html = self.pages[raw_url]
        source = validate_source_url(raw_url, ALLOWED)
        return FetchedPage(
            source=source,
            http_status=200,
            cleaned_text=clean_page_text(html),
            final_url=source.canonical_url,
            raw_html=html,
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
        source_fetch_user_agent="TestBot/1.0",
    )


def _catalog_html() -> str:
    payload = {
        "items": [
            {
                "title": "AMD EPYC™ 9654",
                "productPages": {"en": PRODUCT_9654_URL},
                "elements": {"name": {"value": "AMD EPYC™ 9654"}},
            },
            {
                "title": "AMD EPYC™ 9754S",
                "productPages": {"en": PRODUCT_9754S_URL},
                "elements": {"name": {"value": "AMD EPYC™ 9754S"}},
            },
        ]
    }
    return (
        "<html><body>"
        f'<div data-json="{escape(json.dumps(payload), quote=True)}"></div>'
        "</body></html>"
    )


def _page_html(text: str) -> str:
    return f"<html><body>{text}</body></html>"


def _load_workbook(content: bytes):
    from xml.etree import ElementTree as stdlib_etree

    namespace_map = dict(getattr(stdlib_etree, "_namespace_map", {}))
    try:
        from openpyxl import load_workbook
    finally:
        if hasattr(stdlib_etree, "_namespace_map"):
            stdlib_etree._namespace_map.clear()
            stdlib_etree._namespace_map.update(namespace_map)
    return load_workbook(BytesIO(content))


def _load_findings_rows(content: bytes) -> tuple[list[str], list[tuple]]:
    workbook = _load_workbook(content)
    assert workbook.sheetnames == [
        FINDINGS_SHEET,
        SUMMARY_SHEET,
        RECALL_GAPS_SHEET,
    ]
    worksheet = workbook[FINDINGS_SHEET]
    headers = [cell.value for cell in worksheet[1]]
    rows = list(worksheet.iter_rows(min_row=2, values_only=True))
    return headers, rows


def test_xlsx_report_has_required_columns_and_is_byte_deterministic() -> None:
    findings = [
        {
            "category": "existing_changed",
            "list_type": "CPU",
            "model": "AMD EPYC 9654",
            "field": "core_count",
            "old_value": "64",
            "new_value": "96",
            "source_url": PRODUCT_9654_URL,
            "evidence_snippet": "# of CPU Cores\n96",
            "snapshot_hash": "abc123",
            "run_id": "run-fixed",
            "reason": "values_differ",
            "candidate_suggestions": [],
        },
        {
            "category": "new_product",
            "list_type": "CPU",
            "model": "AMD EPYC 9754S",
            "field": "processor_model",
            "old_value": "",
            "new_value": "AMD EPYC 9754S",
            "source_url": PRODUCT_9754S_URL,
            "evidence_snippet": "Product Line\nAMD EPYC™ 9754S",
            "snapshot_hash": "def456",
            "run_id": "run-fixed",
            "reason": "no_exact_identity_match_in_reference_list",
            "candidate_suggestions": ["AMD EPYC 9754 (0.96)"],
        },
    ]
    summary = {"run_id": "run-fixed", "products_discovered": 2}

    first = build_catalog_report_xlsx(findings, summary)
    second = build_catalog_report_xlsx(findings, summary)
    assert first == second
    assert report_sha256(first) == report_sha256(second)
    with zipfile.ZipFile(BytesIO(first)) as archive:
        core_xml = archive.read("docProps/core.xml")
    # Both created and modified must be pinned to the fixed timestamp, no
    # matter which namespace prefix openpyxl chose for the dcterms elements.
    assert core_xml.count(b"2000-01-01T00:00:00Z") == 2
    assert b":created" in core_xml
    assert b":modified" in core_xml

    headers, rows = _load_findings_rows(first)
    assert headers == list(REPORT_HEADERS)
    assert headers[:10] == [
        "category",
        "list type",
        "model",
        "field",
        "old value",
        "new value",
        "source URL",
        "evidence snippet",
        "snapshot hash",
        "run id",
    ]
    assert len(rows) == 2
    assert rows[0][0] == "existing_changed"
    assert rows[0][1] == "CPU"
    assert rows[0][4] == "64"
    assert rows[0][5] == "96"
    assert rows[0][8] == "abc123"
    assert rows[0][9] == "run-fixed"
    assert rows[1][0] == "new_product"
    assert rows[1][11] == "AMD EPYC 9754 (0.96)"

    workbook = _load_workbook(first)
    summary_rows = {
        row[0]: row[1]
        for row in workbook[SUMMARY_SHEET].iter_rows(
            min_row=2,
            values_only=True,
        )
        if row and row[0]
    }
    assert summary_rows["run_id"] == "run-fixed"
    assert summary_rows["products_discovered"] == 2
    assert "proposals only" in str(summary_rows["note"])


def test_end_to_end_report_is_identical_when_rerun_on_same_snapshots(
    tmp_path,
) -> None:
    database = MemoryDatabase()
    seed_batch(database, "batch-1")
    seed_entry(
        database,
        "batch-1",
        1,
        fields=dict(PROPOSED_CHANGE_FIELDS),
        source_url=PRODUCT_9654_URL,
    )
    entries_before = [dict(doc) for doc in database[UPLOAD_ENTRIES_COLLECTION].documents]

    settings = _settings()
    first_fetcher = FakeFetcher(
        {
            CATALOG_9004_URL: _catalog_html(),
            PRODUCT_9654_URL: _page_html(AMD_9654_PAGE),
            PRODUCT_9754S_URL: _page_html(PAGE_9754S),
        }
    )

    first = run_catalog_report(
        catalog_urls=[CATALOG_9004_URL, BLOCKED_CATALOG_URL],
        output_path=tmp_path / "report1.xlsx",
        database=database,
        settings=settings,
        fetcher=first_fetcher,
    )

    assert sorted(first_fetcher.requested) == sorted(
        [CATALOG_9004_URL, PRODUCT_9654_URL, PRODUCT_9754S_URL]
    )
    assert BLOCKED_CATALOG_URL not in first_fetcher.requested
    assert first["discovery_stats"] == {
        "snapshots_fetched": 1,
        "snapshots_reused": 0,
    }
    assert first["discovery_failures"] == [
        {
            "catalog_url": BLOCKED_CATALOG_URL,
            "error_category": "domain_not_allowed",
        }
    ]
    assert len(database[SNAPSHOT_COLLECTION].documents) == 3
    assert len(database[SOURCE_REGISTRY_COLLECTION].documents) == 4

    metrics = first["metrics"]
    assert metrics["products_discovered"] == 2
    assert metrics["matched_to_existing"] == 1
    assert metrics["new_product_proposals"] == 1
    assert metrics["existing_changed"] == 2
    assert metrics["existing_verified"] == 6
    assert metrics["unverifiable"] == 0
    assert metrics["reference_entries_total"] == 1
    assert metrics["reference_entries_matched"] == 1
    assert metrics["recall"] == 1.0
    assert metrics["recall_display"] == "1/1 (100.00%)"
    assert metrics["recall_gaps"] == 0

    # The run is persisted idempotently by run_id (Task 9B).
    assert first["run"]["inserted"] is True
    run_docs = database[CATALOG_RUNS_COLLECTION].documents
    finding_docs = database[CATALOG_FINDINGS_COLLECTION].documents
    assert len(run_docs) == 1
    stored_run = run_docs[0]
    assert stored_run["run_id"] == metrics["run_id"]
    assert stored_run["report_sha256"] == first["report_sha256"]
    assert stored_run["metrics"] == metrics
    assert stored_run["config"]["user_agent"]
    assert stored_run["report_xlsx"]
    assert stored_run["recall_gaps"] == []
    assert len(finding_docs) == 9
    assert all(
        doc["run_id"] == metrics["run_id"] for doc in finding_docs
    )
    assert [doc["finding_index"] for doc in finding_docs] == list(
        range(9)
    )

    report_path = tmp_path / "report1.xlsx"
    first_bytes = report_path.read_bytes()
    assert first["report_sha256"] == sha256(first_bytes).hexdigest()

    # Second run reuses every stored snapshot; the fetcher must not be called.
    second_fetcher = ExplodingFetcher()
    second = run_catalog_report(
        catalog_urls=[CATALOG_9004_URL, BLOCKED_CATALOG_URL],
        output_path=tmp_path / "report2.xlsx",
        database=database,
        settings=settings,
        fetcher=second_fetcher,
    )

    assert second_fetcher.requested == []
    assert second["discovery_stats"] == {
        "snapshots_fetched": 0,
        "snapshots_reused": 1,
    }
    assert second["report_sha256"] == first["report_sha256"]
    assert (tmp_path / "report2.xlsx").read_bytes() == first_bytes
    assert second["metrics"]["run_id"] == first["metrics"]["run_id"]
    assert second["metrics"] == first["metrics"]
    assert second["findings"] == first["findings"]
    assert second["summary"] == first["summary"]
    # Idempotent persistence: the rerun stores nothing new.
    assert second["run"] == {
        "run_id": metrics["run_id"],
        "inserted": False,
    }
    assert len(database[CATALOG_RUNS_COLLECTION].documents) == 1
    assert len(database[CATALOG_FINDINGS_COLLECTION].documents) == 9

    # Reference lists are read-only; nothing is auto-published.
    assert database[UPLOAD_ENTRIES_COLLECTION].documents == entries_before
    assert "proposals" not in database.collections
    assert "exports" not in database.collections

    headers, rows = _load_findings_rows(first_bytes)
    assert headers == list(REPORT_HEADERS)
    assert len(rows) == 9
    run_id = metrics["run_id"]
    assert run_id.startswith("run-")
    for row in rows:
        assert row[1] == "CPU"
        assert row[6]
        assert row[7]
        assert row[8]
        assert row[9] == run_id

    row_by_key = {
        (row[0], row[2], row[3]): row
        for row in rows
    }
    changed_core = row_by_key[
        ("existing_changed", "AMD EPYC 9654", "core_count")
    ]
    assert changed_core[4] == "64"
    assert changed_core[5] == "96"
    assert changed_core[6] == PRODUCT_9654_URL
    assert changed_core[7] == "# of CPU Cores\n96"
    assert changed_core[8] == sha256(
        AMD_9654_PAGE.encode("utf-8")
    ).hexdigest()

    changed_tdp = row_by_key[("existing_changed", "AMD EPYC 9654", "tdp")]
    assert changed_tdp[4] == "280W"
    assert changed_tdp[5] == "360 W"
    assert changed_tdp[7] == "Default TDP\n360W"

    new_product = row_by_key[
        ("new_product", "AMD EPYC 9754S", "processor_model")
    ]
    assert (new_product[4] or "") == ""
    assert new_product[5] == "AMD EPYC 9754S"
    assert new_product[6] == PRODUCT_9754S_URL
    assert "9754S" in new_product[7]
    assert new_product[8] == sha256(PAGE_9754S.encode("utf-8")).hexdigest()
    assert "AMD EPYC 9654" in (new_product[11] or "")

    verified_rows = [row for row in rows if row[0] == "existing_verified"]
    assert len(verified_rows) == 6
    assert {row[2] for row in verified_rows} == {"AMD EPYC 9654"}
    for row in verified_rows:
        assert row[6] == PRODUCT_9654_URL
        assert row[7]
        assert row[8] == sha256(AMD_9654_PAGE.encode("utf-8")).hexdigest()


def test_run_catalog_report_rejects_non_local_mongodb() -> None:
    settings = Settings(
        mongodb_uri="mongodb://example.com:27017",
        official_source_domains=ALLOWED,
    )
    with pytest.raises(ValueError, match="local MongoDB"):
        run_catalog_report(
            catalog_urls=[CATALOG_9004_URL],
            database=MemoryDatabase(),
            settings=settings,
            fetcher=ExplodingFetcher(),
        )


def test_cli_prints_run_metrics(monkeypatch, capsys) -> None:
    metrics = {
        "run_id": "run-cli",
        "products_discovered": 2,
        "matched_to_existing": 1,
        "existing_verified": 3,
        "existing_changed": 1,
        "new_product_proposals": 1,
        "unverifiable": 1,
        "recall_display": "1/1 (100.00%)",
        "recall_gaps": 3,
        "recall_gap_not_in_configured_catalogs": 2,
        "recall_gap_possible_naming_mismatch": 1,
        "recall_gap_catalog_fetch_failed": 0,
    }
    fake_result = {
        "metrics": metrics,
        "summary": {
            "catalog_failures": 0,
            "source_registry_total": 5,
            "source_registry_allowlisted": 3,
            "source_registry_blocked": 2,
        },
        "report_path": "reports/catalog_change_report.xlsx",
        "report_sha256": "deadbeef",
        "discovery_stats": {
            "snapshots_fetched": 0,
            "snapshots_reused": 1,
        },
        "run": {"run_id": "run-cli", "inserted": True},
    }
    monkeypatch.setattr(
        catalog_cli,
        "run_catalog_report",
        lambda **_kwargs: fake_result,
    )

    catalog_cli.main([])

    output = capsys.readouterr().out
    assert "Products discovered: 2" in output
    assert "Matched to existing: 1" in output
    assert "Existing verified (findings): 3" in output
    assert "Existing changed (findings): 1" in output
    assert "New product proposals: 1" in output
    assert "Unverifiable (findings): 1" in output
    assert "Recall against existing amd.com CPU entries: 1/1 (100.00%)" in output
    assert "Run ID: run-cli" in output
    assert "Report SHA-256: deadbeef" in output
    assert "Recall gaps: 3 (" in output
    assert "not_in_configured_catalogs=2" in output
    assert "possible_naming_mismatch=1" in output
    assert "catalog_fetch_failed=0" in output
    assert "Run stored: stored (idempotent)" in output
