"""Task 8A.1 tests: category-specific MasterList matching.

Every test runs against a synthetic, temporary reference workbook. The real
MasterList workbooks are read-only inputs and are never modified here; when
they are absent the pipeline must report ``NO_REFERENCE_DATA``.
"""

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
from backend.app.discovery_registry import CATEGORY_REGISTRY_VERSION
from backend.app.discovery_rules import match_junk_rule
from backend.app.main import app
from backend.app.masterlist_discovery import (
    DISCOVERY_DATABASE,
    DISCOVERY_JOB_COLLECTION,
    IMPLEMENTED_CATEGORIES,
    SUPPORTED_CATEGORIES,
)

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_EXPORT_DIR = PROJECT_ROOT / "tests" / "fixtures" / "synthetic_analyst_exports"

# Synthetic reference data. Values are deliberately small and clearly
# synthetic; they are never treated as an approved, verified MasterList.
REFERENCE_SHEETS: dict[str, list[list[str]]] = {
    "CPUModel": [
        ["CPUModel", "Family", "Model", "CPUManufacturer", "No.ofCores"],
        ["9654", "Genoa", "AMD EPYC 9654", "AMD", "96"],
        ["9654P", "Genoa", "AMD EPYC 9654P", "AMD", "96"],
        ["9754", "Bergamo", "AMD EPYC 9754", "AMD", "128"],
        ["6980P", "Granite Rapids", "Intel Xeon 6980P", "Intel", "128"],
    ],
    "instanceType": [
        ["instanceType", "CloudProvider", "Family", "CPUManufacturer", "No.ofCores"],
        ["m7a.4xlarge", "AWS", "m7a", "AMD", "16"],
        ["m7a.8xlarge", "AWS", "m7a", "AMD", "32"],
        ["Standard_D8as_v5", "Azure", "Dsv5", "AMD", "8"],
        ["n2-standard-8", "GCP", "n2-standard", "Intel", "8"],
    ],
    "ServerOEM": [
        ["Manufacturer", "Model"],
        ["Dell", "PowerEdge R760"],
        ["HPE", "PowerEdge R760"],
        ["HPE", "ProLiant DL380 Gen11"],
    ],
    "OS": [
        ["Distribution", "Version"],
        ["RHEL", "9.6"],
        ["RHEL", "8.1"],
        ["Ubuntu", "24.04"],
    ],
    "Alias_instanceType": [
        ["Alias", "Original"],
        ["m7a.4xl", "m7a.4xlarge"],
    ],
}


def _column_name(index: int) -> str:
    result = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _sheet_xml(rows: list[list[str]]) -> bytes:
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
    return ET.tostring(worksheet)


def _workbook_bytes(sheets: dict[str, list[list[str]]]) -> bytes:
    workbook = ET.Element("workbook", {"xmlns": MAIN_NS, "xmlns:r": REL_NS})
    sheet_nodes = ET.SubElement(workbook, f"{{{MAIN_NS}}}sheets")
    relationships = ET.Element(f"{{{PACKAGE_NS}}}Relationships")
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as output:
        for position, (name, rows) in enumerate(sheets.items(), start=1):
            relationship_id = f"rId{position}"
            ET.SubElement(
                sheet_nodes,
                f"{{{MAIN_NS}}}sheet",
                {
                    "name": name,
                    "sheetId": str(position),
                    f"{{{REL_NS}}}id": relationship_id,
                },
            )
            ET.SubElement(
                relationships,
                f"{{{PACKAGE_NS}}}Relationship",
                {
                    "Id": relationship_id,
                    "Type": (
                        "http://schemas.openxmlformats.org/officeDocument/2006/"
                        "relationships/worksheet"
                    ),
                    "Target": f"worksheets/sheet{position}.xml",
                },
            )
            output.writestr(
                f"xl/worksheets/sheet{position}.xml",
                _sheet_xml(rows),
            )
        output.writestr("xl/workbook.xml", ET.tostring(workbook))
        output.writestr("xl/_rels/workbook.xml.rels", ET.tostring(relationships))
    return archive.getvalue()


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


def _install_settings(monkeypatch, mongo: FakeMongoClient, **settings: object) -> None:
    monkeypatch.setattr("backend.app.main.get_mongo_client", lambda: mongo)
    monkeypatch.setattr(
        "backend.app.main.get_settings",
        lambda: Settings(
            mongodb_uri="mongodb://127.0.0.1:27017",
            **settings,
        ),
    )


@pytest.fixture
def multicategory_env(monkeypatch, tmp_path: Path):
    workbook_path = tmp_path / "MasterList_v3.xlsx"
    workbook_path.write_bytes(_workbook_bytes(REFERENCE_SHEETS))
    mongo = FakeMongoClient()
    _install_settings(monkeypatch, mongo, masterlist_path=str(workbook_path))
    return mongo, workbook_path


@pytest.fixture
def missing_reference_env(monkeypatch, tmp_path: Path):
    # Isolate the registry default paths as well, so the test cannot depend on
    # whether real MasterList workbooks happen to exist in the repository.
    monkeypatch.setattr(
        "backend.app.discovery_reference.PROJECT_ROOT", tmp_path
    )
    mongo = FakeMongoClient()
    _install_settings(
        monkeypatch,
        mongo,
        masterlist_path=str(tmp_path / "absent_masterlist.xlsx"),
    )
    return mongo


def _upload(
    client: TestClient,
    filename: str,
    content: bytes,
    *,
    category: str | None = None,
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


def _run(mongo: FakeMongoClient, payload: dict) -> dict:
    with TestClient(app) as client:
        response = _upload(
            client,
            "export.json",
            json.dumps(payload).encode(),
        )
    assert response.status_code == 201, response.text
    return _job(mongo)


def _job(mongo: FakeMongoClient) -> dict:
    documents = (
        mongo.databases[DISCOVERY_DATABASE]
        .collections[DISCOVERY_JOB_COLLECTION]
        .documents
    )
    assert len(documents) == 1
    return documents[0]


def _results_for(job: dict, original_value: str) -> list[dict]:
    rows = [row for row in job["results"] if row["original_value"] == original_value]
    assert rows, f"no discovery result for {original_value!r}"
    return rows


def _result_for(job: dict, original_value: str) -> dict:
    rows = _results_for(job, original_value)
    assert len(rows) == 1
    return rows[0]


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


# ---------------------------------------------------------------------------
# 1-3: CPU model matching
# ---------------------------------------------------------------------------


def test_cpu_exact_match_uses_manufacturer_identity(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "CPUModel",
            "rows": [
                {"field_name": "CPUModel", "raw_value": "9654", "CPUManufacturer": "AMD"},
                {
                    "field_name": "CPUModel",
                    "raw_value": "6980P",
                    "CPUManufacturer": "Intel",
                },
            ],
        },
    )

    amd = _result_for(job, "9654")
    intel = _result_for(job, "6980P")
    assert amd["classification"] == "EXACT_MATCH"
    assert amd["suggested_canonical_value"] == "9654"
    assert amd["context_used"] == [{"field": "CPUManufacturer", "value": "AMD"}]
    assert amd["requires_official_research"] is False
    assert intel["classification"] == "EXACT_MATCH"
    assert intel["suggested_canonical_value"] == "6980P"


def test_cpu_sku_suffix_is_not_treated_as_equivalent(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "CPUModel",
            "rows": [
                {"field_name": "CPUModel", "raw_value": "9654G", "CPUManufacturer": "AMD"},
                {
                    "field_name": "CPUModel",
                    "raw_value": "9654P",
                    "CPUManufacturer": "AMD",
                },
            ],
        },
    )

    suffix = _result_for(job, "9654G")
    assert suffix["classification"] == "POSSIBLE_NEW_ENTRY"
    assert suffix["suggested_canonical_value"] is None
    assert suffix["top_candidates"] == []
    warnings = {
        warning["candidate"] for warning in suffix["identifier_mismatch_warnings"]
    }
    assert "9654" in warnings

    exact_suffix = _result_for(job, "9654P")
    assert exact_suffix["classification"] == "EXACT_MATCH"
    assert exact_suffix["suggested_canonical_value"] == "9654P"


def test_cpu_manufacturer_conflict_is_unresolved(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "CPUModel",
            "rows": [
                {"field_name": "CPUModel", "raw_value": "9754", "CPUManufacturer": "Intel"}
            ],
        },
    )

    result = _result_for(job, "9754")
    assert result["classification"] == "UNRESOLVED"
    assert result["identity_ambiguous"] is True
    assert "CPUManufacturer" in result["reason"]
    assert result["suggested_canonical_value"] is None


def test_cpu_model_cross_check_conflict_is_unresolved(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "CPUModel",
            "rows": [
                {
                    "field_name": "CPUModel",
                    "raw_value": "9754",
                    "CPUManufacturer": "AMD",
                    "Model": "AMD EPYC 9654",
                }
            ],
        },
    )

    result = _result_for(job, "9754")
    assert result["classification"] == "UNRESOLVED"
    assert "CPUModel/Model" in result["reason"]
    assert result["identifier_mismatch_warnings"][0]["candidate"] == "AMD EPYC 9654"


# ---------------------------------------------------------------------------
# 4-6: Cloud instance matching
# ---------------------------------------------------------------------------


def test_cloud_instance_composite_identity_is_enforced(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "instanceType",
            "rows": [
                {
                    "field_name": "instanceType",
                    "raw_value": "m7a.4xlarge",
                    "CloudProvider": "AWS",
                },
                {
                    "field_name": "instanceType",
                    "raw_value": "Standard_D8as_v5",
                    "CloudProvider": "Azure",
                },
            ],
        },
    )

    aws = _result_for(job, "m7a.4xlarge")
    azure = _result_for(job, "Standard_D8as_v5")
    assert aws["classification"] == "EXACT_MATCH"
    assert aws["suggested_canonical_value"] == "m7a.4xlarge"
    assert azure["classification"] == "EXACT_MATCH"
    assert azure["suggested_canonical_value"] == "Standard_D8as_v5"


def test_cloud_providers_are_never_merged(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "instanceType",
            "rows": [
                {
                    "field_name": "instanceType",
                    "raw_value": "m7a.4xlarge",
                    "CloudProvider": "Azure",
                }
            ],
        },
    )

    result = _result_for(job, "m7a.4xlarge")
    assert result["classification"] == "UNRESOLVED"
    assert result["identity_ambiguous"] is True
    assert "CloudProvider" in result["reason"]
    assert result["suggested_canonical_value"] is None


def test_cloud_instance_size_difference_is_protected(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "instanceType",
            "rows": [
                {
                    "field_name": "instanceType",
                    "raw_value": "m7a.16xlarge",
                    "CloudProvider": "AWS",
                }
            ],
        },
    )

    result = _result_for(job, "m7a.16xlarge")
    assert result["classification"] == "POSSIBLE_NEW_ENTRY"
    assert result["top_candidates"] == []
    warnings = {
        warning["candidate"] for warning in result["identifier_mismatch_warnings"]
    }
    assert {"m7a.4xlarge", "m7a.8xlarge"} <= warnings


def test_approved_instance_alias_resolves_to_canonical_value(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "instanceType",
            "rows": [
                {
                    "field_name": "instanceType",
                    "raw_value": "m7a.4xl",
                    "CloudProvider": "AWS",
                }
            ],
        },
    )

    result = _result_for(job, "m7a.4xl")
    assert result["classification"] == "NORMALIZED_MATCH"
    assert result["suggested_canonical_value"] == "m7a.4xlarge"
    assert "alias" in result["reason"].lower()
    assert result["requires_official_research"] is False


# ---------------------------------------------------------------------------
# 7-9: OEM server matching
# ---------------------------------------------------------------------------


def test_oem_composite_identity_matches_model_and_composite(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "ServerOEM",
            "rows": [
                {
                    "field_name": "ServerOEM",
                    "raw_value": "PowerEdge R760",
                    "Manufacturer": "Dell",
                },
                {
                    "field_name": "ServerOEM",
                    "raw_value": "Dell PowerEdge R760",
                    "Manufacturer": "Dell",
                },
                {
                    "field_name": "ServerOEM",
                    "raw_value": "PowerEdge R760",
                    "Manufacturer": "HPE",
                },
            ],
        },
    )

    results = _results_for(job, "PowerEdge R760")
    assert [row["classification"] for row in results] == [
        "EXACT_MATCH",
        "EXACT_MATCH",
    ]
    assert {row["context_used"][0]["value"] for row in results} == {"Dell", "HPE"}
    composite = _result_for(job, "Dell PowerEdge R760")
    assert composite["classification"] == "EXACT_MATCH"
    assert composite["suggested_canonical_value"] == "Dell PowerEdge R760"


def test_oem_manufacturers_are_isolated(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "ServerOEM",
            "rows": [
                {
                    "field_name": "ServerOEM",
                    "raw_value": "PowerEdge R760",
                    "Manufacturer": "Lenovo",
                }
            ],
        },
    )

    result = _result_for(job, "PowerEdge R760")
    assert result["classification"] == "UNRESOLVED"
    assert "Manufacturer" in result["reason"]
    assert len(result["top_candidates"]) == 2
    assert result["suggested_canonical_value"] is None


def test_oem_placeholder_is_junk_within_its_scope(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "ServerOEM",
            "rows": [
                {
                    "field_name": "ServerOEM",
                    "raw_value": "Models not publicly listed",
                }
            ],
        },
    )

    result = _result_for(job, "Models not publicly listed")
    assert result["classification"] == "JUNK_OR_PLACEHOLDER"
    assert result["junk_rule"]["rule_id"] == "oem_models_not_listed_placeholder"
    # The OEM placeholder rule never applies to non-OEM fields.
    assert match_junk_rule("Models not publicly listed", "CPUModel", "CPUModel") is None


def test_oem_possible_alias_remains_provisional(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "ServerOEM",
            "rows": [
                {
                    "field_name": "ServerOEM",
                    "raw_value": "Power Edge R760",
                    "Manufacturer": "Dell",
                }
            ],
        },
    )

    result = _result_for(job, "Power Edge R760")
    assert result["classification"] == "POSSIBLE_ALIAS"
    assert result["suggested_canonical_value"] == "PowerEdge R760"
    assert result["requires_sme_review"] is True
    assert result["requires_official_research"] is False
    assert "provisional" in result["reason"].lower()


# ---------------------------------------------------------------------------
# 10-12: OS matching
# ---------------------------------------------------------------------------


def test_os_exact_version_match(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "OS",
            "rows": [
                {"field_name": "OS", "raw_value": "RHEL 9.6"},
                {"field_name": "OS", "raw_value": "Ubuntu 24.04"},
            ],
        },
    )

    rhel = _result_for(job, "RHEL 9.6")
    ubuntu = _result_for(job, "Ubuntu 24.04")
    assert rhel["classification"] == "EXACT_MATCH"
    assert rhel["suggested_canonical_value"] == "RHEL 9.6"
    assert ubuntu["classification"] == "EXACT_MATCH"
    assert ubuntu["suggested_canonical_value"] == "Ubuntu 24.04"


def test_os_versions_are_never_treated_as_equivalent(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "OS",
            "rows": [
                {"field_name": "OS", "raw_value": "RHEL 9.5"},
                {"field_name": "OS", "raw_value": "RHEL 8.10"},
            ],
        },
    )

    newer = _result_for(job, "RHEL 9.5")
    assert newer["classification"] == "POSSIBLE_NEW_ENTRY"
    assert newer["suggested_canonical_value"] is None
    assert "RHEL 9.6" in {
        warning["candidate"] for warning in newer["identifier_mismatch_warnings"]
    }

    # 8.10 is not 8.1: trailing zeros are significant version tokens.
    trailing_zero = _result_for(job, "RHEL 8.10")
    assert trailing_zero["classification"] == "POSSIBLE_NEW_ENTRY"
    assert "RHEL 8.1" in {
        warning["candidate"]
        for warning in trailing_zero["identifier_mismatch_warnings"]
    }


def test_os_distributions_are_never_cross_matched(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "OS",
            "rows": [
                {"field_name": "OS", "raw_value": "Red Hat Enterprise Linux 9.6"},
                {"field_name": "OS", "raw_value": "Ubuntu 22.04"},
                {"field_name": "OS", "raw_value": "Solaris 11.4"},
            ],
        },
    )

    normalized = _result_for(job, "Red Hat Enterprise Linux 9.6")
    assert normalized["classification"] == "NORMALIZED_MATCH"
    assert normalized["suggested_canonical_value"] == "RHEL 9.6"

    ubuntu = _result_for(job, "Ubuntu 22.04")
    assert ubuntu["classification"] == "POSSIBLE_NEW_ENTRY"
    warnings = {
        warning["candidate"] for warning in ubuntu["identifier_mismatch_warnings"]
    }
    assert warnings == {"Ubuntu 24.04"}

    unknown = _result_for(job, "Solaris 11.4")
    assert unknown["classification"] == "UNRESOLVED"
    assert unknown["requires_sme_review"] is True


# ---------------------------------------------------------------------------
# 13-14: Missing context and missing reference data
# ---------------------------------------------------------------------------


def test_missing_required_context_is_flagged(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "instanceType",
            "rows": [
                {"field_name": "instanceType", "raw_value": "m7a.4xlarge"}
            ],
        },
    )

    result = _result_for(job, "m7a.4xlarge")
    assert result["classification"] == "EXACT_MATCH"
    assert result["identity_ambiguous"] is True
    assert result["requires_sme_review"] is True
    assert "CloudProvider" in result["reason"]


def test_missing_os_version_is_unresolved(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "OS",
            "rows": [{"field_name": "OS", "raw_value": "RHEL"}],
        },
    )

    result = _result_for(job, "RHEL")
    assert result["classification"] == "UNRESOLVED"
    assert result["identity_ambiguous"] is True
    assert "version" in result["reason"].lower()


def test_missing_reference_data_is_explicit(monkeypatch, missing_reference_env) -> None:
    mongo = missing_reference_env
    for category, field in (
        ("CPUModel", "CPUModel"),
        ("instanceType", "instanceType"),
        ("ServerOEM", "ServerOEM"),
        ("OS", "OS"),
    ):
        mongo.databases.clear()
        mongo.database_names.clear()
        job = _run(
            mongo,
            {
                "category": category,
                "rows": [{"field_name": field, "raw_value": "Sample Value 99"}],
            },
        )
        assert job["classification_counts"] == {"NO_REFERENCE_DATA": 1}
        assert job["reference"]["status"] == "missing"
        assert job["reference"]["approval_status"] == "approval_not_verified"
        result = job["results"][0]
        assert result["reference_status"] == "missing"
        assert result["requires_sme_review"] is True
        assert result["requires_official_research"] is False
        assert "not compared" in result["reason"]
        assert result["classification"] != "POSSIBLE_NEW_ENTRY"


# ---------------------------------------------------------------------------
# 15-17: Aliases and provisional classifications
# ---------------------------------------------------------------------------


def test_cpu_possible_alias_is_provisional(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "CPUModel",
            "rows": [
                {
                    "field_name": "CPUModel",
                    "raw_value": "AMD EPCY 9654",
                    "CPUManufacturer": "AMD",
                }
            ],
        },
    )

    result = _result_for(job, "AMD EPCY 9654")
    assert result["classification"] == "POSSIBLE_ALIAS"
    assert result["suggested_canonical_value"] == "AMD EPYC 9654"
    assert result["requires_sme_review"] is True
    assert result["reference_approval_status"] == "approval_not_verified"
    assert {
        candidate["candidate_reference_value"]
        for candidate in result["top_candidates"]
    } == {"AMD EPYC 9654"}


def test_possible_new_entry_is_provisional(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "CPUModel",
            "rows": [
                {"field_name": "CPUModel", "raw_value": "9655", "CPUManufacturer": "AMD"}
            ],
        },
    )

    result = _result_for(job, "9655")
    assert result["classification"] == "POSSIBLE_NEW_ENTRY"
    assert result["suggested_canonical_value"] is None
    assert result["top_candidates"] == []
    assert result["requires_official_research"] is True
    assert result["requires_sme_review"] is True
    assert "9654" in {
        warning["candidate"] for warning in result["identifier_mismatch_warnings"]
    }


# ---------------------------------------------------------------------------
# 18: Frequency aggregation
# ---------------------------------------------------------------------------


def test_identity_aware_frequency_aggregation(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "CPUModel",
            "rows": [
                {"field_name": "CPUModel", "raw_value": "9754", "frequency": 2, "CPUManufacturer": "AMD"},
                {"field_name": "CPUModel", "raw_value": "9754", "frequency": 3, "CPUManufacturer": "AMD"},
                {"field_name": "CPUModel", "raw_value": "9754", "frequency": 4, "CPUManufacturer": "Intel"},
            ],
        },
    )

    assert job["input_summary"]["distinct_value_count"] == 2
    assert job["input_summary"]["duplicate_input_row_count"] == 1
    assert job["total_affected_frequency"] == 9

    amd_rows = [
        row
        for row in _results_for(job, "9754")
        if row["context_used"] == [{"field": "CPUManufacturer", "value": "AMD"}]
    ]
    assert len(amd_rows) == 1
    assert amd_rows[0]["frequency"] == 5
    assert amd_rows[0]["frequency_assumed"] is False
    assert amd_rows[0]["classification"] == "EXACT_MATCH"
    assert len(amd_rows[0]["input_references"]) == 2

    intel_rows = [
        row
        for row in _results_for(job, "9754")
        if row["context_used"] == [{"field": "CPUManufacturer", "value": "Intel"}]
    ]
    assert len(intel_rows) == 1
    assert intel_rows[0]["frequency"] == 4
    assert intel_rows[0]["classification"] == "UNRESOLVED"

    # Unresolved work is ordered by affected frequency.
    assert job["results"][0]["frequency"] == 5


# ---------------------------------------------------------------------------
# 19-22: Report, preservation, isolation, regressions
# ---------------------------------------------------------------------------


def test_multicategory_report_contains_category_summary(multicategory_env) -> None:
    mongo, _ = multicategory_env
    with TestClient(app) as client:
        uploaded = _upload(
            client,
            "os_report.json",
            json.dumps(
                {
                    "category": "OS",
                    "rows": [
                        {"field_name": "OS", "raw_value": "RHEL 9.6", "frequency": 10},
                        {"field_name": "OS", "raw_value": "RHEL 9.5", "frequency": 4},
                        {"field_name": "OS", "raw_value": "Ubuntu 22.04", "frequency": 2},
                        {"field_name": "OS", "raw_value": "N/A", "frequency": 1},
                    ],
                }
            ).encode(),
        )
        discovery_id = uploaded.json()["discovery_id"]
        response = client.get(f"/masterlist/discovery/{discovery_id}/download")

    assert response.status_code == 200
    workbook = _load_workbook(response.content)
    summary = [
        [cell for cell in row]
        for row in workbook["Summary"].iter_rows(values_only=True)
    ]

    def _row_after(label: str) -> list:
        for index, row in enumerate(summary):
            if row and row[0] == label:
                return summary[index + 1]
        raise AssertionError(f"summary row {label!r} not found")

    header = _row_after("Category-wise discovery counts")
    assert header[:8] == [
        "Category",
        "Exact",
        "Normalized",
        "Possible alias",
        "Possible new entry",
        "Junk/placeholder",
        "Unresolved",
        "No reference data",
    ]
    os_row = summary[summary.index(header) + 1]
    assert os_row[0] == "OS"
    assert os_row[1] == 1
    assert os_row[4] == 2
    assert os_row[5] == 1

    results = workbook["Discovery Results"]
    assert results.max_column == 16
    assert results.cell(row=2, column=1).value == "OS"

    priorities = workbook["Unmatched Priorities"]
    frequencies = [
        row[1]
        for row in priorities.iter_rows(min_row=2, values_only=True)
    ]
    assert frequencies == sorted(frequencies, reverse=True)


def test_original_values_and_reference_workbook_are_preserved(multicategory_env) -> None:
    mongo, workbook_path = multicategory_env
    before = hashlib.sha256(workbook_path.read_bytes()).hexdigest()
    job = _run(
        mongo,
        {
            "category": "CPUModel",
            "rows": [
                {
                    "field_name": "CPUModel",
                    "raw_value": "AMD  EPYC_9654 ",
                    "frequency": 7,
                    "CPUManufacturer": "AMD",
                }
            ],
        },
    )

    assert hashlib.sha256(workbook_path.read_bytes()).hexdigest() == before
    result = _result_for(job, "AMD  EPYC_9654 ")
    assert result["classification"] == "NORMALIZED_MATCH"
    assert result["normalized_value"] == "amd epyc 9654"
    assert result["context_used"] == [{"field": "CPUManufacturer", "value": "AMD"}]
    assert result["input_references"] == [
        {"row_number": 1, "frequency": 7, "frequency_assumed": False}
    ]
    assert result["frequency"] == 7


def test_mongodb_writes_are_isolated_to_discovery_jobs(multicategory_env) -> None:
    mongo, _ = multicategory_env
    with TestClient(app) as client:
        response = _upload(
            client,
            "isolation.json",
            json.dumps(
                {
                    "category": "instanceType",
                    "rows": [
                        {
                            "field_name": "instanceType",
                            "raw_value": "n2-standard-8",
                            "CloudProvider": "GCP",
                        }
                    ],
                }
            ).encode(),
        )
        discovery_id = response.json()["discovery_id"]
        detail = client.get(f"/masterlist/discovery/{discovery_id}")

    assert response.status_code == 201
    assert set(mongo.database_names) == {DISCOVERY_DATABASE}
    database = mongo.databases[DISCOVERY_DATABASE]
    assert sorted(database.collections) == [DISCOVERY_JOB_COLLECTION]
    assert len(database.collections[DISCOVERY_JOB_COLLECTION].documents) == 1
    assert detail.status_code == 200
    body = detail.json()
    assert body["category_registry_version"] == CATEGORY_REGISTRY_VERSION
    assert body["reference_status"] == "available"


def test_existing_api_endpoints_still_respond(multicategory_env) -> None:
    with TestClient(app) as client:
        health = client.get("/health")
        batches = client.get("/masterlist/batches")
        openapi = client.get("/openapi.json")

    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    assert batches.status_code == 200
    assert batches.json()["batches"] == []
    paths = openapi.json()["paths"]
    assert "/masterlist/discovery/upload" in paths
    assert "/masterlist/discovery/{discovery_id}/download" in paths


# ---------------------------------------------------------------------------
# Category registry and configurable reference files
# ---------------------------------------------------------------------------


def test_category_registry_is_versioned_and_metadata_is_stored(multicategory_env) -> None:
    mongo, _ = multicategory_env
    job = _run(
        mongo,
        {
            "category": "ServerOEM",
            "rows": [
                {
                    "field_name": "ServerOEM",
                    "raw_value": "ProLiant DL380 Gen11",
                    "Manufacturer": "HPE",
                }
            ],
        },
    )

    assert IMPLEMENTED_CATEGORIES == ("CPUModel", "instanceType", "ServerOEM", "OS")
    assert set(SUPPORTED_CATEGORIES) == {
        "CPUModel",
        "instanceType",
        "ServerOEM",
        "OS",
        "GPU",
    }

    registry = job["category_registry"]
    assert registry["version"] == CATEGORY_REGISTRY_VERSION
    assert registry["categories"]["CPUModel"]["identifier_protection"] == "sku_token"
    assert registry["categories"]["instanceType"]["identity"] == (
        "CloudProvider + instanceType"
    )
    assert registry["categories"]["OS"]["identifier_protection"] == "exact_version"
    assert registry["categories"]["GPU"]["implemented"] is False

    reference = job["reference"]
    assert reference["registry_version"] == CATEGORY_REGISTRY_VERSION
    assert reference["source"] == "configured_masterlist_reference"
    assert reference["status"] == "available"
    assert reference["approval_status"] == "approval_not_verified"
    assert reference["categories"]["instanceType"]["alias_count"] == 1
    assert set(reference["categories"]) == {
        "CPUModel",
        "instanceType",
        "ServerOEM",
        "OS",
    }
    assert reference["categories"]["ServerOEM"]["status"] == "available"


def test_category_specific_reference_files_are_configurable(
    monkeypatch, tmp_path: Path
) -> None:
    combined = tmp_path / "MasterList_v3.xlsx"
    combined.write_bytes(_workbook_bytes(REFERENCE_SHEETS))
    cpu_reference = tmp_path / "MasterList_v3_CPUModel.xlsx"
    cpu_reference.write_bytes(
        _workbook_bytes(
            {
                "CPUModel": [
                    ["CPUModel", "Family", "Model", "CPUManufacturer"],
                    ["9654", "Genoa", "AMD EPYC 9654", "AMD"],
                ]
            }
        )
    )
    os_reference = tmp_path / "OS_data.xlsx"
    os_reference.write_bytes(
        _workbook_bytes(
            {
                "Operating Systems": [
                    ["OperatingSystem", "Version"],
                    ["Rocky Linux", "9.4"],
                ]
            }
        )
    )
    mongo = FakeMongoClient()
    _install_settings(
        monkeypatch,
        mongo,
        masterlist_path=str(combined),
        masterlist_reference_files=json.dumps(
            {"cpumodel": str(cpu_reference), "os": str(os_reference)}
        ),
    )

    cpu_job = _run(
        mongo,
        {
            "category": "CPUModel",
            "rows": [{"field_name": "CPUModel", "raw_value": "9654"}],
        },
    )
    assert cpu_job["reference"]["source_files"] == ["MasterList_v3_CPUModel.xlsx"]
    assert cpu_job["results"][0]["classification"] == "EXACT_MATCH"

    mongo.databases.clear()
    mongo.database_names.clear()
    os_job = _run(
        mongo,
        {
            "category": "OS",
            "rows": [{"field_name": "OS", "raw_value": "Rocky Linux 9.4"}],
        },
    )
    assert os_job["reference"]["source_files"] == ["OS_data.xlsx"]
    assert os_job["results"][0]["classification"] == "EXACT_MATCH"

    mongo.databases.clear()
    mongo.database_names.clear()
    instance_job = _run(
        mongo,
        {
            "category": "instanceType",
            "rows": [
                {
                    "field_name": "instanceType",
                    "raw_value": "m7a.4xlarge",
                    "CloudProvider": "AWS",
                }
            ],
        },
    )
    assert instance_job["reference"]["source_files"] == ["MasterList_v3.xlsx"]


# ---------------------------------------------------------------------------
# Synthetic analyst-export dataset shipped with the repository
# ---------------------------------------------------------------------------

EXPECTED_DATASET_COUNTS = {
    "cpu_model_export.json": {
        "EXACT_MATCH": 3,
        "NORMALIZED_MATCH": 1,
        "POSSIBLE_ALIAS": 1,
        "POSSIBLE_NEW_ENTRY": 1,
        "JUNK_OR_PLACEHOLDER": 1,
        "UNRESOLVED": 1,
    },
    "instance_type_export.json": {
        "EXACT_MATCH": 3,
        "NORMALIZED_MATCH": 1,
        "POSSIBLE_NEW_ENTRY": 1,
        "UNRESOLVED": 1,
    },
    "server_oem_export.json": {
        "EXACT_MATCH": 3,
        "POSSIBLE_ALIAS": 1,
        "JUNK_OR_PLACEHOLDER": 1,
        "UNRESOLVED": 1,
    },
    "os_export.json": {
        "EXACT_MATCH": 2,
        "NORMALIZED_MATCH": 2,
        "POSSIBLE_NEW_ENTRY": 3,
        "UNRESOLVED": 2,
    },
}


def test_synthetic_analyst_export_dataset_covers_all_categories(multicategory_env) -> None:
    mongo, _ = multicategory_env
    assert SAMPLE_EXPORT_DIR.is_dir()
    for filename, expected in EXPECTED_DATASET_COUNTS.items():
        payload = json.loads((SAMPLE_EXPORT_DIR / filename).read_text(encoding="utf-8"))
        assert payload["synthetic"] is True
        mongo.databases.clear()
        mongo.database_names.clear()
        with TestClient(app) as client:
            response = _upload(
                client,
                filename,
                json.dumps(payload).encode(),
            )
        assert response.status_code == 201, response.text
        job = _job(mongo)
        assert job["category"] == payload["category"]
        assert job["classification_counts"] == expected, filename
        assert all(
            row["original_value"] for row in job["results"]
        )
