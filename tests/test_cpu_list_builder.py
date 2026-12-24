"""Unit tests for Task 9D CPU list builder, evaluator, and CLI."""

from __future__ import annotations

import xml.etree.ElementTree as _stdlib_etree
from copy import deepcopy
from datetime import datetime, timezone
from io import BytesIO
from typing import Any

import pytest

from backend.app.catalog_discovery import CatalogProduct
from backend.app.cpu_list_builder import (
    FIELD_STATUS_BUILT,
    FIELD_STATUS_MISSING_ON_PAGE,
    FIELD_STATUS_NOT_EXTRACTABLE,
    build_and_evaluate_cpu_list,
    build_cpu_row_from_snapshot,
    render_cpu_list_evaluation_xlsx,
)
from backend.app.masterlist_upload_store import UPLOAD_ENTRIES_COLLECTION
from backend.app.source_fetch_service import SNAPSHOT_COLLECTION
from backend.build_masterlist import main as build_masterlist_main


class _FakeCursor:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = list(rows)

    def sort(self, keys: list[tuple[str, int]]) -> "_FakeCursor":
        return self

    def limit(self, count: int) -> "_FakeCursor":
        self._rows = self._rows[:count]
        return self

    def __iter__(self):
        return iter(deepcopy(self._rows))


def _matches(doc: dict[str, Any], query: dict[str, Any]) -> bool:
    for key, expected in query.items():
        if isinstance(expected, dict) and "$exists" in expected:
            if (key in doc) != bool(expected["$exists"]):
                return False
        elif isinstance(expected, dict) and "$in" in expected:
            if doc.get(key) not in expected["$in"]:
                return False
        elif doc.get(key) != expected:
            return False
    return True


class _FakeCollection:
    def __init__(self) -> None:
        self.docs: list[dict[str, Any]] = []

    def insert_one(self, doc: dict[str, Any]) -> None:
        self.docs.append(deepcopy(doc))

    def find(self, query: dict[str, Any] | None = None) -> _FakeCursor:
        return _FakeCursor([d for d in self.docs if _matches(d, query or {})])


class _FakeDatabase:
    def __init__(self) -> None:
        self._cols: dict[str, _FakeCollection] = {}

    def __getitem__(self, name: str) -> _FakeCollection:
        return self._cols.setdefault(name, _FakeCollection())


_SAMPLE_PAGE = """General Specifications
Name
AMD EPYC™ 7642
# of CPU Cores
48
# of Threads
96
Max. Boost Clock
Up to 3.3 GHz
Base Clock
2.3 GHz
L3 Cache
256 MB
Platform
SP3
System Memory Type
DDR4
Memory Channels
8
System Memory Specification
Up to 3200 MT/s
"""


def test_build_cpu_row_field_statuses_and_provenance() -> None:
    product = CatalogProduct(
        url="https://www.amd.com/en/products/processors/server/epyc/7002-series/amd-epyc-7642.html",
        model="AMD EPYC 7642",
        model_key="7642",
    )
    snap = {
        "canonical_url": product.url,
        "content_hash": "abc123",
        "fetched_at": datetime(2026, 12, 23, 10, 0, tzinfo=timezone.utc),
        "cleaned_page_text": _SAMPLE_PAGE,
    }
    row, evidence, error = build_cpu_row_from_snapshot(product, snap)
    assert error is None
    assert row is not None
    assert row["CPUModel"] == "7642"
    assert row["Model"] == "AMD EPYC 7642"
    assert row["CPUManufacturer"] == "AMD"
    assert row["SMTSupport"] == "Yes"
    assert row["No.ofCores"] == "48"
    assert row["CPUMaxMHz"] == "3300"
    assert row["L3Cache"] == "256 MB"
    assert row["CPUSocket"] == "SP3"
    assert row["MemoryChannels"] == "8"
    assert row["SystemMemoryType"] == "DDR4-3200"
    assert row["LaunchDate"] == ""
    assert row["Family"] == ""

    meta = evidence["_meta"]
    assert meta["source_url"] == product.url
    assert meta["retrieval_date"] == "2026-12-23T10:00:00Z"
    assert meta["snapshot_hash"] == "abc123"
    assert meta["field_status"]["CPUModel"] == FIELD_STATUS_BUILT
    assert meta["field_status"]["LaunchDate"] == FIELD_STATUS_MISSING_ON_PAGE
    assert meta["field_status"]["Family"] == FIELD_STATUS_NOT_EXTRACTABLE
    assert meta["field_status"]["L1dCache"] == FIELD_STATUS_NOT_EXTRACTABLE
    assert evidence["L3Cache"]["snapshot_hash"] == "abc123"
    assert "256 MB" in evidence["L3Cache"]["supporting_text"]


def test_exact_sku_identity_build_info_and_deterministic_xlsx() -> None:
    db = _FakeDatabase()
    url_9754 = "https://www.amd.com/en/products/processors/server/epyc/9004-series/amd-epyc-9754.html"
    url_extra = "https://www.amd.com/en/products/processors/server/epyc/4005-series/amd-epyc-4465p.html"
    db[SNAPSHOT_COLLECTION].insert_one(
        {
            "snapshot_id": "cat-1",
            "canonical_url": "https://www.amd.com/en/products/processors/server/epyc/9004-series.html",
            "fetch_status": "success",
            "fetched_at": 1,
            "discovered_products": [
                {"url": url_9754, "model": "AMD EPYC 9754", "model_key": "9754"},
                {"url": url_extra, "model": "AMD EPYC 4465P", "model_key": "4465p"},
            ],
        }
    )
    db[SNAPSHOT_COLLECTION].insert_one(
        {
            "snapshot_id": "p-1",
            "canonical_url": url_9754,
            "fetch_status": "success",
            "fetched_at": datetime(2026, 12, 23, 11, 0, tzinfo=timezone.utc),
            "content_hash": "h-9754",
            "cleaned_page_text": "Name\nAMD EPYC™ 9754\n# of CPU Cores\n128\nL3 Cache\n256 MB\n",
        }
    )
    db[SNAPSHOT_COLLECTION].insert_one(
        {
            "snapshot_id": "p-2",
            "canonical_url": url_extra,
            "fetch_status": "success",
            "fetched_at": datetime(2026, 12, 23, 11, 0, tzinfo=timezone.utc),
            "content_hash": "h-4465p",
            "cleaned_page_text": "Name\nAMD EPYC™ 4465P\n# of CPU Cores\n12\nL3 Cache\n64 MB\n",
        }
    )
    db[UPLOAD_ENTRIES_COLLECTION].insert_one(
        {
            "batch_id": "b-1",
            "list_type": "CPU",
            "row_number": 1,
            "product_key": "9754",
            "source_url": url_9754,
            "original_fields": {
                "CPUModel": "9754",
                "Model": "AMD EPYC 9754",
                "CPUManufacturer": "AMD",
                "No.ofCores": "128",
                "L3Cache": "192 MB",
            },
        }
    )
    db[UPLOAD_ENTRIES_COLLECTION].insert_one(
        {
            "batch_id": "b-1",
            "list_type": "CPU",
            "row_number": 2,
            "product_key": "9754S",
            "source_url": "https://www.amd.com/en/products/processors/server/epyc/9004-series/amd-epyc-9754s.html",
            "original_fields": {
                "CPUModel": "9754S",
                "Model": "AMD EPYC 9754S",
                "CPUManufacturer": "AMD",
            },
        }
    )
    evaluation = build_and_evaluate_cpu_list(db)
    assert evaluation["rows_built"] == 2
    assert evaluation["reference_rows"] == 2
    assert evaluation["matched"] == 1
    assert evaluation["missing_total"] == 1
    assert evaluation["extra_total"] == 1
    assert evaluation["missing"][0]["CPUModel"] == "9754S"
    assert evaluation["extra"][0]["CPUModel"] == "4465P"
    assert evaluation["disagreements"][0]["column"] == "L3Cache"
    assert evaluation["disagreements"][0]["retrieval_date"] == "2026-12-23T11:00:00Z"

    first_xlsx = render_cpu_list_evaluation_xlsx(evaluation)
    second_xlsx = render_cpu_list_evaluation_xlsx(evaluation)
    assert first_xlsx == second_xlsx
    namespace_map = dict(getattr(_stdlib_etree, "_namespace_map", {}))
    try:
        from openpyxl import load_workbook
    finally:
        if hasattr(_stdlib_etree, "_namespace_map"):
            _stdlib_etree._namespace_map.clear()
            _stdlib_etree._namespace_map.update(namespace_map)
    wb = load_workbook(BytesIO(first_xlsx))
    assert wb.sheetnames == [
        "Build Info",
        "Field Status",
        "Built CPU List",
        "Column Agreement",
        "Disagreements",
        "Missing",
        "Extra",
    ]


def test_build_masterlist_cli_rejects_unsupported_vendor() -> None:
    with pytest.raises(SystemExit):
        build_masterlist_main(["--list", "CPU", "--vendor", "INTEL"])
