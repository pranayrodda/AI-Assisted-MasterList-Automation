"""Task 8A tests: analyst export discovery and triage."""

from __future__ import annotations

import copy
import hashlib
import io
import json
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.discovery_rules import JUNK_RULES_VERSION, JunkRule, match_junk_rule
from backend.app.main import app
from backend.app.masterlist_discovery import (
    DISCOVERY_DATABASE,
    DISCOVERY_JOB_COLLECTION,
)

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

CPU_FIELD = "CPUModel"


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
    relationships = ET.Element(f"{{{PACKAGE_NS}}}Relationships")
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
        row = ET.SubElement(sheet_data, f"{{{MAIN_NS}}}row", {"r": str(row_index)})
        for column_index, value in enumerate(values, start=1):
            cell = ET.SubElement(
                row,
                f"{{{MAIN_NS}}}c",
                {"r": f"{_column_name(column_index)}{row_index}", "t": "inlineStr"},
            )
            inline = ET.SubElement(cell, f"{{{MAIN_NS}}}is")
            ET.SubElement(inline, f"{{{MAIN_NS}}}t").text = value
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as output:
        output.writestr("xl/workbook.xml", ET.tostring(workbook))
        output.writestr("xl/_rels/workbook.xml.rels", ET.tostring(relationships))
        output.writestr("xl/worksheets/sheet1.xml", ET.tostring(worksheet))
    return archive.getvalue()


def _save_reference_workbook(path: Path) -> None:
    import xml.etree.ElementTree as element_tree

    namespace_map = dict(getattr(element_tree, "_namespace_map", {}))
    try:
        from openpyxl import Workbook
    finally:
        if hasattr(element_tree, "_namespace_map"):
            element_tree._namespace_map.clear()
            element_tree._namespace_map.update(namespace_map)

    workbook = Workbook()
    benchmark = workbook.active
    benchmark.title = "Benchmark"
    benchmark.append(["benchmarkType", "benchmarkCategory"])
    benchmark.append(["HPL", "HPC"])

    instance_types = workbook.create_sheet("instanceType")
    instance_types.append(
        [
            "instanceType",
            "CPUModel",
            "CloudProvider",
            "Family",
            "CPUManufacturer",
            "No.ofCores",
        ]
    )
    instance_types.append(
        ["m7a.4xlarge", "AMD EPYC 9654", "AWS", "Genoa", "AMD", "64"]
    )

    sut_types = workbook.create_sheet("sutType")
    sut_types.append(["sutType"])
    sut_types.append(["Server"])

    cpu_models = workbook.create_sheet("CPUModel")
    cpu_models.append(
        ["CPUModel", "Family", "Model", "CPUManufacturer", "No.ofCores"]
    )
    for row in (
        ("9654", "Genoa", "AMD EPYC 9654", "AMD", "96"),
        ("9654P", "Genoa", "AMD EPYC 9654P", "AMD", "96"),
        ("AMD EPYC 9654 Processor", "Genoa", "AMD EPYC 9654 Processor", "AMD", "96"),
        ("9754", "Bergamo", "AMD EPYC 9754", "AMD", "128"),
        ("AMD EPYC_9754", "Bergamo", "AMD EPYC 9754", "AMD", "128"),
    ):
        cpu_models.append(list(row))

    server_oem = workbook.create_sheet("ServerOEM")
    server_oem.append(["Manufacturer", "Model"])
    server_oem.append(["Dell", "PowerEdge R760"])

    enums = workbook.create_sheet("ENUMs")
    enums.append(["Fields", "ENUM"])
    enums.append(["BootMode", "UEFI,Legacy"])

    aliases = workbook.create_sheet("Alias_instanceType")
    aliases.append(["Alias", "Original"])
    aliases.append(["m7a.4xl", "m7a.4xlarge"])
    workbook.save(path)


class _FakeCursor:
    def __init__(self, documents: list[dict]) -> None:
        self._documents = list(documents)

    def sort(self, *_: object, **__: object) -> "_FakeCursor":
        return self

    def skip(self, count: int) -> "_FakeCursor":
        self._documents = self._documents[count:]
        return self

    def limit(self, count: int) -> "_FakeCursor":
        self._documents = self._documents[:count]
        return self

    def __iter__(self):
        return iter(self._documents)


class FakeCollection:
    def __init__(self) -> None:
        self.documents: list[dict] = []
        self.indexes: list[tuple[object, bool, bool]] = []

    def create_index(self, keys: object, unique: bool = False, sparse: bool = False) -> None:
        self.indexes.append((keys, unique, sparse))

    def insert_one(self, document: dict) -> None:
        self.documents.append(copy.deepcopy(document))

    def find_one(self, query: dict) -> dict | None:
        for document in self.documents:
            if all(document.get(key) == value for key, value in query.items()):
                return document
        return None

    def count_documents(self, _: dict) -> int:
        return len(self.documents)

    def find(self, _: dict, __: dict | None = None) -> _FakeCursor:
        return _FakeCursor(self.documents)


class FakeDatabase:
    def __init__(self) -> None:
        self.collections: dict[str, FakeCollection] = {}

    def __getitem__(self, name: str) -> FakeCollection:
        return self.collections.setdefault(name, FakeCollection())


class FakeMongoClient:
    def __init__(self) -> None:
        self.database_names: list[str] = []
        self.databases: dict[str, FakeDatabase] = {}

    def __getitem__(self, name: str) -> FakeDatabase:
        self.database_names.append(name)
        return self.databases.setdefault(name, FakeDatabase())


@pytest.fixture
def discovery_env(monkeypatch, tmp_path: Path):
    workbook_path = tmp_path / "MasterList_v3.xlsx"
    _save_reference_workbook(workbook_path)
    client = FakeMongoClient()
    monkeypatch.setattr("backend.app.main.get_mongo_client", lambda: client)
    monkeypatch.setattr(
        "backend.app.main.get_settings",
        lambda: Settings(
            mongodb_uri="mongodb://127.0.0.1:27017",
            masterlist_path=str(workbook_path),
        ),
    )
    return client, workbook_path


def _upload(
    client: TestClient,
    filename: str,
    content: bytes,
    *,
    category: str | None = CPU_FIELD,
    field_name: str | None = None,
):
    data: dict[str, str] = {}
    if category is not None:
        data["category"] = category
    if field_name is not None:
        data["field_name"] = field_name
    return client.post(
        "/masterlist/discovery/upload",
        files={
            "file": (
                filename,
                content,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                if filename.endswith(".xlsx")
                else "application/json",
            )
        },
        data=data,
    )


def _job(client: FakeMongoClient) -> dict:
    database = client.databases[DISCOVERY_DATABASE]
    documents = database.collections[DISCOVERY_JOB_COLLECTION].documents
    assert len(documents) == 1
    return documents[0]


def _result_for(job: dict, original_value: str) -> dict:
    for row in job["results"]:
        if row["original_value"] == original_value:
            return row
    raise AssertionError(f"no discovery result for {original_value!r}")


def _load_workbook(content: bytes):
    import xml.etree.ElementTree as element_tree

    namespace_map = dict(getattr(element_tree, "_namespace_map", {}))
    try:
        from openpyxl import load_workbook
    finally:
        if hasattr(element_tree, "_namespace_map"):
            element_tree._namespace_map.clear()
            element_tree._namespace_map.update(namespace_map)
    return load_workbook(io.BytesIO(content))


def test_xlsx_format_a_upload_is_classified(discovery_env) -> None:
    mongo_client, _ = discovery_env
    content = _xlsx_bytes(
        "Export",
        [
            ["field_name", "raw_value", "frequency", "context"],
            ["CPUModel", "AMD EPYC 9654", "4", "batch export"],
            ["CPUModel", "AMD EPCY 9654", "2", "typo"],
        ],
    )
    with TestClient(app) as client:
        response = _upload(client, "export.xlsx", content)

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["input_format"] == "format_a"
    assert body["category"] == CPU_FIELD
    assert body["input_summary"]["total_input_rows"] == 2
    assert body["classification_counts"]["EXACT_MATCH"] == 1
    assert body["classification_counts"]["POSSIBLE_ALIAS"] == 1
    assert body["report_download_url"] == (
        f"/masterlist/discovery/{body['discovery_id']}/download"
    )


def test_json_format_a_upload_is_classified(discovery_env) -> None:
    mongo_client, _ = discovery_env
    payload = {
        "category": CPU_FIELD,
        "rows": [
            {
                "field_name": CPU_FIELD,
                "raw_value": "AMD EPYC 9654",
                "frequency": 3,
                "context": "export",
            }
        ],
    }
    with TestClient(app) as client:
        response = _upload(
            client,
            "export.json",
            json.dumps(payload).encode(),
            category=None,
        )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["input_format"] == "format_a"
    assert body["category"] == CPU_FIELD
    assert body["classification_counts"]["EXACT_MATCH"] == 1
    job = _job(mongo_client)
    assert job["results"][0]["frequency"] == 3
    assert job["reference"]["approval_status"] == "approval_not_verified"


def test_single_column_xlsx_is_supported(discovery_env) -> None:
    _, _ = discovery_env
    content = _xlsx_bytes(
        "Export",
        [["CPUModel"], ["AMD EPYC 9654"], ["AMD EPYC 9654P"]],
    )
    with TestClient(app) as client:
        response = _upload(
            client,
            "distinct.xlsx",
            content,
            field_name=CPU_FIELD,
        )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["input_format"] == "format_b"
    assert body["input_summary"]["total_input_rows"] == 2
    assert body["input_summary"]["assumed_frequency_row_count"] == 2
    assert body["classification_counts"]["EXACT_MATCH"] == 2


def test_missing_category_is_rejected(discovery_env) -> None:
    content = _xlsx_bytes("Export", [["CPUModel"], ["AMD EPYC 9654"]])
    with TestClient(app) as client:
        response = _upload(
            client,
            "distinct.xlsx",
            content,
            category=None,
            field_name=CPU_FIELD,
        )

    assert response.status_code == 422
    assert "missing_category" in response.json()["detail"]["validation_errors"]


def test_exact_match_uses_configured_reference(discovery_env) -> None:
    mongo_client, _ = discovery_env
    payload = {
        "category": CPU_FIELD,
        "values": ["AMD EPYC 9654", "9654"],
    }
    with TestClient(app) as client:
        response = _upload(client, "exact.json", json.dumps(payload).encode(), field_name=CPU_FIELD)

    assert response.status_code == 201, response.text
    job = _job(mongo_client)
    for value in ("AMD EPYC 9654", "9654"):
        result = _result_for(job, value)
        assert result["classification"] == "EXACT_MATCH"
        assert result["suggested_canonical_value"] == value
        assert result["requires_official_research"] is False
        assert result["requires_sme_review"] is False


def test_normalized_match_is_unambiguous(discovery_env) -> None:
    mongo_client, _ = discovery_env
    payload = {"category": CPU_FIELD, "values": ["AMD EPYC_9654"]}
    with TestClient(app) as client:
        response = _upload(
            client,
            "normalized.json",
            json.dumps(payload).encode(),
            field_name=CPU_FIELD,
        )

    assert response.status_code == 201, response.text
    job = _job(mongo_client)
    result = _result_for(job, "AMD EPYC_9654")
    assert result["classification"] == "NORMALIZED_MATCH"
    assert result["suggested_canonical_value"] == "AMD EPYC 9654"
    assert result["normalized_value"] == "amd epyc 9654"


def test_similar_cpu_sku_is_rejected_as_equivalence(discovery_env) -> None:
    mongo_client, _ = discovery_env
    payload = {"category": CPU_FIELD, "values": ["AMD EPCY 9654"]}
    with TestClient(app) as client:
        response = _upload(
            client,
            "sku.json",
            json.dumps(payload).encode(),
            field_name=CPU_FIELD,
        )

    assert response.status_code == 201, response.text
    job = _job(mongo_client)
    result = _result_for(job, "AMD EPCY 9654")
    assert result["classification"] == "POSSIBLE_ALIAS"
    assert result["suggested_canonical_value"] == "AMD EPYC 9654"
    suggested = {
        candidate["candidate_reference_value"]
        for candidate in result["top_candidates"]
    }
    assert "AMD EPYC 9654P" not in suggested
    warnings = {
        warning["candidate"] for warning in result["identifier_mismatch_warnings"]
    }
    assert "AMD EPYC 9654P" in warnings


def test_possible_alias_is_provisional(discovery_env) -> None:
    mongo_client, _ = discovery_env
    payload = {"category": CPU_FIELD, "values": ["AMD EPCY 9654"]}
    with TestClient(app) as client:
        response = _upload(
            client,
            "alias.json",
            json.dumps(payload).encode(),
            field_name=CPU_FIELD,
        )

    job = _job(mongo_client)
    result = _result_for(job, "AMD EPCY 9654")
    assert result["classification"] == "POSSIBLE_ALIAS"
    assert result["requires_sme_review"] is True
    assert result["requires_official_research"] is False
    assert "provisional" in result["reason"].lower()
    assert result["reference_source"] == "MasterList_v3.xlsx"


def test_possible_new_entry_is_provisional(discovery_env) -> None:
    mongo_client, _ = discovery_env
    payload = {"category": CPU_FIELD, "values": ["AMD EPYC 9999"]}
    with TestClient(app) as client:
        response = _upload(
            client,
            "new.json",
            json.dumps(payload).encode(),
            field_name=CPU_FIELD,
        )

    job = _job(mongo_client)
    result = _result_for(job, "AMD EPYC 9999")
    assert result["classification"] == "POSSIBLE_NEW_ENTRY"
    assert result["suggested_canonical_value"] is None
    assert result["requires_official_research"] is True
    assert result["requires_sme_review"] is True
    assert result["top_candidates"] == []


def test_junk_values_use_versioned_deterministic_rules(discovery_env) -> None:
    mongo_client, _ = discovery_env
    payload = {
        "category": CPU_FIELD,
        "rows": [
            {"field_name": CPU_FIELD, "raw_value": "N/A"},
            {"field_name": CPU_FIELD, "raw_value": "na"},
            {"field_name": CPU_FIELD, "raw_value": "To Be Filled By O.E.M."},
            {"field_name": CPU_FIELD, "raw_value": ""},
            {"field_name": CPU_FIELD, "raw_value": "Unknown"},
        ],
    }
    with TestClient(app) as client:
        response = _upload(client, "junk.json", json.dumps(payload).encode())

    assert response.status_code == 201, response.text
    job = _job(mongo_client)
    assert job["classification_counts"]["JUNK_OR_PLACEHOLDER"] == 5
    for row in job["results"]:
        assert row["junk_rule"]["version"] == JUNK_RULES_VERSION
        assert row["requires_official_research"] is False
        assert row["requires_sme_review"] is False


def test_junk_rules_are_field_scoped_and_exact() -> None:
    rules = (
        JunkRule(
            "cpu_placeholder",
            ("CPUModel",),
            "synthetic placeholder",
            "Synthetic placeholder",
        ),
    )
    assert match_junk_rule(
        "  Synthetic   PLACEHOLDER ", "CPUModel", "CPUModel", rules
    ) == {
        "rule_id": "cpu_placeholder",
        "version": JUNK_RULES_VERSION,
        "description": "Synthetic placeholder",
    }
    assert match_junk_rule(
        "Synthetic Placeholder", "GPU", "GPUModel", rules
    ) is None
    assert match_junk_rule(
        "Synthetic Placeholder Edition", "CPUModel", "CPUModel", rules
    ) is None


def test_conflicting_normalized_values_are_unresolved(discovery_env) -> None:
    mongo_client, _ = discovery_env
    payload = {"category": CPU_FIELD, "values": ["AMD  EPYC 9754"]}
    with TestClient(app) as client:
        response = _upload(
            client,
            "unresolved.json",
            json.dumps(payload).encode(),
            field_name=CPU_FIELD,
        )

    assert response.status_code == 201, response.text
    job = _job(mongo_client)
    result = _result_for(job, "AMD  EPYC 9754")
    assert result["classification"] == "UNRESOLVED"
    assert len(result["top_candidates"]) == 2
    assert result["requires_official_research"] is True
    assert result["requires_sme_review"] is True


def test_duplicate_values_aggregate_frequency(discovery_env) -> None:
    mongo_client, _ = discovery_env
    payload = {
        "category": CPU_FIELD,
        "rows": [
            {"field_name": CPU_FIELD, "raw_value": "AMD EPYC 9654", "frequency": 2},
            {"field_name": CPU_FIELD, "raw_value": "AMD EPYC 9654", "frequency": 3},
            {"field_name": CPU_FIELD, "raw_value": "AMD EPYC 9654"},
        ],
    }
    with TestClient(app) as client:
        response = _upload(client, "duplicates.json", json.dumps(payload).encode())

    assert response.status_code == 201, response.text
    job = _job(mongo_client)
    result = _result_for(job, "AMD EPYC 9654")
    assert result["frequency"] == 6
    assert result["frequency_assumed"] is False
    assert len(result["input_references"]) == 3
    assert job["input_summary"]["duplicate_input_row_count"] == 2
    assert job["input_summary"]["distinct_value_count"] == 1


def test_missing_frequency_defaults_to_one_and_is_marked_assumed(discovery_env) -> None:
    mongo_client, _ = discovery_env
    payload = {"category": CPU_FIELD, "values": ["AMD EPYC 9654"]}
    with TestClient(app) as client:
        response = _upload(
            client,
            "assumed.json",
            json.dumps(payload).encode(),
            field_name=CPU_FIELD,
        )

    job = _job(mongo_client)
    result = _result_for(job, "AMD EPYC 9654")
    assert result["frequency"] == 1
    assert result["frequency_assumed"] is True
    assert job["input_summary"]["assumed_frequency_row_count"] == 1


def test_invalid_frequency_is_rejected(discovery_env) -> None:
    payload = {
        "category": CPU_FIELD,
        "rows": [
            {"field_name": CPU_FIELD, "raw_value": "AMD EPYC 9654", "frequency": "abc"}
        ],
    }
    with TestClient(app) as client:
        response = _upload(client, "invalid.json", json.dumps(payload).encode())

    assert response.status_code == 422
    errors = response.json()["detail"]["validation_errors"]
    assert any("invalid_frequency" in error for error in errors)


def test_candidate_ranking_is_ordered_and_capped(discovery_env) -> None:
    mongo_client, _ = discovery_env
    payload = {"category": CPU_FIELD, "values": ["AMD EPCY 9654"]}
    with TestClient(app) as client:
        response = _upload(
            client,
            "ranking.json",
            json.dumps(payload).encode(),
            field_name=CPU_FIELD,
        )

    job = _job(mongo_client)
    result = _result_for(job, "AMD EPCY 9654")
    scores = [candidate["ranking_score"] for candidate in result["top_candidates"]]
    assert len(scores) <= 3
    assert scores == sorted(scores, reverse=True)
    assert all(candidate["source_workbook"] == "MasterList_v3.xlsx" for candidate in result["top_candidates"])


def test_xlsx_report_has_three_sheets(discovery_env) -> None:
    mongo_client, _ = discovery_env
    payload = {
        "category": CPU_FIELD,
        "rows": [
            {"field_name": CPU_FIELD, "raw_value": "AMD EPYC 9654", "frequency": 10},
            {"field_name": CPU_FIELD, "raw_value": "AMD EPCY 9654", "frequency": 4},
            {"field_name": CPU_FIELD, "raw_value": "AMD EPYC 9999", "frequency": 2},
            {"field_name": CPU_FIELD, "raw_value": "N/A", "frequency": 1},
        ],
    }
    with TestClient(app) as client:
        uploaded = _upload(client, "report.json", json.dumps(payload).encode())
        discovery_id = uploaded.json()["discovery_id"]
        response = client.get(
            f"/masterlist/discovery/{discovery_id}/download"
        )

    assert response.status_code == 200
    workbook = _load_workbook(response.content)
    assert workbook.sheetnames == [
        "Summary",
        "Discovery Results",
        "Unmatched Priorities",
    ]
    results = workbook["Discovery Results"]
    assert [cell.value for cell in results[1]] == [
        "MasterList category",
        "Field name",
        "Original value",
        "Frequency",
        "Normalized value",
        "Match classification",
        "Suggested canonical value",
        "Candidate references",
        "Similarity scores",
        "Identifier mismatch warning",
        "Context used",
        "Reference source",
        "Reference approval status",
        "Requires official research",
        "Requires SME review",
        "Reason",
    ]
    priorities = workbook["Unmatched Priorities"]
    frequencies = [row[1] for row in priorities.iter_rows(min_row=2, values_only=True)]
    assert frequencies == sorted(frequencies, reverse=True)


def test_summary_counts_are_accurate(discovery_env) -> None:
    mongo_client, _ = discovery_env
    payload = {
        "category": CPU_FIELD,
        "rows": [
            {"field_name": CPU_FIELD, "raw_value": "AMD EPYC 9654", "frequency": 5},
            {"field_name": CPU_FIELD, "raw_value": "AMD EPYC_9654", "frequency": 3},
            {"field_name": CPU_FIELD, "raw_value": "AMD EPCY 9654", "frequency": 2},
            {"field_name": CPU_FIELD, "raw_value": "AMD EPYC 9999", "frequency": 2},
            {"field_name": CPU_FIELD, "raw_value": "N/A", "frequency": 1},
            {"field_name": CPU_FIELD, "raw_value": "AMD  EPYC 9754", "frequency": 1},
        ],
    }
    with TestClient(app) as client:
        uploaded = _upload(client, "summary.json", json.dumps(payload).encode())

    assert uploaded.status_code == 201, uploaded.text
    body = uploaded.json()
    counts = body["classification_counts"]
    assert sum(counts.values()) == body["input_summary"]["distinct_value_count"] == 6
    assert body["input_summary"]["total_input_rows"] == 6
    assert body["total_affected_frequency"] == 14
    assert counts == {
        "EXACT_MATCH": 1,
        "NORMALIZED_MATCH": 1,
        "POSSIBLE_ALIAS": 1,
        "POSSIBLE_NEW_ENTRY": 1,
        "JUNK_OR_PLACEHOLDER": 1,
        "UNRESOLVED": 1,
    }


def test_report_download_returns_attachment(discovery_env) -> None:
    mongo_client, _ = discovery_env
    payload = {"category": CPU_FIELD, "values": ["AMD EPYC 9654"]}
    with TestClient(app) as client:
        uploaded = _upload(
            client,
            "download.json",
            json.dumps(payload).encode(),
            field_name=CPU_FIELD,
        )
        discovery_id = uploaded.json()["discovery_id"]
        response = client.get(f"/masterlist/discovery/{discovery_id}/download")
        missing = client.get("/masterlist/discovery/does-not-exist/download")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert (
        f"masterlist_discovery_{discovery_id}.xlsx"
        in response.headers["content-disposition"]
    )
    assert missing.status_code == 404


def test_reference_workbook_is_read_only(discovery_env) -> None:
    mongo_client, workbook_path = discovery_env
    before = hashlib.sha256(workbook_path.read_bytes()).hexdigest()
    payload = {
        "category": CPU_FIELD,
        "values": ["AMD EPYC 9654", "AMD EPCY 9654", "N/A"],
    }
    with TestClient(app) as client:
        response = _upload(
            client,
            "read-only.json",
            json.dumps(payload).encode(),
            field_name=CPU_FIELD,
        )

    assert response.status_code == 201, response.text
    after = hashlib.sha256(workbook_path.read_bytes()).hexdigest()
    assert before == after


def test_mongo_writes_are_isolated_to_discovery_jobs(discovery_env) -> None:
    mongo_client, _ = discovery_env
    payload = {"category": CPU_FIELD, "values": ["AMD EPYC 9654"]}
    with TestClient(app) as client:
        response = _upload(
            client,
            "isolation.json",
            json.dumps(payload).encode(),
            field_name=CPU_FIELD,
        )
        discovery_id = response.json()["discovery_id"]
        job_response = client.get(f"/masterlist/discovery/{discovery_id}")

    assert response.status_code == 201
    assert set(mongo_client.database_names) == {DISCOVERY_DATABASE}
    database = mongo_client.databases[DISCOVERY_DATABASE]
    assert sorted(database.collections) == [DISCOVERY_JOB_COLLECTION]
    stored = database.collections[DISCOVERY_JOB_COLLECTION].documents
    assert len(stored) == 1
    assert stored[0]["input_type"] == "ANALYST_EXPORT"
    assert job_response.status_code == 200
    assert job_response.json()["status"] == "completed"


def test_existing_api_endpoints_still_respond(discovery_env) -> None:
    with TestClient(app) as client:
        health = client.get("/health")
        batches = client.get("/masterlist/batches")

    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    assert batches.status_code == 200
    assert batches.json()["batches"] == []


def test_malformed_and_unsupported_inputs_are_rejected(discovery_env) -> None:
    with TestClient(app) as client:
        malformed = _upload(client, "broken.json", b"{not-json")
        extension = _upload(client, "values.csv", b"a,b")
        empty = _upload(client, "empty.json", b"")
        unsupported = _upload(
            client,
            "values.json",
            json.dumps({"rows": ["AMD EPYC 9654"]}).encode(),
            category="BenchmarkName",
        )

    assert "malformed_json" in malformed.json()["detail"]["validation_errors"]
    assert "unsupported_file_extension" in extension.json()["detail"]["validation_errors"]
    assert "empty_file" in empty.json()["detail"]["validation_errors"]
    assert "unsupported_category" in unsupported.json()["detail"]["validation_errors"]


def test_future_categories_are_stored_without_matching(discovery_env) -> None:
    mongo_client, _ = discovery_env
    payload = {"category": "GPU", "values": ["Some GPU"]}
    with TestClient(app) as client:
        response = _upload(
            client,
            "gpu.json",
            json.dumps(payload).encode(),
            category="GPU",
            field_name="GPUModel",
        )

    assert response.status_code == 201, response.text
    job = _job(mongo_client)
    assert job["category"] == "GPU"
    assert job["classification_counts"]["UNRESOLVED"] == 1
    assert "not implemented" in job["results"][0]["reason"]
