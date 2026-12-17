from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.main import app
from backend.app.masterlist_analyzer import (
    _classify,
    _extract_path_values,
    _reference_index,
    generate_gap_report,
    normalize_value,
)


class ReadOnlyCollection:
    def __init__(self, documents: list[dict[str, Any]]) -> None:
        self.documents = documents
        self.find_calls: list[tuple[dict[str, Any], dict[str, int]]] = []

    def find(
        self,
        query: dict[str, Any],
        projection: dict[str, int],
    ) -> list[dict[str, Any]]:
        self.find_calls.append((query, projection))
        return self.documents


class ReadOnlyDatabase:
    def __init__(self, collection: ReadOnlyCollection) -> None:
        self.collection = collection
        self.selected_collection: str | None = None

    def __getitem__(self, collection: str) -> ReadOnlyCollection:
        self.selected_collection = collection
        return self.collection


def test_normalizes_case_whitespace_and_safe_separators() -> None:
    assert normalize_value("  EPYC__  9\u2011900  ") == "epyc 9 900"


def test_classifies_exact_normalized_ambiguous_and_unmatched_values() -> None:
    references = _reference_index(["EPYC 9000", "Xeon Platinum"])
    assert _classify("EPYC 9000", references) == (
        "EXACT_MATCH",
        "EPYC 9000",
    )
    assert _classify(" ePyC_9000 ", references) == (
        "NORMALIZED_MATCH",
        "EPYC 9000",
    )
    assert _classify(
        "Xeon Platinum",
        _reference_index(["Xeon Platinum", "Xeon-Platinum"]),
    ) == ("EXACT_MATCH", "Xeon Platinum")
    ambiguous = _reference_index(["EPYC 9000", "EPYC-9000"])
    assert _classify("ePyC_9000", ambiguous) == ("AMBIGUOUS", None)
    assert _classify("Unknown CPU", references) == ("UNMATCHED", None)


def test_pending_reference_does_not_fabricate_matches() -> None:
    assert _classify("EPYC 9000", None) == ("PENDING", None)


def test_extracts_values_through_nested_array_paths() -> None:
    document = {
        "platform_profile": {
            "Chassis": [
                {"Systems": [{"Processor": {"Model": "EPYC 9000"}}]},
                {"Systems": [{"Processor": {"Model": "EPYC 9000"}}]},
            ]
        }
    }

    assert _extract_path_values(
        document,
        "platform_profile.Chassis.Systems.Processor.Model",
    ) == ["EPYC 9000", "EPYC 9000"]


def test_report_counts_frequencies_missing_null_and_pending_values(
    tmp_path: Path,
) -> None:
    collection = ReadOnlyCollection(
        [
            {"benchmark_name": "HPL"},
            {"benchmark_name": "HPL"},
            {"benchmark_name": "hpl"},
            {"benchmark_name": None},
            {},
        ]
    )
    database = ReadOnlyDatabase(collection)

    report = generate_gap_report(
        database,
        "benchmark_executions",
        "benchmark_name",
        masterlist_path=tmp_path / "not-present.xlsx",
    )

    assert database.selected_collection == "benchmark_executions"
    assert collection.find_calls == [({}, {"benchmark_name": 1})]
    assert report["reference_status"] == "pending"
    assert report["reference_approval_status"] == "pending"
    assert report["document_count"] == 5
    assert report["missing_count"] == 1
    assert report["null_count"] == 1
    assert report["distinct_value_count"] == 2
    assert [row["frequency"] for row in report["values"]] == [2, 1]
    assert {row["match_status"] for row in report["values"]} == {"PENDING"}


def test_nested_field_report_counts_array_values_and_sorts_by_frequency(
    tmp_path: Path,
) -> None:
    collection = ReadOnlyCollection(
        [
            {
                "platform_profile": {
                    "Chassis": [
                        {"Systems": [{"Processor": {"Model": "EPYC 9000"}}]},
                        {"Systems": [{"Processor": {"Model": "EPYC 9000"}}]},
                    ]
                }
            },
            {
                "platform_profile": {
                    "Chassis": [
                        {"Systems": [{"Processor": {"Model": "Xeon 8"}}]}
                    ]
                }
            },
        ]
    )
    report = generate_gap_report(
        ReadOnlyDatabase(collection),
        "platform_profiles",
        "platform_profile.Chassis.Systems.Processor.Model",
        masterlist_path=tmp_path / "not-present.xlsx",
    )

    assert [(row["original_value"], row["frequency"]) for row in report["values"]] == [
        ("EPYC 9000", 2),
        ("Xeon 8", 1),
    ]


def test_unmatched_values_are_sorted_by_frequency(
    monkeypatch,
    tmp_path: Path,
) -> None:
    workbook = tmp_path / "masterlist.xlsx"
    workbook.touch()
    monkeypatch.setattr(
        "backend.app.masterlist_analyzer.load_masterlist",
        lambda _: type(
            "Reference",
            (),
            {"benchmark_names": {"hpl": {"HPL"}}},
        )(),
    )
    collection = ReadOnlyCollection(
        [
            {"benchmark_name": "Z-unknown"},
            {"benchmark_name": "Z-unknown"},
            {"benchmark_name": "A-unknown"},
        ]
    )

    report = generate_gap_report(
        ReadOnlyDatabase(collection),
        "benchmark_executions",
        "benchmark_name",
        masterlist_path=workbook,
    )

    assert [
        (row["original_value"], row["frequency"], row["match_status"])
        for row in report["values"]
    ] == [
        ("Z-unknown", 2, "UNMATCHED"),
        ("A-unknown", 1, "UNMATCHED"),
    ]


def test_api_validates_allowlist_and_limit_before_database_access(
    monkeypatch,
) -> None:
    def unexpected_database_access():
        raise AssertionError("database must not be accessed for invalid requests")

    monkeypatch.setattr(
        "backend.app.main.get_mongo_client",
        unexpected_database_access,
    )
    with TestClient(app) as client:
        invalid_field = client.get(
            "/masterlist/gaps",
            params={"collection": "processor_catalog", "field_path": "metadata"},
        )
        invalid_limit = client.get(
            "/masterlist/gaps",
            params={
                "collection": "benchmark_executions",
                "field_path": "benchmark_name",
                "limit": 1001,
            },
        )
        missing_parameters = client.get("/masterlist/gaps")

    assert invalid_field.status_code == 422
    assert invalid_limit.status_code == 422
    assert missing_parameters.status_code == 422


def test_api_reads_only_local_synthetic_source_and_is_read_only(
    monkeypatch,
    tmp_path: Path,
) -> None:
    collection = ReadOnlyCollection(
        [{"benchmark_name": "HPL"}, {"benchmark_name": "HPL"}]
    )
    database = ReadOnlyDatabase(collection)

    class Client:
        def __getitem__(self, name: str) -> ReadOnlyDatabase:
            assert name == "compute_benchmark_dw_synthetic"
            return database

    monkeypatch.setattr("backend.app.main.get_mongo_client", lambda: Client())
    monkeypatch.setattr(
        "backend.app.main.get_settings",
        lambda: Settings(
            mongodb_uri="mongodb://127.0.0.1:27017",
            mongodb_database="unused",
            mongodb_source_database="compute_benchmark_dw_synthetic",
            mongodb_hygiene_database="unused",
            masterlist_path=str(tmp_path / "missing.xlsx"),
        ),
    )

    with TestClient(app) as client:
        response = client.get(
            "/masterlist/gaps",
            params={
                "collection": "benchmark_executions",
                "field_path": "benchmark_name",
            },
        )

    assert response.status_code == 200
    assert response.json()["values"][0]["frequency"] == 2
    assert response.json()["values"][0]["match_status"] == "PENDING"
    assert collection.find_calls == [({}, {"benchmark_name": 1})]


def test_api_refuses_non_local_mongodb_without_connecting(monkeypatch) -> None:
    database_calls = []
    monkeypatch.setattr(
        "backend.app.main.get_mongo_client",
        lambda: database_calls.append(True),
    )
    monkeypatch.setattr(
        "backend.app.main.get_settings",
        lambda: Settings(
            mongodb_uri="mongodb://db.example.invalid:27017",
            mongodb_database="unused",
            mongodb_source_database="compute_benchmark_dw_synthetic",
            mongodb_hygiene_database="unused",
        ),
    )

    with TestClient(app) as client:
        response = client.get(
            "/masterlist/gaps",
            params={
                "collection": "benchmark_executions",
                "field_path": "benchmark_name",
            },
        )

    assert response.status_code == 503
    assert database_calls == []


def test_api_refuses_non_synthetic_database_before_connecting(monkeypatch) -> None:
    database_calls = []
    monkeypatch.setattr(
        "backend.app.main.get_mongo_client",
        lambda: database_calls.append(True),
    )
    monkeypatch.setattr(
        "backend.app.main.get_settings",
        lambda: Settings(
            mongodb_uri="mongodb://127.0.0.1:27017",
            mongodb_database="unused",
            mongodb_source_database="production",
            mongodb_hygiene_database="unused",
        ),
    )

    with TestClient(app) as client:
        response = client.get(
            "/masterlist/gaps",
            params={
                "collection": "benchmark_executions",
                "field_path": "benchmark_name",
            },
        )

    assert response.status_code == 503
    assert database_calls == []
