from __future__ import annotations

import threading
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from pymongo.errors import PyMongoError

from backend.app.config import Settings


ALLOWED = (
    "amd.com,intel.com,dell.com,aws.amazon.com,"
    "learn.microsoft.com,cloud.google.com"
)
SOURCE_URL = (
    "https://www.amd.com/en/products/processors/server/epyc/9004/"
    "amd-epyc-9654"
)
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
PROPOSED_CHANGE_FIELDS = {
    **FULL_ENTRY_FIELDS,
    "No.ofCores": "64",
    "Default TDP": "280W",
}


def matched(document: dict[str, Any], query: dict[str, Any]) -> bool:
    for key, value in query.items():
        if isinstance(value, dict) and "$gte" in value:
            if document.get(key) is None or document.get(key) < value["$gte"]:
                return False
        elif document.get(key) != value:
            return False
    return True


class MemoryCursor:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    @staticmethod
    def _sort_key(value: Any) -> tuple[int, Any]:
        if value is None:
            return (0, "")
        return (1, value)

    def sort(self, key_or_keys: Any, direction: int = 1):
        if isinstance(key_or_keys, str):
            keys = [(key_or_keys, direction)]
        else:
            keys = []
            for item in key_or_keys:
                if isinstance(item, tuple):
                    keys.append(item)
                else:
                    keys.append((item, 1))
        for key, sort_direction in reversed(keys):
            self.rows.sort(
                key=lambda row: self._sort_key(row.get(key)),
                reverse=sort_direction < 0,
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
        self.documents: list[dict[str, Any]] = []
        self.indexes: list[tuple[object, bool]] = []
        self.fail_inserts = False
        self.update_fail_when = None
        self.find_one_barrier: threading.Barrier | None = None
        self._lock = threading.RLock()

    def create_index(self, keys: Any, unique: bool = False, **_kwargs) -> None:
        self.indexes.append((keys, unique))

    def insert_one(self, document: dict[str, Any], session: Any = None) -> None:
        if self.fail_inserts:
            raise PyMongoError("simulated database failure")
        with self._lock:
            stored = dict(document)
            stored.setdefault(
                "_id",
                f"doc-{len(self.documents) + 1}",
            )
            self.documents.append(stored)

    def replace_one(
        self,
        query: dict[str, Any],
        replacement: dict[str, Any],
        upsert: bool = False,
        session: Any = None,
    ) -> None:
        with self._lock:
            for index, document in enumerate(self.documents):
                if matched(document, query):
                    self.documents[index] = {
                        **replacement,
                        "_id": document.get("_id"),
                    }
                    return
            if upsert:
                stored = dict(replacement)
                stored.setdefault(
                    "_id",
                    f"doc-{len(self.documents) + 1}",
                )
                self.documents.append(stored)

    def update_one(
        self,
        query: dict[str, Any],
        update: dict[str, Any],
        upsert: bool = False,
        session: Any = None,
    ) -> SimpleNamespace:
        fail_when = self.update_fail_when
        if fail_when is not None and fail_when(query, update):
            raise PyMongoError("simulated database failure")
        with self._lock:
            for document in self.documents:
                if not matched(document, query):
                    continue
                before = dict(document)
                for key, value in (update.get("$set") or {}).items():
                    document[key] = value
                for key in (update.get("$unset") or {}):
                    document.pop(key, None)
                modified = 1 if document != before else 0
                return SimpleNamespace(matched_count=1, modified_count=modified)
            if upsert:
                stored = dict(update.get("$set") or {})
                stored.update(query)
                stored.setdefault(
                    "_id",
                    f"doc-{len(self.documents) + 1}",
                )
                self.documents.append(stored)
                return SimpleNamespace(matched_count=1, modified_count=1)
        return SimpleNamespace(matched_count=0, modified_count=0)

    def find_one(
        self,
        query: dict[str, Any],
        projection: dict[str, Any] | None = None,
        session: Any = None,
    ) -> dict[str, Any] | None:
        result = None
        for document in self.documents:
            if matched(document, query):
                result = self._project(document, projection)
                break
        if result is None:
            return None
        barrier = self.find_one_barrier
        if (
            barrier is not None
            and "proposal_id" in query
            and result.get("review_status", "pending") == "pending"
        ):
            try:
                barrier.wait(timeout=5)
            except threading.BrokenBarrierError:
                pass
        return result

    @staticmethod
    def _project(
        document: dict[str, Any],
        projection: dict[str, Any] | None,
    ) -> dict[str, Any]:
        if not projection:
            return dict(document)
        included = {key for key, enabled in projection.items() if enabled}
        if included:
            result = {
                key: document[key] for key in included if key in document
            }
            if projection.get("_id", 1) and "_id" in document:
                result["_id"] = document["_id"]
            return result
        return {
            key: value
            for key, value in document.items()
            if projection.get(key) != 0
        }

    def find(
        self,
        query: dict[str, Any],
        projection: dict[str, Any] | None = None,
        session: Any = None,
    ) -> MemoryCursor:
        with self._lock:
            rows = [
                self._project(document, projection)
                for document in self.documents
                if matched(document, query)
            ]
        return MemoryCursor(rows)

    def count_documents(self, query: dict[str, Any]) -> int:
        return len(list(self.find(query)))

    def delete_one(self, query: dict[str, Any]) -> SimpleNamespace:
        with self._lock:
            for index, document in enumerate(self.documents):
                if matched(document, query):
                    del self.documents[index]
                    return SimpleNamespace(deleted_count=1)
        return SimpleNamespace(deleted_count=0)

    def delete_many(self, query: dict[str, Any]) -> SimpleNamespace:
        with self._lock:
            retained = [
                document
                for document in self.documents
                if not matched(document, query)
            ]
            deleted = len(self.documents) - len(retained)
            self.documents = retained
        return SimpleNamespace(deleted_count=deleted)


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
def memory_client(monkeypatch, tmp_path) -> MemoryMongoClient:
    from backend.app.main import app  # noqa: F401

    client = MemoryMongoClient()
    monkeypatch.setattr(
        "backend.app.main.get_mongo_client",
        lambda: client,
    )
    monkeypatch.setattr(
        "backend.app.main.get_settings",
        lambda: Settings(
            mongodb_uri="mongodb://127.0.0.1:27017",
            official_source_domains=ALLOWED,
            export_directory=str(tmp_path / "exports"),
        ),
    )
    return client


def seed_batch(
    database: Any,
    batch_id: str = "batch-1",
    *,
    status: str = "completed",
) -> None:
    from backend.app.masterlist_upload_store import UPLOAD_BATCH_COLLECTION

    database[UPLOAD_BATCH_COLLECTION].insert_one(
        {
            "_id": batch_id,
            "batch_id": batch_id,
            "processing_status": status,
        }
    )


def seed_entry(
    database: Any,
    batch_id: str = "batch-1",
    row_number: int = 1,
    *,
    fields: dict[str, Any] | None = None,
    source_url: str | None = SOURCE_URL,
    entry_id: str | None = None,
    list_type: str = "CPU",
) -> str:
    from backend.app.masterlist_upload_store import UPLOAD_ENTRIES_COLLECTION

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


def seed_snapshot(
    database: Any,
    snapshot_id: str = "snapshot-1",
    *,
    canonical_url: str = SOURCE_URL,
    text: str = AMD_9654_PAGE,
    fetched_at: datetime | None = None,
) -> dict[str, Any]:
    from backend.app.source_fetch_service import SNAPSHOT_COLLECTION

    snapshot = {
        "snapshot_id": snapshot_id,
        "source_id": f"source-{snapshot_id}",
        "canonical_url": canonical_url,
        "final_url": canonical_url,
        "fetched_at": fetched_at
        or datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc),
        "http_status": 200,
        "content_hash": f"hash-{snapshot_id}",
        "cleaned_page_text": text,
        "fetch_status": "success",
        "error_category": None,
        "parser_version": "html-text-v1",
        "cached": False,
    }
    database[SNAPSHOT_COLLECTION].insert_one(snapshot)
    return snapshot


def seed_full_dataset(
    database: Any,
    *,
    batch_id: str = "batch-1",
    fields: dict[str, Any] | None = None,
    snapshot_text: str = AMD_9654_PAGE,
    row_number: int = 1,
    entry_id: str | None = None,
    source_url: str = SOURCE_URL,
    snapshot_id: str = "snapshot-1",
) -> dict[str, Any]:
    seed_batch(database, batch_id)
    seed_entry(
        database,
        batch_id,
        row_number,
        fields=fields,
        entry_id=entry_id,
        source_url=source_url,
    )
    return seed_snapshot(
        database,
        snapshot_id,
        canonical_url=source_url,
        text=snapshot_text,
    )


def analyze_via_api(batch_id: str = "batch-1") -> Any:
    from fastapi.testclient import TestClient

    from backend.app.main import app

    with TestClient(app) as api:
        return api.post(f"/masterlist/batches/{batch_id}/analyze")


def proposals_by_field(database: Any, batch_id: str = "batch-1") -> dict[str, dict[str, Any]]:
    from backend.app.proposal_service import PROPOSAL_COLLECTION

    return {
        document["field_path"]: document
        for document in database[PROPOSAL_COLLECTION].documents
        if document.get("batch_id") == batch_id
    }


def proposal_for_entry_field(
    database: Any,
    entry_id: str,
    field_path: str,
) -> dict[str, Any]:
    from backend.app.proposal_service import PROPOSAL_COLLECTION

    for document in database[PROPOSAL_COLLECTION].documents:
        if (
            document.get("uploaded_entry_id") == entry_id
            and document.get("field_path") == field_path
        ):
            return document
    raise AssertionError(f"proposal not found for {entry_id}/{field_path}")
