from __future__ import annotations

import json
import zipfile
from datetime import datetime
from io import BytesIO
from xml.etree import ElementTree as ET

import pytest
from fastapi.testclient import TestClient
from pymongo.errors import PyMongoError

from backend.app.config import Settings
from backend.app.main import app
from backend.app.masterlist_uploads import UPLOAD_BATCH_DATABASE
from backend.app.masterlist_upload_store import (
    UPLOAD_BATCH_COLLECTION,
    UPLOAD_ENTRIES_COLLECTION,
)


MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def _column_name(index: int) -> str:
    result = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _xlsx_bytes(sheet_name: str, rows: list[list[str]]) -> bytes:
    workbook = ET.Element("workbook", {"xmlns": MAIN_NS, "xmlns:r": REL_NS})
    sheets = ET.SubElement(workbook, f"{{{MAIN_NS}}}sheets")
    ET.SubElement(
        sheets,
        f"{{{MAIN_NS}}}sheet",
        {"name": sheet_name, "sheetId": "1", f"{{{REL_NS}}}id": "rId1"},
    )
    relationships = ET.Element(
        f"{{{PACKAGE_NS}}}Relationships",
    )
    ET.SubElement(
        relationships,
        f"{{{PACKAGE_NS}}}Relationship",
        {
            "Id": "rId1",
            "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet",
            "Target": "worksheets/sheet1.xml",
        },
    )
    worksheet = ET.Element(f"{{{MAIN_NS}}}worksheet")
    sheet_data = ET.SubElement(worksheet, f"{{{MAIN_NS}}}sheetData")
    for row_index, values in enumerate(rows, start=1):
        row = ET.SubElement(
            sheet_data,
            f"{{{MAIN_NS}}}row",
            {"r": str(row_index)},
        )
        for column_index, value in enumerate(values, start=1):
            cell = ET.SubElement(
                row,
                f"{{{MAIN_NS}}}c",
                {"r": f"{_column_name(column_index)}{row_index}", "t": "inlineStr"},
            )
            inline = ET.SubElement(cell, f"{{{MAIN_NS}}}is")
            ET.SubElement(inline, f"{{{MAIN_NS}}}t").text = value

    archive = BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as output:
        output.writestr("xl/workbook.xml", ET.tostring(workbook))
        output.writestr("xl/_rels/workbook.xml.rels", ET.tostring(relationships))
        output.writestr("xl/worksheets/sheet1.xml", ET.tostring(worksheet))
    return archive.getvalue()


class FakeCollection:
    def __init__(self) -> None:
        self.inserted: list[dict] = []
        self.indexes: list[tuple[object, bool, bool]] = []
        self.replace_calls = 0
        self.fail_on_replace_call: int | None = None

    def create_index(
        self,
        keys: object,
        unique: bool = False,
        sparse: bool = False,
    ) -> None:
        self.indexes.append((keys, unique, sparse))

    def insert_one(self, document: dict) -> None:
        self.inserted.append(dict(document))

    def _matches(self, document: dict, query: dict) -> bool:
        return all(document.get(key) == value for key, value in query.items())

    def find_one(self, query: dict) -> dict | None:
        for document in self.inserted:
            if self._matches(document, query):
                return document
        return None

    def update_one(self, query: dict, update: dict) -> None:
        document = self.find_one(query)
        if document is None:
            return
        document.update(update.get("$set", {}))
        for key in update.get("$unset", {}):
            document.pop(key, None)

    def replace_one(self, query: dict, replacement: dict, upsert: bool = False) -> None:
        self.replace_calls += 1
        if self.replace_calls == self.fail_on_replace_call:
            raise PyMongoError("simulated persistence error containing row data")
        existing = self.find_one(query)
        if existing is not None:
            replacement = dict(replacement)
            replacement["_id"] = existing.get("_id", "fake-object-id")
            self.inserted[self.inserted.index(existing)] = replacement
        elif upsert:
            self.inserted.append({**replacement, "_id": "fake-object-id"})

    def count_documents(self, query: dict) -> int:
        return sum(self._matches(document, query) for document in self.inserted)

    def find(self, query: dict, projection: dict | None = None):
        matching = [
            document
            for document in self.inserted
            if self._matches(document, query)
        ]
        return FakeCursor(matching, projection)


class FakeCursor:
    def __init__(self, documents: list[dict], projection: dict | None = None) -> None:
        self.documents = [self._project(document, projection) for document in documents]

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
        return {key: value for key, value in document.items() if not projection.get(key) == 0}

    def sort(self, key: str, direction: int):
        self.documents.sort(
            key=lambda document: document.get(key),
            reverse=direction < 0,
        )
        return self

    def skip(self, offset: int):
        self.documents = self.documents[offset:]
        return self

    def limit(self, limit: int):
        self.documents = self.documents[:limit]
        return self

    def __iter__(self):
        return iter(self.documents)


class FakeDatabase:
    def __init__(self) -> None:
        self.collections: dict[str, FakeCollection] = {}
        self.collection_names: list[str] = []

    def __getitem__(self, name: str) -> FakeCollection:
        self.collection_names.append(name)
        if name not in self.collections:
            self.collections[name] = FakeCollection()
        return self.collections[name]

    @property
    def collection(self) -> FakeCollection:
        return self.collections.setdefault(UPLOAD_BATCH_COLLECTION, FakeCollection())


class FakeMongoClient:
    def __init__(self) -> None:
        self.database = FakeDatabase()
        self.database_names: list[str] = []

    def __getitem__(self, name: str) -> FakeDatabase:
        self.database_names.append(name)
        return self.database


@pytest.fixture
def mongo_client(monkeypatch) -> FakeMongoClient:
    client = FakeMongoClient()
    monkeypatch.setattr(
        "backend.app.main.get_mongo_client",
        lambda: client,
    )
    monkeypatch.setattr(
        "backend.app.main.get_settings",
        lambda: Settings(mongodb_uri="mongodb://127.0.0.1:27017"),
    )
    return client


def _json_file(list_type: str, row: dict) -> bytes:
    return json.dumps({"list_type": list_type, "rows": [row]}).encode()


@pytest.mark.parametrize(
    ("list_type", "row", "expected_identifier"),
    [
        (
            "CPU",
            {
                "CPUModel": "AMD EPYC 9654",
                "Family": "Genoa",
                "Model": "EPYC 9004",
                "CPUManufacturer": "AMD",
            },
            "AMD EPYC 9654",
        ),
        (
            "Cloud instance",
            {
                "instanceType": "m6i.4xlarge",
                "CPUModel": "Xeon",
                "CloudProvider": "AWS",
                "Family": "m6i",
            },
            "m6i.4xlarge",
        ),
        (
            "OEM server",
            {"Manufacturer": "Dell", "Model": "PowerEdge R760"},
            "PowerEdge R760",
        ),
        (
            "GPU",
            {"GPUModel": "MI300X", "Manufacturer": "AMD"},
            "MI300X",
        ),
        (
            "OS",
            {"Canonical Value (Enum)": "RHEL 9.4"},
            "RHEL 9.4",
        ),
    ],
)
def test_json_upload_supports_each_masterlist_type(
    mongo_client: FakeMongoClient,
    list_type: str,
    row: dict,
    expected_identifier: str,
) -> None:
    with TestClient(app) as client:
        response = client.post(
            "/masterlist/upload",
            files={"file": ("masterlist.json", _json_file(list_type, row), "application/json")},
        )

    assert response.status_code == 201
    body = response.json()
    assert body["list_type"] == list_type
    assert body["row_count"] == 1
    assert body["product_identifiers"] == [expected_identifier]
    assert body["processing_status"] == "completed"
    assert body["validation_errors"] == []
    assert mongo_client.database_names == [UPLOAD_BATCH_DATABASE]
    assert set(mongo_client.database.collection_names) == {
        UPLOAD_BATCH_COLLECTION,
        UPLOAD_ENTRIES_COLLECTION,
    }
    assert len(mongo_client.database.collection.inserted) == 1
    stored = mongo_client.database.collection.inserted[0]
    assert isinstance(stored["upload_timestamp"], datetime)
    assert "file_contents" not in stored
    assert "rows" not in stored
    entries = mongo_client.database[UPLOAD_ENTRIES_COLLECTION].inserted
    assert len(entries) == 1
    assert entries[0]["batch_id"] == body["batch_id"]
    assert entries[0]["list_type"] == list_type
    assert entries[0]["verification_status"] == "pending"
    entry_indexes = mongo_client.database[UPLOAD_ENTRIES_COLLECTION].indexes
    assert any(index[0] == "batch_id" for index in entry_indexes)
    assert any(index[0] == "product_key" for index in entry_indexes)
    assert any(
        index[2] is False
        and index[1] is True
        and index[0] == [("batch_id", 1), ("row_number", 1)]
        for index in entry_indexes
    )


def test_valid_xlsx_is_parsed_in_memory_and_source_urls_are_sanitized(
    mongo_client: FakeMongoClient,
) -> None:
    content = _xlsx_bytes(
        "CPUModel",
        [
            ["CPUModel", "Family", "Model", "CPUManufacturer", "Source URL"],
            [" AMD EPYC 9654 ", "Genoa", "EPYC 9004", "AMD", "https://vendor.example/cpu?token=private"],
        ],
    )

    with TestClient(app) as client:
        response = client.post(
            "/masterlist/upload",
            files={"file": ("cpu.xlsx", content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )

    assert response.status_code == 201
    body = response.json()
    assert body["list_type"] == "CPU"
    assert body["column_names"] == [
        "CPUModel",
        "Family",
        "Model",
        "CPUManufacturer",
        "Source URL",
    ]
    assert body["product_identifiers"] == ["AMD EPYC 9654"]
    assert body["source_urls"] == ["https://vendor.example/cpu"]
    assert body["row_count"] == 1
    entry = mongo_client.database[UPLOAD_ENTRIES_COLLECTION].inserted[0]
    assert entry["original_fields"] == {
        "CPUModel": " AMD EPYC 9654 ",
        "Family": "Genoa",
        "Model": "EPYC 9004",
        "CPUManufacturer": "AMD",
        "Source URL": "https://vendor.example/cpu?token=private",
    }
    assert entry["source_url"] == "https://vendor.example/cpu?token=private"


def test_json_entry_preserves_original_nested_values_and_field_names(
    mongo_client: FakeMongoClient,
) -> None:
    original_fields = {
        " CPU Model ": " AMD EPYC 9654 ",
        "Family": "Genoa",
        "Model": "EPYC 9004",
        "CPUManufacturer": "AMD",
        "Vendor Metadata": {"release": [2024, None], "verified": False},
    }
    content = json.dumps(
        {"list_type": "CPU", "rows": [original_fields]}
    ).encode()
    with TestClient(app) as client:
        response = client.post(
            "/masterlist/upload",
            files={"file": ("cpu.json", content, "application/json")},
        )

    assert response.status_code == 201
    entry = mongo_client.database[UPLOAD_ENTRIES_COLLECTION].inserted[0]
    assert entry["original_fields"] == original_fields
    assert entry["product_key"] == " AMD EPYC 9654 "
    assert entry["row_number"] == 1
    assert entry["batch_id"] == response.json()["batch_id"]
    assert isinstance(entry["uploaded_at"], datetime)


def test_os_xlsx_is_auto_detected_and_accepted(
    mongo_client: FakeMongoClient,
) -> None:
    content = _xlsx_bytes(
        "Sheet1",
        [
            ["Canonical Value (Enum)"],
            ["RHEL 10.2"],
            ["RHEL 9.8"],
        ],
    )

    with TestClient(app) as client:
        response = client.post(
            "/masterlist/upload",
            files={"file": ("OS_data.xlsx", content)},
        )

    assert response.status_code == 201
    body = response.json()
    assert body["list_type"] == "OS"
    assert body["row_count"] == 2
    assert body["product_identifiers"] == ["RHEL 10.2", "RHEL 9.8"]
    assert body["validation_errors"] == []
    entries = mongo_client.database[UPLOAD_ENTRIES_COLLECTION].inserted
    assert [entry["product_key"] for entry in entries] == ["RHEL 10.2", "RHEL 9.8"]


def test_cpu_xlsx_with_os_column_is_still_auto_detected(
    mongo_client: FakeMongoClient,
) -> None:
    content = _xlsx_bytes(
        "Sheet1",
        [
            ["CPUModel", "Family", "Model", "CPUManufacturer", "OS"],
            ["AMD EPYC 9654", "Genoa", "EPYC 9004", "AMD", "RHEL 9.4"],
        ],
    )

    with TestClient(app) as client:
        response = client.post(
            "/masterlist/upload",
            files={"file": ("cpu.xlsx", content)},
        )

    assert response.status_code == 201
    assert response.json()["list_type"] == "CPU"


def test_xlsx_missing_required_headers_is_rejected(
    mongo_client: FakeMongoClient,
) -> None:
    content = _xlsx_bytes("CPUModel", [["CPUModel"], ["AMD EPYC 9654"]])
    with TestClient(app) as client:
        response = client.post(
            "/masterlist/upload",
            files={"file": ("cpu.xlsx", content)},
        )

    assert response.status_code == 422
    assert {
        "missing_required_column:Family",
        "missing_required_column:Model",
        "missing_required_column:CPUManufacturer",
    } <= set(response.json()["validation_errors"])


def test_malformed_xlsx_structure_is_rejected(
    mongo_client: FakeMongoClient,
) -> None:
    with TestClient(app) as client:
        response = client.post(
            "/masterlist/upload",
            files={"file": ("cpu.xlsx", b"not an xlsx archive")},
        )

    assert response.status_code == 422
    assert response.json()["validation_errors"] == ["invalid_xlsx_structure"]


def test_invalid_extension_is_rejected_and_validation_is_stored(
    mongo_client: FakeMongoClient,
) -> None:
    with TestClient(app) as client:
        response = client.post(
            "/masterlist/upload",
            files={"file": ("masterlist.csv", b"not a supported file", "text/csv")},
        )

    assert response.status_code == 422
    assert response.json()["validation_errors"] == ["unsupported_file_extension"]
    assert mongo_client.database.collection.inserted[0]["processing_status"] == "rejected"


def test_oversized_upload_is_rejected_without_parsing(
    mongo_client: FakeMongoClient,
    monkeypatch,
) -> None:
    monkeypatch.setattr("backend.app.main.MAX_UPLOAD_BYTES", 8)
    monkeypatch.setattr("backend.app.masterlist_uploads.MAX_UPLOAD_BYTES", 8)
    with TestClient(app) as client:
        response = client.post(
            "/masterlist/upload",
            files={"file": ("large.json", b'{"large":true}', "application/json")},
        )

    assert response.status_code == 422
    assert response.json()["validation_errors"] == ["file_too_large"]
    assert mongo_client.database.collection.inserted[0]["row_count"] == 0


def test_missing_required_fields_are_reported(
    mongo_client: FakeMongoClient,
) -> None:
    with TestClient(app) as client:
        response = client.post(
            "/masterlist/upload",
            files={
                "file": (
                    "cpu.json",
                    _json_file("CPU", {"CPUModel": "AMD EPYC 9654"}),
                    "application/json",
                )
            },
        )

    assert response.status_code == 422
    assert set(response.json()["validation_errors"]) >= {
        "missing_required_column:Family",
        "missing_required_column:Model",
        "missing_required_column:CPUManufacturer",
    }


def test_long_column_names_are_bounded_in_batch_metadata(
    mongo_client: FakeMongoClient,
) -> None:
    long_column = "x" * 3000
    row = {
        "CPUModel": "AMD EPYC 9654",
        "Family": "Genoa",
        "Model": "EPYC 9004",
        "CPUManufacturer": "AMD",
        long_column: "extra",
    }
    with TestClient(app) as client:
        response = client.post(
            "/masterlist/upload",
            files={"file": ("cpu.json", _json_file("CPU", row), "application/json")},
        )

    assert response.status_code == 422
    assert "column_name_too_long" in response.json()["validation_errors"]
    assert max(map(len, response.json()["column_names"])) == 2048
    assert len(mongo_client.database.collection.inserted[0]["column_names"][-1]) == 2048


def test_inconsistent_json_and_form_list_types_are_rejected(
    mongo_client: FakeMongoClient,
) -> None:
    with TestClient(app) as client:
        response = client.post(
            "/masterlist/upload",
            data={"list_type": "CPU"},
            files={
                "file": (
                    "gpu.json",
                    _json_file("GPU", {"GPUModel": "MI300X", "Manufacturer": "AMD"}),
                    "application/json",
                )
            },
        )

    assert response.status_code == 422
    assert response.json()["validation_errors"] == ["masterlist_type_mismatch"]


@pytest.mark.parametrize(
    ("filename", "content", "expected_error"),
    [
        ("empty.json", b"", "empty_file"),
        ("bad.json", b'{"list_type":"CPU","rows":[', "malformed_json"),
        ("empty-rows.json", b'{"list_type":"CPU","rows":[]}', "no_data_rows"),
    ],
)
def test_empty_and_malformed_json_are_rejected(
    mongo_client: FakeMongoClient,
    filename: str,
    content: bytes,
    expected_error: str,
) -> None:
    with TestClient(app) as client:
        response = client.post(
            "/masterlist/upload",
            files={"file": (filename, content, "application/json")},
        )

    assert response.status_code == 422
    assert expected_error in response.json()["validation_errors"]


def test_invalid_mongodb_target_is_refused_before_any_write(
    monkeypatch,
) -> None:
    client_calls = []
    monkeypatch.setattr(
        "backend.app.main.get_settings",
        lambda: Settings(mongodb_uri="mongodb://production.example:27017"),
    )
    monkeypatch.setattr(
        "backend.app.main.get_mongo_client",
        lambda: client_calls.append(True),
    )
    with TestClient(app) as client:
        response = client.post(
            "/masterlist/upload",
            files={
                "file": (
                    "cpu.json",
                    _json_file(
                        "CPU",
                        {
                            "CPUModel": "AMD EPYC 9654",
                            "Family": "Genoa",
                            "Model": "EPYC 9004",
                            "CPUManufacturer": "AMD",
                        },
                    ),
                    "application/json",
                )
            },
        )

    assert response.status_code == 503
    assert client_calls == []


@pytest.mark.parametrize(
    "path",
    [
        "/masterlist/batches",
        "/masterlist/batches/unknown",
        "/masterlist/batches/unknown/entries",
    ],
)
def test_batch_read_apis_refuse_non_local_mongodb(
    monkeypatch,
    path: str,
) -> None:
    client_calls = []
    monkeypatch.setattr(
        "backend.app.main.get_settings",
        lambda: Settings(mongodb_uri="mongodb://production.example:27017"),
    )
    monkeypatch.setattr(
        "backend.app.main.get_mongo_client",
        lambda: client_calls.append(True),
    )
    with TestClient(app) as client:
        response = client.get(path)

    assert response.status_code == 503
    assert client_calls == []


def test_partial_insert_is_hidden_failed_and_retry_is_idempotent(
    mongo_client: FakeMongoClient,
) -> None:
    rows = [
        {
            "CPUModel": f"AMD EPYC 965{number}",
            "Family": "Genoa",
            "Model": "EPYC 9004",
            "CPUManufacturer": "AMD",
        }
        for number in (4, 5)
    ]
    content = json.dumps({"list_type": "CPU", "rows": rows}).encode()
    entries = mongo_client.database[UPLOAD_ENTRIES_COLLECTION]
    entries.fail_on_replace_call = 2

    with TestClient(app) as client:
        failed = client.post(
            "/masterlist/upload",
            headers={"Idempotency-Key": "cpu-import-2026-01"},
            files={"file": ("cpu.json", content, "application/json")},
        )
        batch_id = failed.json()["detail"]["batch_id"]
        failed_batch = dict(
            mongo_client.database.collection.find_one({"batch_id": batch_id})
        )
        hidden_entries = client.get(f"/masterlist/batches/{batch_id}/entries")

        retried = client.post(
            "/masterlist/upload",
            headers={"Idempotency-Key": "cpu-import-2026-01"},
            files={"file": ("cpu.json", content, "application/json")},
        )
        duplicate_retry = client.post(
            "/masterlist/upload",
            headers={"Idempotency-Key": "cpu-import-2026-01"},
            files={"file": ("cpu.json", content, "application/json")},
        )
        changed_content = json.dumps(
            {"list_type": "CPU", "rows": [rows[0]]}
        ).encode()
        reused_key = client.post(
            "/masterlist/upload",
            headers={"Idempotency-Key": "cpu-import-2026-01"},
            files={"file": ("cpu.json", changed_content, "application/json")},
        )

    assert failed.status_code == 503
    assert failed_batch["processing_status"] == "failed"
    assert failed_batch["failure_reason"] == "entry_persistence_failed"
    assert "simulated persistence error" not in str(failed_batch)
    assert hidden_entries.status_code == 409
    assert retried.status_code == 201
    assert retried.json()["batch_id"] == batch_id
    assert duplicate_retry.status_code == 200
    assert reused_key.status_code == 409
    assert len(entries.inserted) == 2
    assert [entry["row_number"] for entry in entries.inserted] == [1, 2]
    assert mongo_client.database.collection.find_one(
        {"batch_id": batch_id}
    )["processing_status"] == "completed"


def test_batch_read_apis_paginate_and_filter_status(
    mongo_client: FakeMongoClient,
) -> None:
    rows = [
        {
            "CPUModel": f"AMD EPYC 965{number}",
            "Family": "Genoa",
            "Model": "EPYC 9004",
            "CPUManufacturer": "AMD",
        }
        for number in (4, 5, 6)
    ]
    content = json.dumps({"list_type": "CPU", "rows": rows}).encode()
    with TestClient(app) as client:
        upload = client.post(
            "/masterlist/upload",
            files={"file": ("cpu.json", content, "application/json")},
        )
        batch_id = upload.json()["batch_id"]
        batch_list = client.get("/masterlist/batches", params={"limit": 1})
        second_page = client.get(
            f"/masterlist/batches/{batch_id}/entries",
            params={"limit": 1, "offset": 1},
        )
        stored_entries = mongo_client.database[UPLOAD_ENTRIES_COLLECTION].inserted
        stored_entries[0]["verification_status"] = "verified"
        verified = client.get(
            f"/masterlist/batches/{batch_id}/entries",
            params={"verification_status": "verified"},
        )
        pending = client.get(
            f"/masterlist/batches/{batch_id}/entries",
            params={"verification_status": "pending"},
        )
        batch_detail = client.get(f"/masterlist/batches/{batch_id}")

    assert batch_list.status_code == 200
    assert batch_list.json()["total"] == 1
    assert len(batch_list.json()["batches"]) == 1
    assert second_page.status_code == 200
    assert second_page.json()["total"] == 3
    assert second_page.json()["entries"][0]["row_number"] == 2
    assert verified.json()["total"] == 1
    assert verified.json()["entries"][0]["verification_status"] == "verified"
    assert pending.json()["total"] == 2
    assert batch_detail.json()["total_entries"] == 3
    assert batch_detail.json()["verification_status_summary"] == {
        "verified": 1,
        "pending": 2,
    }
