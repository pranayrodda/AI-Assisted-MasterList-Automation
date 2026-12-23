from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.main import app
from backend.app.masterlist_upload_store import UPLOAD_ENTRIES_COLLECTION
from backend.app.proposal_service import PROPOSAL_COLLECTION
from backend.app.spec_extraction import (
    ExtractionResult,
    SnapshotDocument,
    SpecificationExtractor,
)
from backend.app.verification_readiness import compute_verification_breakdown
from tests.review_fakes import SOURCE_URL, memory_client, seed_batch, seed_entry

INTEL_URL = "https://www.intel.com/content/www/us/en/products/cpu/example"
NON_ALLOWLISTED_URL = "https://www.example.com/products/cpu/example"
OS_BATCH_ROWS = 2


def test_dashboard_metrics_classifies_entries_and_sums_to_total(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_batch(database, "batch-1")
    seed_entry(database, "batch-1", 1, entry_id="entry-1", source_url=SOURCE_URL)
    seed_entry(database, "batch-1", 2, entry_id="entry-2", source_url=None)
    seed_entry(
        database,
        "batch-1",
        3,
        entry_id="entry-3",
        source_url=None,
        list_type="OS",
        fields={"Canonical Value (Enum)": "Windows 11"},
    )
    seed_entry(
        database,
        "batch-1",
        4,
        entry_id="entry-4",
        source_url=NON_ALLOWLISTED_URL,
    )
    seed_entry(
        database,
        "batch-1",
        5,
        entry_id="entry-5",
        source_url=INTEL_URL,
    )
    seed_entry(database, "batch-1", 6, entry_id="entry-6", source_url=SOURCE_URL)
    database[UPLOAD_ENTRIES_COLLECTION].documents[5]["verification_status"] = "verified"
    seed_entry(database, "batch-1", 7, entry_id="entry-7", source_url=SOURCE_URL)
    database[PROPOSAL_COLLECTION].insert_one(
        {
            "batch_id": "batch-1",
            "uploaded_entry_id": "entry-7",
            "field_path": "tdp",
            "comparison_status": "VERIFIED",
        }
    )
    # Incomplete batches and their entries must not be counted.
    seed_batch(database, "batch-processing", status="processing")
    seed_entry(
        database,
        "batch-processing",
        1,
        entry_id="processing-entry",
        source_url=SOURCE_URL,
    )

    with TestClient(app) as api:
        response = api.get("/masterlist/dashboard/metrics")
        alias_response = api.get("/masterlist/metrics")

    assert response.status_code == 200
    payload = response.json()
    assert payload["total_entries"] == 7
    assert payload["verifiable_pending"] == 1
    assert payload["verified_or_processed"] == 2
    assert payload["not_verifiable"] == 4
    assert payload["not_verifiable_reasons"] == {
        "no_source_url": 1,
        "unsupported_list_type": 1,
        "domain_not_allowlisted": 1,
        "no_extractor_for_source": 1,
    }
    assert (
        payload["verifiable_pending"]
        + payload["verified_or_processed"]
        + payload["not_verifiable"]
        == payload["total_entries"]
    )
    assert sum(payload["not_verifiable_reasons"].values()) == payload["not_verifiable"]
    # Deprecated legacy field mirrors raw verification_status == "pending" rows.
    assert payload["pending_verification"] == 6
    assert alias_response.status_code == 200
    assert alias_response.json() == payload


def test_batch_detail_exposes_breakdown_for_zero_verifiable_os_batch(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_batch(database, "os-batch")
    for row_number in range(1, OS_BATCH_ROWS + 1):
        seed_entry(
            database,
            "os-batch",
            row_number,
            entry_id=f"os-entry-{row_number}",
            source_url=None,
            list_type="OS",
            fields={"Canonical Value (Enum)": f"OS {row_number}"},
        )

    with TestClient(app) as api:
        response = api.get("/masterlist/batches/os-batch")

    assert response.status_code == 200
    payload = response.json()
    assert payload["total_entries"] == OS_BATCH_ROWS
    assert payload["verification_status_summary"] == {"pending": OS_BATCH_ROWS}
    assert payload["verification_breakdown"] == {
        "total_entries": OS_BATCH_ROWS,
        "verifiable_pending": 0,
        "verified_or_processed": 0,
        "not_verifiable": OS_BATCH_ROWS,
        "not_verifiable_reasons": {
            "no_source_url": 0,
            "unsupported_list_type": OS_BATCH_ROWS,
            "domain_not_allowlisted": 0,
            "no_extractor_for_source": 0,
        },
    }


def test_breakdown_uses_registry_and_configured_allowlist_not_hardcoded_values(
    monkeypatch,
) -> None:
    class CustomOsExtractor(SpecificationExtractor):
        name = "custom-os"
        parser_version = "custom-v1"
        domains = ("example.org",)
        list_types = ("OS",)

        def extract(self, snapshot: SnapshotDocument) -> ExtractionResult:
            return ExtractionResult(
                extractor_name=self.name,
                parser_version=self.parser_version,
                attributes={},
            )

    monkeypatch.setattr(
        "backend.app.spec_extraction.base._REGISTERED_EXTRACTORS",
        [CustomOsExtractor()],
    )
    settings = Settings(
        mongodb_uri="mongodb://127.0.0.1:27017",
        official_source_domains="example.org",
    )
    breakdown = compute_verification_breakdown(
        [
            {
                "batch_id": "batch-1",
                "_id": "entry-1",
                "row_number": 1,
                "list_type": "OS",
                "source_url": "https://docs.example.org/os/windows-11",
                "verification_status": "pending",
            },
            {
                "batch_id": "batch-1",
                "_id": "entry-2",
                "row_number": 2,
                "list_type": "CPU",
                "source_url": SOURCE_URL,
                "verification_status": "pending",
            },
        ],
        settings,
    )

    assert breakdown["verifiable_pending"] == 1
    assert breakdown["not_verifiable"] == 1
    assert breakdown["not_verifiable_reasons"]["unsupported_list_type"] == 1
