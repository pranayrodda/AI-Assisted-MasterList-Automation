"""Task 9B: persisted catalog runs are idempotent and read-only queries work."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend.app.catalog_run_store import (
    CATALOG_FINDINGS_COLLECTION,
    CATALOG_RUNS_COLLECTION,
    CatalogRunError,
    ensure_catalog_run_indexes,
    get_catalog_run,
    latest_catalog_run,
    list_catalog_findings,
    list_catalog_recall_gaps,
    list_catalog_runs,
    persist_catalog_run,
    read_catalog_report_download,
)
from tests.review_fakes import MemoryDatabase


FIXED_TIME = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
REPORT_BYTES = b"PK\x03\x04-fake-xlsx-bytes"


def _finding(run_index: int, category: str) -> dict:
    return {
        "category": category,
        "list_type": "CPU",
        "model": f"AMD EPYC 96{run_index}4",
        "field": "core_count",
        "old_value": "64",
        "new_value": "96",
        "source_url": "https://www.amd.com/en/products/x.html",
        "evidence_snippet": "# of CPU Cores\n96",
        "snapshot_hash": "abc123",
        "run_id": "",
        "reason": "values_differ",
        "candidate_suggestions": [],
    }


def _persist(database: MemoryDatabase, run_id: str, *, findings=None):
    return persist_catalog_run(
        database,
        run_id=run_id,
        started_at=FIXED_TIME,
        finished_at=FIXED_TIME,
        metrics={"run_id": run_id, "products_discovered": 2},
        config={"catalog_urls": ["https://www.amd.com/catalog.html"]},
        report_sha256="sha-of-report",
        report_path="reports/catalog_change_report.xlsx",
        findings=(
            findings
            if findings is not None
            else [
                _finding(1, "existing_verified"),
                _finding(2, "new_product"),
            ]
        ),
        recall_gaps=[
            {
                "list_type": "CPU",
                "model": "AMD EPYC 7281",
                "source_url": "https://www.amd.com/en/products/y.html",
                "batch_id": "batch-1",
                "row_number": 3,
                "reason": "not_in_configured_catalogs",
                "candidate_suggestion": "",
                "run_id": run_id,
            }
        ],
        report_xlsx=REPORT_BYTES,
    )


def test_persist_is_idempotent_by_run_id() -> None:
    database = MemoryDatabase()
    ensure_catalog_run_indexes(database)

    first = _persist(database, "run-1")
    second = _persist(database, "run-1")

    assert first == {"run_id": "run-1", "inserted": True}
    assert second == {"run_id": "run-1", "inserted": False}
    assert len(database[CATALOG_RUNS_COLLECTION].documents) == 1
    assert len(database[CATALOG_FINDINGS_COLLECTION].documents) == 2
    # The stored run keeps its original content; reruns never mutate it.
    stored = database[CATALOG_RUNS_COLLECTION].documents[0]
    assert stored["report_sha256"] == "sha-of-report"
    assert stored["report_xlsx"] == REPORT_BYTES
    assert stored["metrics"]["run_id"] == "run-1"
    assert stored["started_at"] == FIXED_TIME
    assert stored["finished_at"] == FIXED_TIME
    assert [doc["finding_index"] for doc in database[CATALOG_FINDINGS_COLLECTION].documents] == [0, 1]


def test_list_and_get_runs_empty_state() -> None:
    database = MemoryDatabase()
    assert list_catalog_runs(database) == ([], 0)
    assert get_catalog_run(database, "run-missing") is None
    assert latest_catalog_run(database) is None
    with pytest.raises(CatalogRunError) as excinfo:
        list_catalog_recall_gaps(database, "run-missing")
    assert excinfo.value.status_code == 404
    with pytest.raises(CatalogRunError) as excinfo:
        read_catalog_report_download(database, "run-missing")
    assert excinfo.value.status_code == 404


def test_runs_are_listed_newest_first_and_run_detail_hides_binary() -> None:
    database = MemoryDatabase()
    _persist(database, "run-a")
    _persist(database, "run-b")

    rows, total = list_catalog_runs(database)
    assert total == 2
    assert [row["run_id"] for row in rows] == ["run-b", "run-a"]
    assert "report_xlsx" not in rows[0]
    assert rows[0]["report_available"] is True
    assert rows[0]["recall_gaps"][0]["model"] == "AMD EPYC 7281"

    detail = get_catalog_run(database, "run-a")
    assert detail is not None
    assert detail["run_id"] == "run-a"
    assert detail["metrics"]["products_discovered"] == 2
    assert detail["config"]["catalog_urls"] == [
        "https://www.amd.com/catalog.html"
    ]
    assert "report_xlsx" not in detail
    assert detail["report_available"] is True
    assert latest_catalog_run(database)["run_id"] == "run-b"


def test_findings_filtering_and_pagination() -> None:
    database = MemoryDatabase()
    findings = [_finding(1, "existing_verified")] * 3 + [
        _finding(2, "new_product")
    ]
    _persist(database, "run-1", findings=findings)

    rows, total = list_catalog_findings(database, "run-1")
    assert total == 4
    assert len(rows) == 4
    assert [row["finding_index"] for row in rows if "finding_index" in row] == []
    assert rows[0]["category"] == "existing_verified"

    filtered, filtered_total = list_catalog_findings(
        database, "run-1", category="new_product"
    )
    assert filtered_total == 1
    assert [row["model"] for row in filtered] == ["AMD EPYC 9624"]

    page_two, total = list_catalog_findings(
        database, "run-1", page=2, page_size=3
    )
    assert total == 4
    assert len(page_two) == 1

    missing_rows, missing_total = list_catalog_findings(
        database, "run-missing"
    )
    assert (missing_rows, missing_total) == ([], 0)


def test_recall_gaps_and_download() -> None:
    database = MemoryDatabase()
    _persist(database, "run-1")

    gaps = list_catalog_recall_gaps(database, "run-1")
    assert len(gaps) == 1
    assert gaps[0]["reason"] == "not_in_configured_catalogs"
    assert gaps[0]["candidate_suggestion"] == ""

    content, digest = read_catalog_report_download(database, "run-1")
    assert content == REPORT_BYTES
    assert digest == "sha-of-report"


def test_download_requires_stored_report() -> None:
    database = MemoryDatabase()
    persist_catalog_run(
        database,
        run_id="run-no-report",
        started_at=FIXED_TIME,
        finished_at=FIXED_TIME,
        metrics={},
        config={},
        report_sha256="",
        report_path="",
        findings=[],
        recall_gaps=[],
    )
    with pytest.raises(CatalogRunError) as excinfo:
        read_catalog_report_download(database, "run-no-report")
    assert excinfo.value.status_code == 404
    detail = get_catalog_run(database, "run-no-report")
    assert detail["report_available"] is False
