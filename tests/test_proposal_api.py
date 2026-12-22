from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from pymongo.errors import PyMongoError

from backend.app.config import Settings
from backend.app.main import app
from backend.app.masterlist_upload_store import (
    UPLOAD_BATCH_COLLECTION,
    UPLOAD_ENTRIES_COLLECTION,
)
from backend.app.proposal_service import (
    EXTRACTION_COLLECTION,
    PROPOSAL_COLLECTION,
    analyze_batch_proposals,
)
from backend.app.source_fetch_service import SNAPSHOT_COLLECTION
from backend.app.spec_extraction import (
    AttributeEvidence,
    ExtractionResult,
    SnapshotDocument,
    SpecificationExtractor,
)


ALLOWED = (
    "amd.com,intel.com,dell.com,aws.amazon.com,"
    "learn.microsoft.com,cloud.google.com"
)
SOURCE_URL = "https://www.amd.com/en/products/processors/server/epyc/9004/amd-epyc-9654"
AMD_9654_PAGE = "\n".join(
    [
        "AMD EPYC™ 9654",
        "Product Family",
        "AMD EPYC™ 9004 Series",
        "Product Line",
        "AMD EPYC™ 9654",
        "# of CPU Cores",
        "96",
        "# of Threads",
        "192",
        "Max. Boost Clock",
        "Up to 3.7GHz",
        "Base Clock",
        "2.4GHz",
        "L3 Cache",
        "384MB",
        "Default TDP",
        "360W",
        "Socket",
        "SP5",
    ]
)
MISSING_SPEC_PAGE = "\n".join(
    [
        "AMD EPYC™ 9654",
        "Product Line",
        "AMD EPYC™ 9654",
        "# of CPU Cores",
        "96",
        "# of Threads",
        "192",
        "Base Clock",
        "2.4GHz",
        "Max. Boost Clock",
        "Up to 3.7GHz",
    ]
)
FULL_ENTRY_FIELDS = {
    "CPUModel": "AMD EPYC 9654",
    "Family": "Genoa",
    "Model": "EPYC 9004",
    "CPUManufacturer": "AMD",
    "No.ofCores": "96",
    "Threads": "192",
    "Base Clock": "2.4 GHz",
    "Max Boost Clock": "3.7GHz",
    "L3 Cache": "384 MB",
    "Default TDP": "360W",
    "Socket": "Socket SP5",
}


class MemoryCursor:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows

    def sort(self, key: str, direction: int):
        self.rows.sort(
            key=lambda row: row.get(key),
            reverse=direction < 0,
        )
        return self

    def limit(self, limit: int):
        self.rows = self.rows[:limit]
        return self

    def skip(self, offset: int):
        self.rows = self.rows[offset:]
        return self

    def __iter__(self):
        return iter(self.rows)


class MemoryCollection:
    def __init__(self) -> None:
        self.documents: list[dict] = []
        self.indexes: list[tuple[object, bool]] = []
        self.fail_inserts = False

    def create_index(self, keys, unique: bool = False, **_kwargs) -> None:
        self.indexes.append((keys, unique))

    def insert_one(self, document: dict) -> None:
        if self.fail_inserts:
            raise PyMongoError("simulated database failure")
        self.documents.append(
            {**document, "_id": document.get("_id", str(len(self.documents) + 1))}
        )

    def replace_one(
        self,
        query: dict,
        replacement: dict,
        upsert: bool = False,
    ) -> None:
        for index, document in enumerate(self.documents):
            if all(document.get(key) == value for key, value in query.items()):
                self.documents[index] = {
                    **replacement,
                    "_id": document.get("_id"),
                }
                return
        if upsert:
            self.documents.append(
                {
                    **replacement,
                    "_id": replacement.get("_id", str(len(self.documents) + 1)),
                }
            )

    def update_one(self, query: dict, update: dict) -> None:
        for document in self.documents:
            if all(document.get(key) == value for key, value in query.items()):
                for key, value in (update.get("$set") or {}).items():
                    document[key] = value
                for key in (update.get("$unset") or {}):
                    document.pop(key, None)
                return

    def find_one(self, query: dict, projection: dict | None = None) -> dict | None:
        for document in self.documents:
            if all(document.get(key) == value for key, value in query.items()):
                return self._project(document, projection)
        return None

    @staticmethod
    def _project(document: dict, projection: dict | None) -> dict:
        if not projection:
            return dict(document)
        included = {key for key, enabled in projection.items() if enabled}
        if included:
            result = {key: document[key] for key in included if key in document}
            if projection.get("_id", 1) and "_id" in document:
                result["_id"] = document["_id"]
            return result
        return {
            key: value
            for key, value in document.items()
            if projection.get(key) != 0
        }

    def find(self, query: dict, projection: dict | None = None):
        rows = []
        for document in self.documents:
            matched = True
            for key, value in query.items():
                if isinstance(value, dict) and "$gte" in value:
                    matched = document.get(key) >= value["$gte"]
                else:
                    matched = document.get(key) == value
                if not matched:
                    break
            if matched:
                rows.append(self._project(document, projection))
        return MemoryCursor(rows)

    def count_documents(self, query: dict) -> int:
        return len(list(self.find(query)))


class MemoryDatabase:
    def __init__(self) -> None:
        self.collections: dict[str, MemoryCollection] = {}

    def __getitem__(self, name: str) -> MemoryCollection:
        return self.collections.setdefault(name, MemoryCollection())


class MemoryMongoClient:
    def __init__(self) -> None:
        self.database = MemoryDatabase()
        self.database_names: list[str] = []

    def __getitem__(self, name: str) -> MemoryDatabase:
        self.database_names.append(name)
        return self.database


@pytest.fixture
def memory_client(monkeypatch) -> MemoryMongoClient:
    client = MemoryMongoClient()
    monkeypatch.setattr("backend.app.main.get_mongo_client", lambda: client)
    monkeypatch.setattr(
        "backend.app.main.get_settings",
        lambda: Settings(
            mongodb_uri="mongodb://127.0.0.1:27017",
            official_source_domains=ALLOWED,
        ),
    )
    return client


def _seed_batch(
    database: MemoryDatabase,
    batch_id: str = "batch-1",
    *,
    status: str = "completed",
) -> None:
    database[UPLOAD_BATCH_COLLECTION].insert_one(
        {
            "_id": batch_id,
            "batch_id": batch_id,
            "processing_status": status,
        }
    )


def _seed_entry(
    database: MemoryDatabase,
    batch_id: str = "batch-1",
    row_number: int = 1,
    *,
    fields: dict | None = None,
    source_url: str | None = SOURCE_URL,
    entry_id: str | None = None,
    list_type: str = "CPU",
) -> str:
    entry_fields = dict(fields or FULL_ENTRY_FIELDS)
    entry = {
        "_id": entry_id or f"entry-{row_number}",
        "batch_id": batch_id,
        "list_type": list_type,
        "row_number": row_number,
        "product_key": entry_fields.get("CPUModel"),
        "original_fields": entry_fields,
        "source_url": source_url,
        "verification_status": "pending",
        "uploaded_at": datetime(2026, 12, 22, tzinfo=timezone.utc),
    }
    database[UPLOAD_ENTRIES_COLLECTION].insert_one(entry)
    return entry["_id"]


def _seed_snapshot(
    database: MemoryDatabase,
    snapshot_id: str = "snapshot-1",
    *,
    canonical_url: str = SOURCE_URL,
    text: str = AMD_9654_PAGE,
    fetched_at: datetime | None = None,
) -> dict:
    snapshot = {
        "snapshot_id": snapshot_id,
        "source_id": "source-1",
        "canonical_url": canonical_url,
        "final_url": canonical_url,
        "fetched_at": fetched_at
        or datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc),
        "http_status": 200,
        "content_hash": "hash-1",
        "cleaned_page_text": text,
        "fetch_status": "success",
        "error_category": None,
        "parser_version": "html-text-v1",
        "cached": False,
    }
    database[SNAPSHOT_COLLECTION].insert_one(snapshot)
    return snapshot


def _seed_full_dataset(
    database: MemoryDatabase,
    *,
    batch_id: str = "batch-1",
    fields: dict | None = None,
    snapshot_text: str = AMD_9654_PAGE,
    row_number: int = 1,
    entry_id: str | None = None,
) -> dict:
    _seed_batch(database, batch_id)
    _seed_entry(
        database,
        batch_id,
        row_number,
        fields=fields,
        entry_id=entry_id,
    )
    snapshot = _seed_snapshot(database, text=snapshot_text)
    return snapshot


def test_upload_analyze_and_proposals_end_to_end(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    row = {
        **FULL_ENTRY_FIELDS,
        "Source URL": SOURCE_URL + "?utm_source=test",
    }

    with TestClient(app) as api:
        upload = api.post(
            "/masterlist/upload",
            files={
                "file": (
                    "cpu-masterlist.json",
                    json.dumps({"list_type": "CPU", "rows": [row]}).encode(),
                    "application/json",
                )
            },
        )
        assert upload.status_code == 201
        batch_id = upload.json()["batch_id"]
        _seed_snapshot(database)

        response = api.post(f"/masterlist/batches/{batch_id}/analyze")
        proposals_response = api.get(
            f"/masterlist/batches/{batch_id}/proposals"
        )

    assert response.status_code == 200
    summary = response.json()
    assert summary["entries_total"] == 1
    assert summary["entries_analyzed"] == 1
    assert summary["entries_skipped"] == 0
    assert summary["snapshots_used"] == 1
    assert summary["extractions_created"] == 1
    assert summary["proposals_created"] == 8
    assert summary["proposal_status_summary"] == {
        "FORMAT_DIFFERENCE": 5,
        "VERIFIED": 3,
    }

    assert proposals_response.status_code == 200
    payload = proposals_response.json()
    assert payload["batch_id"] == batch_id
    assert payload["total"] == 8
    assert payload["limit"] == 100
    assert payload["offset"] == 0
    proposals = payload["proposals"]
    assert len(proposals) == 8
    by_field = {proposal["field_path"]: proposal for proposal in proposals}
    assert by_field["core_count"]["comparison_status"] == "VERIFIED"
    assert by_field["thread_count"]["comparison_status"] == "VERIFIED"
    assert by_field["tdp"]["comparison_status"] == "VERIFIED"
    assert by_field["processor_model"]["comparison_status"] == "FORMAT_DIFFERENCE"
    assert by_field["base_clock"]["comparison_status"] == "FORMAT_DIFFERENCE"
    assert by_field["boost_clock"]["comparison_status"] == "FORMAT_DIFFERENCE"
    assert by_field["l3_cache"]["comparison_status"] == "FORMAT_DIFFERENCE"
    assert by_field["socket"]["comparison_status"] == "FORMAT_DIFFERENCE"
    assert by_field["base_clock"]["original_value"] == "2.4 GHz"
    assert by_field["base_clock"]["proposed_value"] == "2.4 GHz"

    required_keys = {
        "proposal_id",
        "batch_id",
        "uploaded_entry_id",
        "product_key",
        "field_path",
        "original_value",
        "proposed_value",
        "comparison_status",
        "evidence_reference",
        "source_url",
        "snapshot_id",
        "parser_version",
        "review_status",
        "created_at",
        "evidence",
    }
    for proposal in proposals:
        assert required_keys.issubset(proposal)
        assert proposal["review_status"] == "pending"
        assert proposal["batch_id"] == batch_id
        assert proposal["product_key"] == "AMD EPYC 9654"
        assert proposal["uploaded_entry_id"]
        assert proposal["source_url"] == SOURCE_URL
        assert proposal["snapshot_id"] == "snapshot-1"
        assert proposal["parser_version"] == "amd-cpu-text-v1"
        assert proposal["evidence_reference"]
        evidence = proposal["evidence"]
        assert evidence["supporting_text"] in AMD_9654_PAGE
        assert evidence["source_url"] == SOURCE_URL
        assert evidence["snapshot_id"] == "snapshot-1"
        assert evidence["extraction_method"]
        assert evidence["parser_version"] == "amd-cpu-text-v1"
        assert isinstance(evidence["extraction_timestamp"], str)

    entries = database[UPLOAD_ENTRIES_COLLECTION].documents
    assert len(entries) == 1
    assert entries[0]["original_fields"] == row
    assert entries[0]["verification_status"] == "pending"
    assert len(database[SNAPSHOT_COLLECTION].documents) == 1
    assert memory_client.database_names
    assert set(memory_client.database_names) == {"masterlist_automation_poc"}


def test_reprocessing_same_batch_and_snapshot_does_not_duplicate_proposals(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    _seed_full_dataset(database)

    with TestClient(app) as api:
        first = api.post("/masterlist/batches/batch-1/analyze")
        proposals_first = api.get("/masterlist/batches/batch-1/proposals").json()
        second = api.post("/masterlist/batches/batch-1/analyze")
        proposals_second = api.get("/masterlist/batches/batch-1/proposals").json()

    assert first.status_code == 200
    assert first.json()["proposals_created"] == 8
    assert second.status_code == 200
    assert second.json()["proposals_created"] == 0
    assert second.json()["proposals_existing"] == 8
    assert second.json()["extractions_created"] == 0
    assert second.json()["extractions_reused"] == 1
    assert proposals_first["total"] == 8
    assert proposals_second["total"] == 8
    assert {
        item["proposal_id"] for item in proposals_first["proposals"]
    } == {item["proposal_id"] for item in proposals_second["proposals"]}
    assert len(database[PROPOSAL_COLLECTION].documents) == 8
    assert len(database[EXTRACTION_COLLECTION].documents) == 1
    proposal_indexes = database[PROPOSAL_COLLECTION].indexes
    assert any(
        isinstance(keys, list) and unique
        for keys, unique in proposal_indexes
    )


def test_api_pagination_and_status_filters(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    _seed_batch(database)
    _seed_entry(database, "batch-1", 1, entry_id="entry-1")
    _seed_entry(database, "batch-1", 2, entry_id="entry-2")
    _seed_snapshot(database)

    with TestClient(app) as api:
        analyze = api.post("/masterlist/batches/batch-1/analyze")
        page_one = api.get(
            "/masterlist/batches/batch-1/proposals",
            params={"limit": 5, "offset": 0},
        )
        page_two = api.get(
            "/masterlist/batches/batch-1/proposals",
            params={"limit": 5, "offset": 5},
        )
        last_page = api.get(
            "/masterlist/batches/batch-1/proposals",
            params={"limit": 5, "offset": 15},
        )
        verified = api.get(
            "/masterlist/batches/batch-1/proposals",
            params={"comparison_status": "VERIFIED"},
        )
        pending = api.get(
            "/masterlist/batches/batch-1/proposals",
            params={"review_status": "pending"},
        )
        approved = api.get(
            "/masterlist/batches/batch-1/proposals",
            params={"review_status": "approved"},
        )
        bad_limit = api.get(
            "/masterlist/batches/batch-1/proposals",
            params={"limit": 0},
        )
        bad_offset = api.get(
            "/masterlist/batches/batch-1/proposals",
            params={"offset": -1},
        )

    assert analyze.status_code == 200
    assert analyze.json()["proposals_created"] == 16
    assert page_one.status_code == 200
    first = page_one.json()
    second = page_two.json()
    assert first["total"] == 16
    assert first["limit"] == 5
    assert first["offset"] == 0
    assert len(first["proposals"]) == 5
    assert len(second["proposals"]) == 5
    assert second["offset"] == 5
    assert {
        item["proposal_id"] for item in first["proposals"]
    }.isdisjoint({item["proposal_id"] for item in second["proposals"]})
    assert last_page.json()["total"] == 16
    assert len(last_page.json()["proposals"]) == 1
    assert verified.json()["total"] == 6
    assert {
        item["comparison_status"] for item in verified.json()["proposals"]
    } == {"VERIFIED"}
    assert pending.json()["total"] == 16
    assert approved.json()["total"] == 0
    assert bad_limit.status_code == 422
    assert bad_offset.status_code == 422


def test_similar_but_different_sku_is_rejected_without_spec_comparison(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    fields = {**FULL_ENTRY_FIELDS, "CPUModel": "AMD EPYC 9654P"}
    _seed_full_dataset(database, fields=fields)

    with TestClient(app) as api:
        analyze = api.post("/masterlist/batches/batch-1/analyze")
        proposals = api.get("/masterlist/batches/batch-1/proposals").json()

    assert analyze.status_code == 200
    assert analyze.json()["proposals_created"] == 8
    assert proposals["total"] == 8
    statuses = {
        item["comparison_status"] for item in proposals["proposals"]
    }
    assert statuses == {"IDENTITY_MISMATCH"}
    for proposal in proposals["proposals"]:
        assert proposal["proposed_value"] is None
        assert proposal["original_value"] == fields.get(
            proposal["source_field"],
            proposal["original_value"],
        )
        assert proposal["evidence"]["page_sku_tokens"] == ["9654"]
        assert proposal["evidence"]["entry_sku_tokens"] == ["9654p"]
        assert proposal["evidence"]["supporting_text"] in AMD_9654_PAGE


def test_genuine_value_difference_proposes_change_without_modifying_entry(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    fields = {
        **FULL_ENTRY_FIELDS,
        "No.ofCores": "64",
        "Default TDP": "280W",
    }
    _seed_full_dataset(database, fields=fields)

    with TestClient(app) as api:
        analyze = api.post("/masterlist/batches/batch-1/analyze")
        proposals = api.get("/masterlist/batches/batch-1/proposals").json()

    assert analyze.status_code == 200
    summary = analyze.json()
    assert summary["proposals_created"] == 8
    assert summary["proposal_status_summary"]["PROPOSED_CHANGE"] == 2
    by_field = {
        proposal["field_path"]: proposal
        for proposal in proposals["proposals"]
    }
    assert by_field["core_count"]["comparison_status"] == "PROPOSED_CHANGE"
    assert by_field["core_count"]["original_value"] == "64"
    assert by_field["core_count"]["proposed_value"] == "96"
    assert by_field["core_count"]["review_status"] == "pending"
    assert by_field["core_count"]["evidence"]["supporting_text"] in AMD_9654_PAGE
    assert by_field["tdp"]["comparison_status"] == "PROPOSED_CHANGE"
    assert by_field["tdp"]["original_value"] == "280W"
    assert by_field["tdp"]["proposed_value"] == "360 W"
    assert by_field["thread_count"]["comparison_status"] == "VERIFIED"
    entries = database[UPLOAD_ENTRIES_COLLECTION].documents
    assert entries[0]["original_fields"] == fields
    assert entries[0]["verification_status"] == "pending"


def test_missing_specifications_remain_cannot_verify(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    _seed_full_dataset(database, snapshot_text=MISSING_SPEC_PAGE)

    with TestClient(app) as api:
        analyze = api.post("/masterlist/batches/batch-1/analyze")
        proposals = api.get(
            "/masterlist/batches/batch-1/proposals",
            params={"limit": 100},
        ).json()

    assert analyze.status_code == 200
    by_field = {
        proposal["field_path"]: proposal
        for proposal in proposals["proposals"]
    }
    for attribute in ("l3_cache", "tdp", "socket"):
        proposal = by_field[attribute]
        assert proposal["comparison_status"] == "CANNOT_VERIFY"
        assert proposal["proposed_value"] is None
        assert proposal["evidence"]["verified"] is False
        assert proposal["evidence"]["supporting_text"] is None
        assert proposal["evidence"]["reason"] == "attribute_not_found"
    assert by_field["core_count"]["comparison_status"] == "VERIFIED"
    assert all(
        proposal["comparison_status"] != "PROPOSED_CHANGE"
        for proposal in proposals["proposals"]
    )


def test_fabricated_extractor_values_cannot_become_proposals(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    _seed_full_dataset(database)
    settings = Settings(
        mongodb_uri="mongodb://127.0.0.1:27017",
        official_source_domains=ALLOWED,
    )

    class FabricatedExtractor(SpecificationExtractor):
        name = "fabricated"
        parser_version = "fabricated-v1"
        domains = ("amd.com",)

        def extract(self, snapshot: SnapshotDocument) -> ExtractionResult:
            return ExtractionResult(
                extractor_name=self.name,
                parser_version=self.parser_version,
                attributes={
                    "processor_model": AttributeEvidence(
                        value="AMD EPYC™ 9654",
                        normalized_value="amd epyc 9654",
                        display_value="AMD EPYC 9654",
                        supporting_text="Product Line\nAMD EPYC™ 9654",
                        extraction_method="fabricated",
                    ),
                    "core_count": AttributeEvidence(
                        value="128",
                        normalized_value=128,
                        display_value="128",
                        supporting_text="# of CPU Cores\n96",
                        extraction_method="fabricated",
                    ),
                },
            )

    summary = analyze_batch_proposals(
        database,
        "batch-1",
        settings,
        extractor_override=FabricatedExtractor(),
    )
    proposals = database[PROPOSAL_COLLECTION].documents

    assert summary["proposals_created"] == 8
    core_proposal = next(
        item for item in proposals if item["field_path"] == "core_count"
    )
    assert core_proposal["comparison_status"] == "CANNOT_VERIFY"
    assert core_proposal["proposed_value"] is None
    assert core_proposal["evidence"]["reason"] == "value_not_in_supporting_text"
    assert core_proposal["evidence"]["supporting_text"] is None
    assert all(item["proposed_value"] is None for item in proposals
               if item["field_path"] == "core_count")
    other_proposals = [
        item for item in proposals if item["field_path"] != "processor_model"
    ]
    assert all(
        item["comparison_status"] == "CANNOT_VERIFY"
        for item in other_proposals
    )
    identity_proposal = next(
        item for item in proposals if item["field_path"] == "processor_model"
    )
    assert identity_proposal["comparison_status"] == "FORMAT_DIFFERENCE"


def test_entries_without_snapshot_or_supported_extractor_are_skipped(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    _seed_batch(database)
    _seed_entry(database, "batch-1", 1, entry_id="entry-1")
    _seed_entry(
        database,
        "batch-1",
        2,
        entry_id="entry-2",
        source_url="https://www.intel.com/content/www/us/en/products/cpu/example",
        fields={**FULL_ENTRY_FIELDS, "CPUModel": "Intel Xeon 8592+"},
    )

    with TestClient(app) as api:
        analyze = api.post("/masterlist/batches/batch-1/analyze")
        proposals = api.get("/masterlist/batches/batch-1/proposals").json()

    assert analyze.status_code == 200
    summary = analyze.json()
    assert summary["entries_total"] == 2
    assert summary["entries_analyzed"] == 0
    assert summary["entries_skipped"] == 2
    assert summary["skip_reasons"] == {
        "no_snapshot": 1,
        "unsupported_source": 1,
    }
    assert summary["proposals_created"] == 0
    assert proposals["total"] == 0


def test_analyze_and_proposals_api_validation_and_local_guard(
    monkeypatch,
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    _seed_batch(database, "processing-batch", status="processing")

    with TestClient(app) as api:
        missing_analyze = api.post("/masterlist/batches/missing/analyze")
        processing_analyze = api.post("/masterlist/batches/processing-batch/analyze")
        missing_proposals = api.get("/masterlist/batches/missing/proposals")
        processing_proposals = api.get(
            "/masterlist/batches/processing-batch/proposals"
        )

    assert missing_analyze.status_code == 404
    assert processing_analyze.status_code == 409
    assert missing_proposals.status_code == 404
    assert processing_proposals.status_code == 409

    calls: list[bool] = []
    monkeypatch.setattr(
        "backend.app.main.get_settings",
        lambda: Settings(
            mongodb_uri="mongodb://outside.example:27017",
            official_source_domains=ALLOWED,
        ),
    )
    monkeypatch.setattr(
        "backend.app.main.get_mongo_client",
        lambda: calls.append(True),
    )
    with TestClient(app) as api:
        analyze = api.post("/masterlist/batches/batch-1/analyze")
        proposals = api.get("/masterlist/batches/batch-1/proposals")

    assert analyze.status_code == 503
    assert proposals.status_code == 503
    assert calls == []
