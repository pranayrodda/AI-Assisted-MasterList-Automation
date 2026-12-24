"""Task 9B: read-only catalog discovery and source registry API endpoints."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient
from pymongo.errors import PyMongoError

from backend.app.catalog_run_store import (
    CATALOG_RUNS_COLLECTION,
    persist_catalog_run,
)
from backend.app.main import app
from backend.app.source_registry import register_source
from tests.review_fakes import ALLOWED, memory_client


FIXED_TIME = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
REPORT_BYTES = b"PK\x03\x04-fake-xlsx-content"


def _finding(index: int, category: str, model: str) -> dict:
    return {
        "category": category,
        "list_type": "CPU",
        "model": model,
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


def _persist_run(
    database,
    run_id: str,
    *,
    started_at: datetime = FIXED_TIME,
    findings: list[dict] | None = None,
    report_xlsx: bytes | None = REPORT_BYTES,
) -> dict:
    return persist_catalog_run(
        database,
        run_id=run_id,
        started_at=started_at,
        finished_at=FIXED_TIME,
        metrics={
            "run_id": run_id,
            "products_discovered": 2,
            "matched_to_existing": 1,
            "new_product_proposals": 1,
            "recall_display": "1/2 (50.00%)",
            "recall_gaps": 1,
        },
        config={"catalog_urls": ["https://www.amd.com/catalog.html"]},
        report_sha256="sha256-of-report",
        report_path="reports/catalog_change_report.xlsx",
        findings=(
            findings
            if findings is not None
            else [
                _finding(0, "existing_verified", "AMD EPYC 9654"),
                _finding(1, "new_product", "AMD EPYC 4465P"),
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
        report_xlsx=report_xlsx,
    )


def test_catalog_endpoints_empty_state(memory_client) -> None:
    with TestClient(app) as client:
        runs = client.get("/masterlist/catalog/runs")
        assert runs.status_code == 200
        assert runs.json() == {
            "total": 0,
            "limit": 20,
            "offset": 0,
            "runs": [],
        }

        detail = client.get("/masterlist/catalog/runs/run-missing")
        assert detail.status_code == 404

        findings = client.get(
            "/masterlist/catalog/runs/run-missing/findings"
        )
        assert findings.status_code == 404

        gaps = client.get(
            "/masterlist/catalog/runs/run-missing/recall-gaps"
        )
        assert gaps.status_code == 404

        download = client.get(
            "/masterlist/catalog/runs/run-missing/download"
        )
        assert download.status_code == 404

        metrics = client.get("/masterlist/dashboard/metrics")
        assert metrics.status_code == 200
        assert metrics.json()["latest_run"] is None

        registry = client.get("/masterlist/registry/summary")
        assert registry.status_code == 200
        payload = registry.json()
        assert payload["total"] == 0
        assert payload["by_kind"] == {
            "announcement": 0,
            "catalog": 0,
            "product": 0,
        }
        assert payload["sources"] == []


def test_catalog_runs_listed_newest_first_and_detail(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    older = datetime(2026, 12, 20, tzinfo=timezone.utc)
    _persist_run(database, "run-older", started_at=older)
    _persist_run(database, "run-newer")

    with TestClient(app) as client:
        response = client.get("/masterlist/catalog/runs")
        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] == 2
        assert [run["run_id"] for run in payload["runs"]] == [
            "run-newer",
            "run-older",
        ]
        assert payload["runs"][0]["report_available"] is True
        assert "report_xlsx" not in payload["runs"][0]

        detail = client.get("/masterlist/catalog/runs/run-older")
        assert detail.status_code == 200
        body = detail.json()
        assert body["run_id"] == "run-older"
        assert body["metrics"]["products_discovered"] == 2
        assert body["metrics"]["recall_display"] == "1/2 (50.00%)"
        assert body["config"]["catalog_urls"] == [
            "https://www.amd.com/catalog.html"
        ]
        assert body["report_sha256"] == "sha256-of-report"
        assert body["report_available"] is True
        assert "report_xlsx" not in body


def test_catalog_run_persistence_is_idempotent_by_run_id(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    first = _persist_run(database, "run-1")
    second = _persist_run(database, "run-1")
    assert first["inserted"] is True
    assert second["inserted"] is False

    with TestClient(app) as client:
        response = client.get("/masterlist/catalog/runs")
        assert response.json()["total"] == 1
        findings = client.get("/masterlist/catalog/runs/run-1/findings")
        assert findings.json()["total"] == 2
    assert len(database[CATALOG_RUNS_COLLECTION].documents) == 1


def test_catalog_findings_filtering_pagination_and_validation(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    _persist_run(
        database,
        "run-1",
        findings=[
            _finding(0, "existing_verified", "AMD EPYC 9654"),
            _finding(1, "existing_verified", "AMD EPYC 9754"),
            _finding(2, "new_product", "AMD EPYC 4465P"),
        ],
    )

    with TestClient(app) as client:
        all_rows = client.get("/masterlist/catalog/runs/run-1/findings")
        assert all_rows.status_code == 200
        body = all_rows.json()
        assert body["total"] == 3
        assert len(body["findings"]) == 3
        assert body["page"] == 1

        filtered = client.get(
            "/masterlist/catalog/runs/run-1/findings",
            params={"category": "new_product"},
        )
        assert filtered.status_code == 200
        body = filtered.json()
        assert body["total"] == 1
        assert [row["model"] for row in body["findings"]] == [
            "AMD EPYC 4465P"
        ]

        page_two = client.get(
            "/masterlist/catalog/runs/run-1/findings",
            params={"page": 2, "page_size": 2},
        )
        assert page_two.status_code == 200
        body = page_two.json()
        assert body["total"] == 3
        assert len(body["findings"]) == 1

        invalid = client.get(
            "/masterlist/catalog/runs/run-1/findings",
            params={"category": "made_up"},
        )
        assert invalid.status_code == 422


def test_catalog_recall_gaps_and_download(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    _persist_run(database, "run-1")

    with TestClient(app) as client:
        gaps = client.get("/masterlist/catalog/runs/run-1/recall-gaps")
        assert gaps.status_code == 200
        body = gaps.json()
        assert body["run_id"] == "run-1"
        assert body["total"] == 1
        assert body["recall_gaps"][0]["reason"] == "not_in_configured_catalogs"

        download = client.get("/masterlist/catalog/runs/run-1/download")
        assert download.status_code == 200
        assert download.content == REPORT_BYTES
        assert download.headers["X-Report-SHA256"] == "sha256-of-report"
        assert (
            download.headers["Content-Disposition"]
            == 'attachment; filename="catalog_change_report_run-1.xlsx"'
        )

    without_report = _persist_run(
        database,
        "run-no-report",
        report_xlsx=None,
    )
    assert without_report["inserted"] is True
    with TestClient(app) as client:
        missing = client.get("/masterlist/catalog/runs/run-no-report/download")
        assert missing.status_code == 404
        detail = client.get("/masterlist/catalog/runs/run-no-report")
        assert detail.json()["report_available"] is False


def test_dashboard_metrics_include_latest_run(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    _persist_run(
        database,
        "run-older",
        started_at=datetime(2026, 12, 20, tzinfo=timezone.utc),
    )
    _persist_run(database, "run-newer")

    with TestClient(app) as client:
        response = client.get("/masterlist/dashboard/metrics")
        assert response.status_code == 200
        latest = response.json()["latest_run"]
        assert latest["run_id"] == "run-newer"
        assert latest["metrics"]["products_discovered"] == 2
        assert latest["report_sha256"] == "sha256-of-report"
        # The legacy alias carries the same payload.
        alias = client.get("/masterlist/metrics").json()
        assert alias["latest_run"]["run_id"] == "run-newer"


def test_registry_summary_breakdowns_and_sources(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    register_source(
        database,
        "https://www.amd.com/en/products/processors/server/epyc/9004/"
        "amd-epyc-9654",
        list_type="CPU",
        added_from="test",
        configured_domains=ALLOWED,
    )
    register_source(
        database,
        "https://www.techpowerup.com/cpu-specs/",
        list_type="CPU",
        added_from="test",
        configured_domains=ALLOWED,
    )

    with TestClient(app) as client:
        response = client.get("/masterlist/registry/summary")
        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] == 2
        assert payload["allowlisted"] == 1
        assert payload["blocked"] == 1
        assert payload["by_status"] == {"active": 1, "blocked": 1}
        assert payload["by_list_type"] == {"CPU": 2}
        assert payload["by_domain"] == {
            "amd.com": 1,
            "www.techpowerup.com": 1,
        }
        assert payload["by_extractor"]["amd_cpu"] == 1
        assert payload["by_block_reason"] == {"domain_not_allowed": 1}
        assert len(payload["sources"]) == 2
        assert [row["domain"] for row in payload["sources"]] == [
            "amd.com",
            "www.techpowerup.com",
        ]
        assert payload["sources"][0]["url"].startswith("https://www.amd.com/")
        assert "registry_id" not in payload["sources"][0]


def test_catalog_endpoints_return_503_on_database_errors(
    memory_client,
    monkeypatch,
) -> None:
    def _boom(*_args, **_kwargs):
        raise PyMongoError("simulated database failure")

    with TestClient(app) as client:
        monkeypatch.setattr(
            "backend.app.main.list_catalog_runs", _boom
        )
        response = client.get("/masterlist/catalog/runs")
        assert response.status_code == 503
        assert response.json()["detail"] == "Catalog runs are unavailable."
