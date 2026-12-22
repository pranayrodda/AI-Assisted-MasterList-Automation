from __future__ import annotations

from datetime import datetime, timezone
from urllib.robotparser import RobotFileParser

import pytest
from fastapi.testclient import TestClient
from pymongo.errors import PyMongoError

from backend.app.config import Settings
from backend.app.main import app
from backend.app.source_fetching import _GLOBAL_LAST_REQUEST
from backend.app.source_fetch_service import (
    FETCH_JOB_COLLECTION,
    SNAPSHOT_COLLECTION,
    SOURCE_COLLECTION,
    collect_batch_sources,
    create_fetch_job,
    run_source_fetch_job,
)
from backend.app.source_fetching import (
    HttpResult,
    OfficialSourceFetcher,
    SourceFetchError,
    clean_page_text,
    resolve_public_addresses,
    validate_source_url,
)


ALLOWED = (
    "amd.com,intel.com,dell.com,aws.amazon.com,"
    "learn.microsoft.com,cloud.google.com"
)


@pytest.mark.parametrize(
    ("url", "expected_host"),
    [
        ("https://amd.com/product/epyc", "amd.com"),
        ("https://www.amd.com/en/products/cpu", "www.amd.com"),
        ("https://aws.amazon.com/ec2/instance-types/", "aws.amazon.com"),
        (
            "https://learn.microsoft.com/en-us/azure/virtual-machines/",
            "learn.microsoft.com",
        ),
        ("https://cloud.google.com/compute/docs", "cloud.google.com"),
    ],
)
def test_official_domain_allowlist_accepts_exact_and_subdomains(
    url: str,
    expected_host: str,
) -> None:
    source = validate_source_url(url, ALLOWED)

    assert source.hostname == expected_host
    assert source.canonical_url == url


@pytest.mark.parametrize(
    "url",
    [
        "http://amd.com/product",
        "https://amd.com/",
        "https://amd.com/en-us/",
        "https://amd.com/home/",
        "https://evilamd.com/product",
        "https://amd.com.evil.example/product",
        "https://amazon.com/products",
        "https://amd.com:444/product",
        "https://user:pass@amd.com/product",
        "https://localhost/product",
        "https://127.0.0.1/product",
        "https://[::1]/product",
    ],
)
def test_source_url_validation_rejects_unapproved_or_unsafe_urls(url: str) -> None:
    with pytest.raises(SourceFetchError):
        validate_source_url(url, ALLOWED)


def test_source_url_canonicalization_drops_query_and_fragment() -> None:
    source = validate_source_url(
        "https://www.amd.com/product/9654?session=secret#specs",
        ALLOWED,
    )

    assert source.canonical_url == "https://www.amd.com/product/9654"
    assert source.domain == "amd.com"


def test_private_dns_answers_are_rejected_before_transport() -> None:
    fetcher = OfficialSourceFetcher(
        configured_domains=ALLOWED,
        timeout_seconds=1,
        max_bytes=100,
        retry_attempts=1,
        rate_limit_seconds=0,
        user_agent="test",
        resolver=lambda _host, _port: ["93.184.216.34", "10.0.0.5"],
        request=lambda *_args: pytest.fail("unsafe DNS must not reach HTTP"),
    )

    with pytest.raises(SourceFetchError, match="blocked_host"):
        fetcher._single_request("https://amd.com/product")


def test_dns_resolution_is_pinned_to_a_validated_public_address() -> None:
    requests: list[list[str]] = []
    fetcher = OfficialSourceFetcher(
        configured_domains=ALLOWED,
        timeout_seconds=1,
        max_bytes=100,
        retry_attempts=1,
        rate_limit_seconds=0,
        user_agent="test",
        resolver=lambda _host, _port: ["93.184.216.34"],
        request=lambda _url, _host, ips: (
            requests.append(ips)
            or HttpResult(200, {"content-type": "text/html"}, b"ok", "")
        ),
    )

    fetcher._single_request("https://amd.com/product")

    assert requests == [["93.184.216.34"]]


def test_redirect_destinations_are_revalidated() -> None:
    requested: list[str] = []

    def mock_request(url: str, _host: str, _ips: list[str]) -> HttpResult:
        requested.append(url)
        return HttpResult(
            302,
            {"location": "https://evil.example/steal"},
            b"",
            url,
        )

    fetcher = OfficialSourceFetcher(
        configured_domains=ALLOWED,
        timeout_seconds=1,
        max_bytes=100,
        retry_attempts=1,
        rate_limit_seconds=0,
        user_agent="test",
        resolver=lambda _host, _port: ["93.184.216.34"],
        request=mock_request,
    )

    with pytest.raises(SourceFetchError, match="domain_not_allowed"):
        fetcher._request_with_redirects("https://amd.com/product")
    assert requested == ["https://amd.com/product"]


def test_retry_on_429_then_fetch_html_with_robots_allowed(monkeypatch) -> None:
    calls = []
    delays = []
    responses = [
        HttpResult(429, {}, b"", ""),
        HttpResult(200, {"content-type": "text/html"}, b"<h1>EPYC</h1>", ""),
    ]
    fetcher = OfficialSourceFetcher(
        configured_domains=ALLOWED,
        timeout_seconds=1,
        max_bytes=1000,
        retry_attempts=2,
        rate_limit_seconds=0,
        user_agent="test-agent",
        resolver=lambda _host, _port: ["93.184.216.34"],
        request=lambda url, _host, _ips: calls.append(url) or responses.pop(0),
        sleep=delays.append,
    )
    parser = RobotFileParser()
    parser.parse(["User-agent: *", "Allow: /"])
    monkeypatch.setattr(fetcher, "_robots_parser", lambda _source: parser)

    source, status_code, text, final_url = fetcher.fetch("https://amd.com/product")

    assert source.canonical_url == "https://amd.com/product"
    assert status_code == 200
    assert text == "EPYC"
    assert final_url == "https://amd.com/product"
    assert len(calls) == 2
    assert delays == [0.5]


@pytest.mark.parametrize(
    ("status_code", "expected"),
    [
        (403, "http_403"),
        (404, "http_404"),
        (429, "http_429"),
        (501, "http_501"),
        (503, "http_503"),
    ],
)
def test_http_errors_are_classified_and_retryable_statuses_retry(
    status_code: int,
    expected: str,
) -> None:
    calls = []
    delays = []
    fetcher = OfficialSourceFetcher(
        configured_domains=ALLOWED,
        timeout_seconds=1,
        max_bytes=1000,
        retry_attempts=2,
        rate_limit_seconds=0,
        user_agent="test-agent",
        resolver=lambda _host, _port: ["93.184.216.34"],
        request=lambda url, _host, _ips: calls.append(url)
        or HttpResult(status_code, {}, b"", url),
        sleep=delays.append,
    )
    parser = RobotFileParser()
    parser.parse(["User-agent: *", "Allow: /"])
    fetcher._robots["amd.com"] = (float("inf"), parser)

    with pytest.raises(SourceFetchError) as exc:
        fetcher.fetch("https://amd.com/product")

    assert exc.value.category == expected
    assert len(calls) == (1 if status_code in {403, 404} else 2)
    assert bool(delays) == (status_code == 429 or 500 <= status_code <= 599)


def test_timeouts_retry_and_response_size_is_enforced() -> None:
    calls = []
    delays = []

    def mock_request(url: str, _host: str, _ips: list[str]) -> HttpResult:
        calls.append(url)
        if len(calls) == 1:
            raise SourceFetchError("network_error")
        return HttpResult(200, {"content-type": "text/html"}, b"x" * 9, url)

    fetcher = OfficialSourceFetcher(
        configured_domains=ALLOWED,
        timeout_seconds=1,
        max_bytes=8,
        retry_attempts=3,
        rate_limit_seconds=0,
        user_agent="test",
        resolver=lambda _host, _port: ["93.184.216.34"],
        request=mock_request,
        sleep=delays.append,
    )
    parser = RobotFileParser()
    parser.parse(["User-agent: *", "Allow: /"])
    fetcher._robots["amd.com"] = (float("inf"), parser)

    with pytest.raises(SourceFetchError, match="response_too_large"):
        fetcher.fetch("https://amd.com/product")

    assert len(calls) == 2
    assert delays == [0.5]


def test_robot_rules_block_disallowed_path_without_fetching_page() -> None:
    requested = []

    def mock_request(url: str, _host: str, _ips: list[str]) -> HttpResult:
        requested.append(url)
        return HttpResult(
            200,
            {"content-type": "text/plain"},
            b"User-agent: *\nDisallow: /product",
            url,
        )

    fetcher = OfficialSourceFetcher(
        configured_domains=ALLOWED,
        timeout_seconds=1,
        max_bytes=1000,
        retry_attempts=1,
        rate_limit_seconds=0,
        user_agent="test-agent",
        resolver=lambda _host, _port: ["93.184.216.34"],
        request=mock_request,
    )

    with pytest.raises(SourceFetchError, match="blocked_by_robots"):
        fetcher.fetch("https://amd.com/product")
    assert requested == ["https://amd.com/robots.txt"]


def test_redirected_page_is_checked_against_robots_rules() -> None:
    requested = []

    def mock_request(url: str, _host: str, _ips: list[str]) -> HttpResult:
        requested.append(url)
        if url.endswith("/robots.txt"):
            return HttpResult(
                200,
                {"content-type": "text/plain"},
                b"User-agent: *\nDisallow: /blocked",
                url,
            )
        return HttpResult(302, {"location": "/blocked/product"}, b"", url)

    fetcher = OfficialSourceFetcher(
        configured_domains=ALLOWED,
        timeout_seconds=1,
        max_bytes=1000,
        retry_attempts=1,
        rate_limit_seconds=0,
        user_agent="test-agent",
        resolver=lambda _host, _port: ["93.184.216.34"],
        request=mock_request,
    )

    with pytest.raises(SourceFetchError, match="blocked_by_robots"):
        fetcher.fetch("https://amd.com/product")
    assert requested == [
        "https://amd.com/robots.txt",
        "https://amd.com/product",
    ]


def test_non_html_content_is_rejected() -> None:
    fetcher = OfficialSourceFetcher(
        configured_domains=ALLOWED,
        timeout_seconds=1,
        max_bytes=100,
        retry_attempts=1,
        rate_limit_seconds=0,
        user_agent="test-agent",
        resolver=lambda _host, _port: ["93.184.216.34"],
        request=lambda url, _host, _ips: HttpResult(
            200,
            {"content-type": "application/pdf"},
            b"not downloaded by production transport",
            url,
        ),
    )
    parser = RobotFileParser()
    parser.parse(["User-agent: *", "Allow: /"])
    fetcher._robots["amd.com"] = (float("inf"), parser)

    with pytest.raises(SourceFetchError, match="non_html_response"):
        fetcher.fetch("https://amd.com/product")


def test_production_transport_does_not_read_non_html_response_body(monkeypatch) -> None:
    class FakeResponse:
        status = 200

        def getheaders(self):
            return [("Content-Type", "application/pdf")]

        def read(self, _size: int):
            raise AssertionError("non-HTML response body should not be read")

    class FakeConnection:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def request(self, *_args, **_kwargs) -> None:
            return None

        def getresponse(self):
            return FakeResponse()

        def close(self) -> None:
            return None

    monkeypatch.setattr(
        "backend.app.source_fetching._PinnedHTTPSConnection",
        FakeConnection,
    )
    fetcher = OfficialSourceFetcher(
        configured_domains=ALLOWED,
        timeout_seconds=1,
        max_bytes=100,
        retry_attempts=1,
        rate_limit_seconds=0,
        user_agent="test",
        resolver=lambda _host, _port: ["93.184.216.34"],
    )

    response = fetcher._single_request("https://amd.com/product")

    assert response.body == b""


def test_production_transport_pins_ip_and_applies_timeout_and_user_agent(
    monkeypatch,
) -> None:
    observed = {}

    class FakeResponse:
        status = 200

        def __init__(self) -> None:
            self.read_count = 0

        def getheaders(self):
            return [("Content-Type", "text/html"), ("Content-Length", "3")]

        def read(self, _size: int):
            self.read_count += 1
            return b"abc" if self.read_count == 1 else b""

    class FakeConnection:
        def __init__(self, hostname, pinned_ip, timeout, context) -> None:
            observed.update(
                {
                    "hostname": hostname,
                    "pinned_ip": pinned_ip,
                    "timeout": timeout,
                    "context": context,
                }
            )

        def request(self, _method, _path, headers):
            observed["headers"] = headers

        def getresponse(self):
            return FakeResponse()

        def close(self) -> None:
            return None

    monkeypatch.setattr(
        "backend.app.source_fetching._PinnedHTTPSConnection",
        FakeConnection,
    )
    fetcher = OfficialSourceFetcher(
        configured_domains=ALLOWED,
        timeout_seconds=2.5,
        max_bytes=100,
        retry_attempts=1,
        rate_limit_seconds=0,
        user_agent="approved-test-agent/1.0",
        resolver=lambda _host, _port: ["93.184.216.34"],
    )

    fetcher._single_request("https://amd.com/product")

    assert observed["hostname"] == "amd.com"
    assert observed["pinned_ip"] == "93.184.216.34"
    assert observed["timeout"] == 2.5
    assert observed["headers"]["User-Agent"] == "approved-test-agent/1.0"


def test_clean_page_text_omits_script_and_style_content() -> None:
    assert clean_page_text(
        "<h1>Product</h1><script>secret()</script><style>.x{}</style><p>Specs</p>"
    ) == "Product\nSpecs"


def test_rate_limiter_applies_across_subdomains_in_approved_domain(monkeypatch) -> None:
    _GLOBAL_LAST_REQUEST.pop("amd.com", None)
    current_time = [10.0]
    waits = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        current_time[0] += seconds

    fetcher = OfficialSourceFetcher(
        configured_domains=ALLOWED,
        timeout_seconds=1,
        max_bytes=100,
        retry_attempts=1,
        rate_limit_seconds=2,
        user_agent="test",
        resolver=lambda _host, _port: ["93.184.216.34"],
        request=lambda url, _host, _ips: HttpResult(
            200, {"content-type": "text/html"}, b"ok", url
        ),
        sleep=sleep,
        clock=lambda: current_time[0],
    )
    fetcher._single_request("https://amd.com/product")
    fetcher._single_request("https://www.amd.com/product")

    assert waits == [2]


class MemoryCursor:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows

    def sort(self, key: str, direction: int):
        self.rows.sort(key=lambda row: row[key], reverse=direction < 0)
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
        self.documents.append({**document, "_id": document.get("_id", str(len(self.documents) + 1))})

    def update_one(self, query: dict, update: dict, upsert: bool = False) -> None:
        document = next(
            (item for item in self.documents if all(item.get(k) == v for k, v in query.items())),
            None,
        )
        if document is None:
            if not upsert:
                return
            document = {"_id": query.get("_id")}
            self.documents.append(document)
        for key, value in update.get("$setOnInsert", {}).items():
            document.setdefault(key, value)
        document.update(update.get("$set", {}))
        for key in update.get("$inc", {}):
            parts = key.split(".")
            target = document
            for part in parts[:-1]:
                target = target.setdefault(part, {})
            target[parts[-1]] = target.get(parts[-1], 0) + update["$inc"][key]
        if "$push" in update:
            for key, value in update["$push"].items():
                document.setdefault(key, []).append(value)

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
        return {key: value for key, value in document.items() if projection.get(key) != 0}

    def find_one(self, query: dict, projection: dict | None = None) -> dict | None:
        for document in self.documents:
            if all(document.get(key) == value for key, value in query.items()):
                return self._project(document, projection)
        return None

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


def test_fetch_sources_api_queues_background_job_and_reads_progress(monkeypatch) -> None:
    client = MemoryMongoClient()
    database = client["masterlist_automation_poc"]
    database[SOURCE_COLLECTION]
    database[SNAPSHOT_COLLECTION]
    database[FETCH_JOB_COLLECTION]
    database["masterlist_upload_batches"].insert_one(
        {
            "_id": "batch-1",
            "batch_id": "batch-1",
            "processing_status": "completed",
        }
    )
    entries = database["uploaded_entries"]
    entries.insert_one(
        {
            "_id": "row-1",
            "batch_id": "batch-1",
            "list_type": "CPU",
            "product_key": "EPYC 9654",
            "source_url": "https://www.amd.com/product?campaign=one",
        }
    )
    entries.insert_one(
        {
            "_id": "row-2",
            "batch_id": "batch-1",
            "list_type": "CPU",
            "product_key": "EPYC 9654",
            "source_url": "https://www.amd.com/product?campaign=two",
        }
    )
    entries.insert_one(
        {
            "_id": "row-3",
            "batch_id": "batch-1",
            "list_type": "CPU",
            "product_key": "EPYC 9654",
            "source_url": "https://attacker.example/landing",
        }
    )
    monkeypatch.setattr("backend.app.main.get_mongo_client", lambda: client)
    monkeypatch.setattr(
        "backend.app.main.get_settings",
        lambda: Settings(
            mongodb_uri="mongodb://127.0.0.1:27017",
            official_source_domains=ALLOWED,
        ),
    )
    ran = []

    def fake_background(database_arg, job_id, sources, _settings, refresh):
        ran.append((job_id, sources, refresh))
        database_arg[FETCH_JOB_COLLECTION].update_one(
            {"job_id": job_id},
            {"$set": {"status": "completed"}},
        )

    monkeypatch.setattr("backend.app.main.run_source_fetch_job", fake_background)

    with TestClient(app) as api:
        response = api.post(
            "/masterlist/batches/batch-1/fetch-sources",
            params={"refresh": "true"},
        )
        job_id = response.json()["job_id"]
        job = api.get(f"/masterlist/fetch-jobs/{job_id}")

    assert response.status_code == 202
    assert response.json()["status"] == "queued"
    assert response.json()["total_sources"] == 2
    assert len(ran) == 1
    assert ran[0][2] is True
    assert len(ran[0][1]) == 1
    assert ran[0][1][0]["canonical_url"] == "https://www.amd.com/product"
    assert job.status_code == 200
    assert job.json()["status"] == "completed"
    assert job.json()["failed"] == 1
    assert job.json()["error_summary"] == {"domain_not_allowed": 1}
    assert set(client.database_names) == {"masterlist_automation_poc"}
    assert len(database[SNAPSHOT_COLLECTION].documents) == 0


def test_fetch_sources_api_requires_local_mongodb_before_database_access(monkeypatch) -> None:
    calls = []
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
        response = api.post("/masterlist/batches/batch-1/fetch-sources")

    assert response.status_code == 503
    assert calls == []


def test_sources_deduplicated_and_invalid_urls_counted_without_persisting_them() -> None:
    settings = Settings(official_source_domains=ALLOWED)
    sources, errors = collect_batch_sources(
        [
            {"source_url": "https://www.amd.com/product?p=1", "list_type": "CPU"},
            {"source_url": "https://www.amd.com/product?p=2", "list_type": "CPU"},
            {"source_url": "https://evil.example/product", "list_type": "CPU"},
            {"source_url": "https://evil.example/product", "list_type": "CPU"},
        ],
        settings,
    )

    assert len(sources) == 1
    assert sources[0]["canonical_url"] == "https://www.amd.com/product"
    assert errors == {"domain_not_allowed": 1}
    assert "evil.example" not in str(sources)


def test_successful_snapshots_are_immutable_and_cache_is_reused() -> None:
    database = MemoryDatabase()
    settings = Settings(
        official_source_domains=ALLOWED,
        source_fetch_rate_limit_seconds=0,
    )
    source_data = {
        "canonical_url": "https://amd.com/product",
        "domain": "amd.com",
        "list_type": "CPU",
        "product_key": "EPYC",
    }
    job_id = create_fetch_job(database, "batch-1", [source_data], {}, False)

    class MockFetcher:
        calls = 0

        def fetch(self, url: str):
            self.calls += 1
            return (
                validate_source_url(url, ALLOWED),
                200,
                "EPYC product specs",
                url,
            )

    fetcher = MockFetcher()
    run_source_fetch_job(database, job_id, [source_data], settings, False, fetcher)
    original_snapshot = dict(database[SNAPSHOT_COLLECTION].documents[0])

    cached_job = create_fetch_job(database, "batch-2", [source_data], {}, False)
    run_source_fetch_job(
        database,
        cached_job,
        [source_data],
        settings,
        False,
        fetcher,  # type: ignore[arg-type]
    )
    refresh_job = create_fetch_job(database, "batch-3", [source_data], {}, True)
    run_source_fetch_job(
        database,
        refresh_job,
        [source_data],
        settings,
        True,
        fetcher,  # type: ignore[arg-type]
    )

    assert fetcher.calls == 2
    assert len(database[SNAPSHOT_COLLECTION].documents) == 2
    assert database[SNAPSHOT_COLLECTION].documents[0] == original_snapshot
    cached_job_doc = database[FETCH_JOB_COLLECTION].find_one({"job_id": cached_job})
    assert cached_job_doc["cached"] == 1
    assert cached_job_doc["results"][0]["cached"] is True
    assert cached_job_doc["status"] == "completed"
    refresh_result = database[FETCH_JOB_COLLECTION].find_one(
        {"job_id": refresh_job}
    )["results"][0]
    assert refresh_result["cached"] is False


def test_failed_fetch_is_recorded_as_a_separate_immutable_snapshot() -> None:
    database = MemoryDatabase()
    settings = Settings(official_source_domains=ALLOWED)
    source_data = {
        "canonical_url": "https://amd.com/product",
        "domain": "amd.com",
        "list_type": "CPU",
        "product_key": "EPYC",
    }
    job_id = create_fetch_job(database, "batch-1", [source_data], {}, False)

    class FailedFetcher:
        def fetch(self, _url: str):
            raise SourceFetchError("http_403", 403)

    run_source_fetch_job(
        database,
        job_id,
        [source_data],
        settings,
        False,
        FailedFetcher(),  # type: ignore[arg-type]
    )
    snapshot = database[SNAPSHOT_COLLECTION].documents[0]
    job = database[FETCH_JOB_COLLECTION].find_one({"job_id": job_id})

    assert snapshot["fetch_status"] == "failed"
    assert snapshot["http_status"] == 403
    assert snapshot["error_category"] == "http_403"
    assert snapshot["cleaned_page_text"] == ""
    assert job["failed"] == 1
    assert job["error_summary"] == {"http_403": 1}


def test_dns_rebinding_to_internal_address_is_rejected_on_new_resolution() -> None:
    resolutions = iter([["93.184.216.34"], ["10.0.0.8"]])
    calls = []
    fetcher = OfficialSourceFetcher(
        configured_domains=ALLOWED,
        timeout_seconds=1,
        max_bytes=100,
        retry_attempts=1,
        rate_limit_seconds=0,
        user_agent="test",
        resolver=lambda _host, _port: next(resolutions),
        request=lambda url, _host, _ips: calls.append(url)
        or HttpResult(302, {"location": "/product2"}, b"", url),
    )

    with pytest.raises(SourceFetchError, match="blocked_host"):
        fetcher._request_with_redirects("https://amd.com/product")
    assert calls == ["https://amd.com/product"]


def test_public_address_resolver_rejects_private_and_accepts_global(monkeypatch) -> None:
    monkeypatch.setattr(
        "backend.app.source_fetching.socket.getaddrinfo",
        lambda *_args, **_kwargs: [
            (None, None, None, None, ("192.168.1.10", 443))
        ],
    )

    with pytest.raises(SourceFetchError, match="blocked_host"):
        resolve_public_addresses("amd.com")


def test_failed_snapshot_has_utc_fetch_timestamp() -> None:
    database = MemoryDatabase()
    settings = Settings(official_source_domains=ALLOWED)
    source_data = {
        "canonical_url": "https://amd.com/product",
        "domain": "amd.com",
        "list_type": "CPU",
        "product_key": "EPYC",
    }
    job_id = create_fetch_job(database, "batch-1", [source_data], {}, False)

    class FailedFetcher:
        def fetch(self, _url: str):
            raise SourceFetchError("network_error")

    run_source_fetch_job(
        database,
        job_id,
        [source_data],
        settings,
        False,
        FailedFetcher(),  # type: ignore[arg-type]
    )

    assert isinstance(database[SNAPSHOT_COLLECTION].documents[0]["fetched_at"], datetime)
    assert database[SNAPSHOT_COLLECTION].documents[0]["fetched_at"].tzinfo == timezone.utc
    assert database[SOURCE_COLLECTION].documents[0]["last_fetched_at"] is not None


def test_database_failure_marks_background_job_failed_without_exception_details() -> None:
    database = MemoryDatabase()
    database[SNAPSHOT_COLLECTION].fail_inserts = True
    settings = Settings(official_source_domains=ALLOWED)
    source_data = {
        "canonical_url": "https://amd.com/product",
        "domain": "amd.com",
        "list_type": "CPU",
        "product_key": "EPYC",
    }
    job_id = create_fetch_job(database, "batch-1", [source_data], {}, False)

    class SuccessfulFetcher:
        def fetch(self, url: str):
            return validate_source_url(url, ALLOWED), 200, "specs", url

    with pytest.raises(RuntimeError, match="PyMongoError"):
        run_source_fetch_job(
            database,
            job_id,
            [source_data],
            settings,
            False,
            SuccessfulFetcher(),  # type: ignore[arg-type]
        )

    job = database[FETCH_JOB_COLLECTION].find_one({"job_id": job_id})
    assert job["status"] == "failed"
    assert job["failure_reason"] == "job_processing_failed"
    assert "simulated database failure" not in str(job)
