from __future__ import annotations

from datetime import datetime
from typing import Any

from pymongo import ASCENDING
from pymongo.database import Database

from .masterlist_uploads import (
    UPLOAD_BATCH_COLLECTION,
    product_key_for_row,
    source_url_for_row,
)


UPLOAD_ENTRIES_COLLECTION = "uploaded_entries"


def ensure_upload_indexes(database: Database) -> None:
    batches = database[UPLOAD_BATCH_COLLECTION]
    entries = database[UPLOAD_ENTRIES_COLLECTION]
    batches.create_index("batch_id", unique=True)
    batches.create_index("idempotency_key_hash", unique=True, sparse=True)
    entries.create_index("batch_id")
    entries.create_index("product_key")
    entries.create_index(
        [("batch_id", ASCENDING), ("row_number", ASCENDING)],
        unique=True,
    )


def persist_uploaded_rows(
    database: Database,
    batch_id: str,
    list_type: str,
    rows: list[dict[str, Any]],
    uploaded_at: datetime,
) -> int:
    entries = database[UPLOAD_ENTRIES_COLLECTION]
    for row_number, row in enumerate(rows, start=1):
        entry = {
            "batch_id": batch_id,
            "list_type": list_type,
            "row_number": row_number,
            "product_key": product_key_for_row(list_type, row),
            "original_fields": dict(row),
            "source_url": source_url_for_row(row),
            "verification_status": "pending",
            "uploaded_at": uploaded_at,
        }
        entries.replace_one(
            {"batch_id": batch_id, "row_number": row_number},
            entry,
            upsert=True,
        )

    total = entries.count_documents({"batch_id": batch_id})
    if total != len(rows):
        raise RuntimeError("persisted_entry_count_mismatch")
    return total


__all__ = [
    "UPLOAD_BATCH_COLLECTION",
    "UPLOAD_ENTRIES_COLLECTION",
    "ensure_upload_indexes",
    "persist_uploaded_rows",
]
