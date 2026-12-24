from __future__ import annotations

import pytest

from backend.app.config import Settings
from backend.app.masterlist_upload_store import UPLOAD_BATCH_COLLECTION
from backend.app.source_registry import (
    ADDED_FROM_UPLOADED_REFERENCE_LIST,
    KIND_ANNOUNCEMENT,
    KIND_CATALOG,
    KIND_PRODUCT,
    SOURCE_KINDS,
    SOURCE_REGISTRY_COLLECTION,
    STATUS_ACTIVE,
    STATUS_BLOCKED,
    build_source_document,
    classify_source_kind,
    ensure_source_registry_indexes,
    register_source,
    registry_id_for,
    seed_source_registry,
    summarize_source_registry,
)
from tests.review_fakes import (
    ALLOWED,
    FULL_ENTRY_FIELDS,
    MemoryDatabase,
    seed_entry,
)


AMD_9554_URL = (
    "https://www.amd.com/en/products/processors/server/epyc/"
    "4th-generation-9004-and-8004-series/amd-epyc-9554.html"
)
AMD_9005_CATALOG_URL = (
    "https://www.amd.com/en/products/processors/server/epyc/9005-series.html"
)
AMD_NEWSROOM_URL = (
    "https://www.amd.com/en/newsroom/press-releases/"
    "2024-10-10-amd-launches-epyc.html"
)
TECH_POWER_UP_URL = "https://www.techpowerup.com/cpu-specs/epyc-9554.c3077"


def _settings() -> Settings:
    return Settings(
        mongodb_uri="mongodb://127.0.0.1:27017",
        official_source_domains=ALLOWED,
    )


def _seed_uploaded_reference_list(database: MemoryDatabase) -> None:
    database[UPLOAD_BATCH_COLLECTION].insert_one(
        {
            "batch_id": "batch-cpu",
            "filename": "MasterList_v3_CPUModel.xlsx",
            "processing_status": "completed",
        }
    )
    seed_entry(
        database,
        "batch-cpu",
        1,
        source_url=AMD_9554_URL,
        fields={**FULL_ENTRY_FIELDS, "CPUModel": "AMD EPYC 9554"},
    )
    seed_entry(
        database,
        "batch-cpu",
        2,
        source_url=AMD_9005_CATALOG_URL,
        fields={**FULL_ENTRY_FIELDS, "CPUModel": "AMD EPYC 9005"},
    )
    seed_entry(
        database,
        "batch-cpu",
        3,
        source_url=AMD_NEWSROOM_URL,
        fields={**FULL_ENTRY_FIELDS, "CPUModel": "AMD EPYC 9965"},
    )
    seed_entry(
        database,
        "batch-cpu",
        4,
        source_url=TECH_POWER_UP_URL,
        fields={**FULL_ENTRY_FIELDS, "CPUModel": "AMD EPYC 9754"},
    )
    seed_entry(
        database,
        "batch-cpu",
        5,
        source_url="https://www.amd.com/",
        fields={**FULL_ENTRY_FIELDS, "CPUModel": "AMD EPYC 9654"},
    )
    seed_entry(
        database,
        "batch-cpu",
        6,
        source_url="not a url",
        fields={**FULL_ENTRY_FIELDS, "CPUModel": "AMD EPYC 9554P"},
    )
    seed_entry(
        database,
        "batch-cpu",
        7,
        source_url=None,
        fields={**FULL_ENTRY_FIELDS, "CPUModel": "AMD EPYC 9124"},
    )


def _documents_by_url(database: MemoryDatabase) -> dict[str, dict]:
    return {
        document["url"]: document
        for document in database[SOURCE_REGISTRY_COLLECTION].documents
    }


def test_seed_source_registry_classifies_allowlists_and_blocks_third_party() -> None:
    database = MemoryDatabase()
    _seed_uploaded_reference_list(database)

    summary = seed_source_registry(database, _settings())

    assert summary["total"] == 6
    assert summary["allowlisted"] == 4
    assert summary["blocked"] == 3
    assert summary["by_kind"] == {
        KIND_ANNOUNCEMENT: 1,
        KIND_CATALOG: 2,
        KIND_PRODUCT: 3,
    }
    documents = _documents_by_url(database)
    for document in documents.values():
        assert set(
            {
                "url",
                "domain",
                "kind",
                "list_type",
                "allowlisted",
                "extractor",
                "added_from",
                "status",
            }
        ).issubset(document)
        assert document["kind"] in SOURCE_KINDS
        assert isinstance(document["allowlisted"], bool)

    product = documents[AMD_9554_URL]
    assert product["kind"] == KIND_PRODUCT
    assert product["domain"] == "amd.com"
    assert product["list_type"] == "CPU"
    assert product["allowlisted"] is True
    assert product["status"] == STATUS_ACTIVE
    assert product["extractor"] == "amd_cpu"
    assert product["added_from"] == (
        f"{ADDED_FROM_UPLOADED_REFERENCE_LIST}:MasterList_v3_CPUModel.xlsx"
    )

    catalog = documents[AMD_9005_CATALOG_URL]
    assert catalog["kind"] == KIND_CATALOG
    assert catalog["allowlisted"] is True
    assert catalog["status"] == STATUS_ACTIVE
    assert catalog["extractor"] is None

    announcement = documents[AMD_NEWSROOM_URL]
    assert announcement["kind"] == KIND_ANNOUNCEMENT
    assert announcement["allowlisted"] is True
    assert announcement["status"] == STATUS_ACTIVE
    assert announcement["extractor"] is None

    third_party = documents[TECH_POWER_UP_URL]
    assert third_party["domain"] == "www.techpowerup.com"
    assert third_party["allowlisted"] is False
    assert third_party["status"] == STATUS_BLOCKED
    assert third_party["block_reason"] == "domain_not_allowed"
    assert third_party["extractor"] is None

    homepage = documents["https://www.amd.com/"]
    assert homepage["allowlisted"] is True
    assert homepage["status"] == STATUS_BLOCKED
    assert homepage["block_reason"] == "homepage_not_allowed"
    assert homepage["extractor"] is None

    invalid = documents["not a url"]
    assert invalid["allowlisted"] is False
    assert invalid["status"] == STATUS_BLOCKED
    assert invalid["block_reason"] == "invalid_url"
    assert invalid["extractor"] is None


def test_seed_source_registry_is_idempotent() -> None:
    database = MemoryDatabase()
    _seed_uploaded_reference_list(database)
    settings = _settings()

    first = seed_source_registry(database, settings)
    second = seed_source_registry(database, settings)

    assert first == second
    assert len(database[SOURCE_REGISTRY_COLLECTION].documents) == 6
    assert summarize_source_registry(database) == first


@pytest.mark.parametrize(
    ("url", "expected_kind"),
    [
        (AMD_9554_URL, KIND_PRODUCT),
        (AMD_9005_CATALOG_URL, KIND_CATALOG),
        (AMD_NEWSROOM_URL, KIND_ANNOUNCEMENT),
        (
            "https://www.amd.com/en/products/processors/server/epyc/",
            KIND_CATALOG,
        ),
        (
            "https://aws.amazon.com/ec2/instance-types/",
            KIND_CATALOG,
        ),
        (
            "https://www.amd.com/en/blogs/2024/epyc-9005-preview.html",
            KIND_ANNOUNCEMENT,
        ),
        (
            "https://www.amd.com/en/products/processors/server/epyc/"
            "9005-series/amd-epyc-9965.html",
            KIND_PRODUCT,
        ),
    ],
)
def test_classify_source_kind(url: str, expected_kind: str) -> None:
    assert classify_source_kind(url) == expected_kind


def test_registry_id_is_deterministic_and_list_type_scoped() -> None:
    assert registry_id_for(AMD_9554_URL, "CPU") == registry_id_for(
        AMD_9554_URL,
        "CPU",
    )
    assert registry_id_for(AMD_9554_URL, "CPU") != registry_id_for(
        AMD_9554_URL,
        "GPU",
    )
    assert len(registry_id_for(AMD_9554_URL, "CPU")) == 24


def test_ensure_indexes_and_blocked_registration() -> None:
    database = MemoryDatabase()
    ensure_source_registry_indexes(database)
    registry = database[SOURCE_REGISTRY_COLLECTION]
    assert registry.indexes[0] == ("registry_id", True)

    document = register_source(
        database,
        TECH_POWER_UP_URL,
        list_type="CPU",
        added_from="manual_test",
        configured_domains=ALLOWED,
    )
    assert document["allowlisted"] is False
    assert document["status"] == STATUS_BLOCKED
    assert document["extractor"] is None

    forced = build_source_document(
        AMD_9554_URL,
        "CPU",
        added_from="manual_test",
        configured_domains=ALLOWED,
        force_block_reason="catalog_domain_not_supported",
    )
    assert forced["allowlisted"] is True
    assert forced["status"] == STATUS_BLOCKED
    assert forced["block_reason"] == "catalog_domain_not_supported"
    assert forced["extractor"] is None
