from __future__ import annotations

import copy
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.main import app
from backend.app.masterlist_upload_store import (
    UPLOAD_ENTRIES_COLLECTION,
    UPLOAD_BATCH_COLLECTION,
)
from backend.app.proposal_service import PROPOSAL_COLLECTION
from backend.app.review_service import (
    DECISION_COLLECTION,
    ReviewError,
    decide_proposal,
    get_proposal_history,
    reopen_proposal_with_revision,
    sync_review_groups,
)
from backend.app.source_fetch_service import SNAPSHOT_COLLECTION
from tests.review_fakes import (
    ALLOWED,
    PROPOSED_CHANGE_FIELDS,
    analyze_via_api,
    memory_client,
    proposals_by_field,
    seed_full_dataset,
)


def decision_body(
    *,
    action: str = "APPROVE",
    reviewer_id: str = "sme_001",
    reason: str | None = "Verified against official AMD source",
    expected_proposal_version: int = 1,
    request_id: str = "request-1",
) -> dict:
    return {
        "action": action,
        "reviewer_id": reviewer_id,
        "reason": reason,
        "expected_proposal_version": expected_proposal_version,
        "request_id": request_id,
    }


def test_approve_proposal_updates_state_and_appends_decision(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_full_dataset(database, fields=PROPOSED_CHANGE_FIELDS)
    analyze = analyze_via_api()
    assert analyze.status_code == 200
    proposal = proposals_by_field(database)["core_count"]
    original_snapshot = copy.deepcopy(proposal)
    entry_before = copy.deepcopy(
        database[UPLOAD_ENTRIES_COLLECTION].documents
    )
    snapshots_before = copy.deepcopy(database[SNAPSHOT_COLLECTION].documents)

    body = decision_body(
        action="APPROVE",
        request_id="req-approve-1",
    )
    with TestClient(app) as api:
        response = api.post(
            f"/masterlist/proposals/{proposal['proposal_id']}/decision",
            json=body,
        )
        history = api.get(
            f"/masterlist/proposals/{proposal['proposal_id']}/history"
        )
        batch_decisions = api.get("/masterlist/batches/batch-1/decisions")
        proposals_after = api.get("/masterlist/batches/batch-1/proposals")

    assert response.status_code == 200
    payload = response.json()
    assert payload["review_status"] == "approved"
    assert payload["reviewed_by"] == "sme_001"
    assert payload["reviewed_at"] is not None
    assert payload["proposal_version"] == 1
    assert payload["latest_decision_id"] == payload["decision"]["decision_id"]
    assert payload["idempotent"] is False
    decision = payload["decision"]
    assert decision["action"] == "APPROVE"
    assert decision["reviewer_id"] == "sme_001"
    assert decision["reason"] == "Verified against official AMD source"
    assert decision["previous_status"] == "pending"
    assert decision["new_status"] == "approved"
    assert decision["proposal_id"] == proposal["proposal_id"]
    assert decision["proposal_version"] == 1
    assert decision["batch_id"] == "batch-1"
    assert decision["evidence_reference"] == proposal["evidence_reference"]
    assert decision["snapshot_id"] == proposal["snapshot_id"]
    assert decision["request_id"] == "req-approve-1"
    assert decision["decision_version"] == 1
    assert decision["decided_at"] is not None

    stored = next(
        item
        for item in database[PROPOSAL_COLLECTION].documents
        if item["proposal_id"] == proposal["proposal_id"]
    )
    assert stored["review_status"] == "approved"
    assert stored["reviewed_by"] == "sme_001"
    assert stored["latest_decision_id"] == decision["decision_id"]
    assert stored["updated_at"] == stored["reviewed_at"]
    for key in (
        "original_value",
        "proposed_value",
        "evidence",
        "evidence_reference",
        "snapshot_id",
        "source_url",
        "parser_version",
        "uploaded_entry_id",
        "batch_id",
        "product_key",
    ):
        assert stored[key] == original_snapshot[key]

    assert database[UPLOAD_ENTRIES_COLLECTION].documents == entry_before
    assert database[SNAPSHOT_COLLECTION].documents == snapshots_before
    assert set(memory_client.database_names) == {"masterlist_automation_poc"}

    assert history.status_code == 200
    history_payload = history.json()
    assert history_payload["proposal_id"] == proposal["proposal_id"]
    assert history_payload["review_status"] == "approved"
    assert history_payload["total"] == 1
    assert history_payload["decisions"] == [decision]

    assert batch_decisions.status_code == 200
    decisions_payload = batch_decisions.json()
    assert decisions_payload["batch_id"] == "batch-1"
    assert decisions_payload["total"] == 1
    assert decisions_payload["decisions"] == [decision]

    assert proposals_after.status_code == 200
    updated_list = next(
        item
        for item in proposals_after.json()["proposals"]
        if item["proposal_id"] == proposal["proposal_id"]
    )
    assert updated_list["review_status"] == "approved"
    assert updated_list["proposal_version"] == 1
    assert updated_list["latest_decision_id"] == decision["decision_id"]


def test_reject_proposal_requires_reason_and_is_terminal(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_full_dataset(database)
    assert analyze_via_api().status_code == 200
    proposal = proposals_by_field(database)["tdp"]

    with TestClient(app) as api:
        missing_reason = api.post(
            f"/masterlist/proposals/{proposal['proposal_id']}/decision",
            json=decision_body(action="REJECT", reason=None, request_id="r1"),
        )
        blank_reason = api.post(
            f"/masterlist/proposals/{proposal['proposal_id']}/decision",
            json=decision_body(action="REJECT", reason="   ", request_id="r2"),
        )
        rejected = api.post(
            f"/masterlist/proposals/{proposal['proposal_id']}/decision",
            json=decision_body(
                action="REJECT",
                reason="Value conflicts with the source page",
                request_id="r3",
            ),
        )
        second_attempt = api.post(
            f"/masterlist/proposals/{proposal['proposal_id']}/decision",
            json=decision_body(
                action="APPROVE",
                reason="Second opinion",
                request_id="r4",
            ),
        )

    assert missing_reason.status_code == 422
    assert blank_reason.status_code == 422
    assert rejected.status_code == 200
    assert rejected.json()["review_status"] == "rejected"
    assert rejected.json()["decision"]["new_status"] == "rejected"
    assert rejected.json()["decision"]["reason"] == "Value conflicts with the source page"
    assert second_attempt.status_code == 409
    assert len(database[DECISION_COLLECTION].documents) == 1
    assert len(database[DECISION_COLLECTION].documents[0]["reason"]) > 0


def test_request_changes_then_revision_reopens_pending_and_keeps_history(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_full_dataset(database, fields=PROPOSED_CHANGE_FIELDS)
    assert analyze_via_api().status_code == 200
    proposal = proposals_by_field(database)["core_count"]
    proposal_id = proposal["proposal_id"]

    with TestClient(app) as api:
        requested = api.post(
            f"/masterlist/proposals/{proposal_id}/decision",
            json=decision_body(
                action="REQUEST_CHANGES",
                reason="Please attach an updated source snapshot",
                request_id="req-changes-1",
            ),
        )
        blocked_approval = api.post(
            f"/masterlist/proposals/{proposal_id}/decision",
            json=decision_body(
                action="APPROVE",
                request_id="req-blocked-1",
            ),
        )

    assert requested.status_code == 200
    assert requested.json()["review_status"] == "needs_changes"
    assert blocked_approval.status_code == 409
    assert len(database[DECISION_COLLECTION].documents) == 1
    first_decision = copy.deepcopy(
        {
            key: value
            for key, value in database[DECISION_COLLECTION].documents[0].items()
            if key != "_id"
        }
    )

    revised = reopen_proposal_with_revision(
        database,
        proposal_id,
        expected_proposal_version=1,
    )
    assert revised["review_status"] == "pending"
    assert revised["proposal_version"] == 2
    assert revised["reviewed_at"] is None
    assert revised["reviewed_by"] is None

    with TestClient(app) as api:
        approved = api.post(
            f"/masterlist/proposals/{proposal_id}/decision",
            json=decision_body(
                action="APPROVE",
                expected_proposal_version=2,
                request_id="req-approve-2",
                reason="Revised proposal verified",
            ),
        )
        history = api.get(f"/masterlist/proposals/{proposal_id}/history")

    assert approved.status_code == 200
    assert approved.json()["review_status"] == "approved"
    assert approved.json()["proposal_version"] == 2
    assert approved.json()["decision"]["proposal_version"] == 2
    assert approved.json()["decision"]["decision_version"] == 2
    assert history.status_code == 200
    decisions = history.json()["decisions"]
    assert len(decisions) == 2
    first_decision_json = {
        **first_decision,
        "decided_at": first_decision["decided_at"]
        .isoformat()
        .replace("+00:00", "Z"),
    }
    assert decisions[0] == first_decision_json
    assert decisions[0]["action"] == "REQUEST_CHANGES"
    assert decisions[0]["proposal_version"] == 1
    assert decisions[0]["new_status"] == "needs_changes"
    assert decisions[1]["action"] == "APPROVE"
    assert decisions[1]["proposal_version"] == 2
    assert decisions[1]["new_status"] == "approved"
    assert decisions[0]["decided_at"] <= decisions[1]["decided_at"]


def test_invalid_transitions_missing_records_and_version_conflicts(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_full_dataset(database)
    assert analyze_via_api().status_code == 200
    proposal = proposals_by_field(database)["tdp"]
    proposal_id = proposal["proposal_id"]

    with TestClient(app) as api:
        missing = api.post(
            "/masterlist/proposals/missing/decision",
            json=decision_body(),
        )
        wrong_version = api.post(
            f"/masterlist/proposals/{proposal_id}/decision",
            json=decision_body(expected_proposal_version=2, request_id="v1"),
        )
        approved = api.post(
            f"/masterlist/proposals/{proposal_id}/decision",
            json=decision_body(request_id="v2"),
        )
        after_terminal = api.post(
            f"/masterlist/proposals/{proposal_id}/decision",
            json=decision_body(
                action="REQUEST_CHANGES",
                reason="Reversal attempt",
                request_id="v3",
            ),
        )
        missing_history = api.get("/masterlist/proposals/missing/history")
        missing_batch_decisions = api.get(
            "/masterlist/batches/missing/decisions"
        )

    assert missing.status_code == 404
    assert wrong_version.status_code == 409
    assert approved.status_code == 200
    assert after_terminal.status_code == 409
    assert missing_history.status_code == 404
    assert missing_batch_decisions.status_code == 404
    assert len(database[DECISION_COLLECTION].documents) == 1


def test_duplicate_request_id_is_idempotent_and_prevents_reuse_conflicts(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_full_dataset(database)
    assert analyze_via_api().status_code == 200
    proposals = proposals_by_field(database)
    proposal = proposals["core_count"]
    other = proposals["thread_count"]
    body = decision_body(request_id="idem-1")

    with TestClient(app) as api:
        first = api.post(
            f"/masterlist/proposals/{proposal['proposal_id']}/decision",
            json=body,
        )
        retry = api.post(
            f"/masterlist/proposals/{proposal['proposal_id']}/decision",
            json=body,
        )
        different_action = api.post(
            f"/masterlist/proposals/{proposal['proposal_id']}/decision",
            json=decision_body(action="REJECT", reason="Changed mind", request_id="idem-1"),
        )
        different_proposal = api.post(
            f"/masterlist/proposals/{other['proposal_id']}/decision",
            json=body,
        )

    assert first.status_code == 200
    assert first.json()["idempotent"] is False
    assert retry.status_code == 200
    assert retry.json()["idempotent"] is True
    assert retry.json()["decision"]["decision_id"] == first.json()["decision"]["decision_id"]
    assert retry.json()["review_status"] == "approved"
    assert different_action.status_code == 409
    assert different_proposal.status_code == 409
    assert len(database[DECISION_COLLECTION].documents) == 1
    assert (
        next(
            item
            for item in database[PROPOSAL_COLLECTION].documents
            if item["proposal_id"] == other["proposal_id"]
        )["review_status"]
        == "pending"
    )


def test_concurrent_conflicting_decisions_only_one_succeeds(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_full_dataset(database)
    assert analyze_via_api().status_code == 200
    proposal = proposals_by_field(database)["tdp"]
    proposal_id = proposal["proposal_id"]
    database[PROPOSAL_COLLECTION].find_one_barrier = threading.Barrier(2)

    def run_decision(action: str, request_id: str):
        try:
            return decide_proposal(
                database,
                proposal_id,
                action=action,
                reviewer_id="sme_001",
                reason="Concurrent decision",
                expected_proposal_version=1,
                request_id=request_id,
            )
        except ReviewError as exc:
            return exc

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(
                executor.map(
                    lambda args: run_decision(*args),
                    [("APPROVE", "concurrent-1"), ("REJECT", "concurrent-2")],
                )
            )
    finally:
        database[PROPOSAL_COLLECTION].find_one_barrier = None

    successes = [item for item in results if isinstance(item, dict)]
    conflicts = [item for item in results if isinstance(item, ReviewError)]
    assert len(successes) == 1
    assert len(conflicts) == 1
    assert conflicts[0].status_code == 409
    assert len(database[DECISION_COLLECTION].documents) == 1
    stored = next(
        item
        for item in database[PROPOSAL_COLLECTION].documents
        if item["proposal_id"] == proposal_id
    )
    assert stored["review_status"] == successes[0]["review_status"]
    assert stored["latest_decision_id"] == successes[0]["decision"]["decision_id"]


def test_decision_storage_failures_leave_no_partial_state(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_full_dataset(database)
    assert analyze_via_api().status_code == 200
    proposal = proposals_by_field(database)["tdp"]
    proposal_id = proposal["proposal_id"]
    proposals_collection = database[PROPOSAL_COLLECTION]
    decisions_collection = database[DECISION_COLLECTION]

    proposals_collection.update_fail_when = (
        lambda query, update: query.get("proposal_id") == proposal_id
        and (update.get("$set") or {}).get("review_status") == "approved"
    )
    with TestClient(app) as api:
        update_failure = api.post(
            f"/masterlist/proposals/{proposal_id}/decision",
            json=decision_body(request_id="fail-update-1"),
        )
    proposals_collection.update_fail_when = None
    assert update_failure.status_code == 503
    assert len(decisions_collection.documents) == 0

    decisions_collection.fail_inserts = True
    with TestClient(app) as api:
        insert_failure = api.post(
            f"/masterlist/proposals/{proposal_id}/decision",
            json=decision_body(request_id="fail-insert-1"),
        )
    decisions_collection.fail_inserts = False
    assert insert_failure.status_code == 503
    stored = next(
        item
        for item in proposals_collection.documents
        if item["proposal_id"] == proposal_id
    )
    assert stored["review_status"] == "pending"
    assert stored["reviewed_at"] is None
    assert stored["reviewed_by"] is None
    assert stored["latest_decision_id"] is None
    assert stored["updated_at"] == proposal["updated_at"]
    assert len(decisions_collection.documents) == 0

    with TestClient(app) as api:
        retry = api.post(
            f"/masterlist/proposals/{proposal_id}/decision",
            json=decision_body(request_id="fail-insert-1"),
        )
    assert retry.status_code == 200
    assert retry.json()["review_status"] == "approved"
    assert len(decisions_collection.documents) == 1


def test_review_api_validation_pagination_filters_and_local_guard(
    monkeypatch,
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_full_dataset(database)
    assert analyze_via_api().status_code == 200
    proposals = proposals_by_field(database)
    core = proposals["core_count"]
    tdp = proposals["tdp"]

    with TestClient(app) as api:
        bad_action = api.post(
            f"/masterlist/proposals/{core['proposal_id']}/decision",
            json=decision_body(action="MAYBE"),
        )
        blank_reviewer = api.post(
            f"/masterlist/proposals/{core['proposal_id']}/decision",
            json=decision_body(reviewer_id="   "),
        )
        bad_version = api.post(
            f"/masterlist/proposals/{core['proposal_id']}/decision",
            json=decision_body(expected_proposal_version=0),
        )
        approve_one = api.post(
            f"/masterlist/proposals/{core['proposal_id']}/decision",
            json=decision_body(request_id="list-1"),
        )
        reject_two = api.post(
            f"/masterlist/proposals/{tdp['proposal_id']}/decision",
            json=decision_body(
                action="REJECT",
                reason="Source mismatch",
                request_id="list-2",
            ),
        )
        page_one = api.get(
            "/masterlist/batches/batch-1/decisions",
            params={"limit": 1, "offset": 0},
        )
        page_two = api.get(
            "/masterlist/batches/batch-1/decisions",
            params={"limit": 1, "offset": 1},
        )
        only_approve = api.get(
            "/masterlist/batches/batch-1/decisions",
            params={"action": "APPROVE"},
        )
        only_reject = api.get(
            "/masterlist/batches/batch-1/decisions",
            params={"action": "REJECT"},
        )
        bad_filter = api.get(
            "/masterlist/batches/batch-1/decisions",
            params={"action": "INVALID"},
        )
        bad_limit = api.get(
            "/masterlist/batches/batch-1/decisions",
            params={"limit": 0},
        )
        bad_offset = api.get(
            "/masterlist/batches/batch-1/decisions",
            params={"offset": -1},
        )
        groups = api.get("/masterlist/review-groups", params={"batch_id": "batch-1"})
        missing_groups_batch = api.get(
            "/masterlist/review-groups",
            params={"batch_id": "missing"},
        )

    assert bad_action.status_code == 422
    assert blank_reviewer.status_code == 422
    assert bad_version.status_code == 422
    assert approve_one.status_code == 200
    assert reject_two.status_code == 200
    assert page_one.status_code == 200
    assert page_two.status_code == 200
    assert page_one.json()["total"] == 2
    assert len(page_one.json()["decisions"]) == 1
    assert len(page_two.json()["decisions"]) == 1
    assert (
        page_one.json()["decisions"][0]["decision_id"]
        != page_two.json()["decisions"][0]["decision_id"]
    )
    assert only_approve.json()["total"] == 1
    assert only_approve.json()["decisions"][0]["action"] == "APPROVE"
    assert only_reject.json()["total"] == 1
    assert only_reject.json()["decisions"][0]["action"] == "REJECT"
    assert bad_filter.status_code == 422
    assert bad_limit.status_code == 422
    assert bad_offset.status_code == 422
    assert groups.status_code == 200
    assert groups.json()["total"] >= 1
    assert missing_groups_batch.status_code == 404

    assert database[UPLOAD_BATCH_COLLECTION].documents[0]["processing_status"] == "completed"
    assert set(memory_client.database_names) == {"masterlist_automation_poc"}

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
    body = decision_body(request_id="blocked-1")
    with TestClient(app) as api:
        decide = api.post(
            f"/masterlist/proposals/{core['proposal_id']}/decision",
            json=body,
        )
        group_decide = api.post(
            "/masterlist/review-groups/group-1/decision",
            json=body,
        )
        history = api.get(
            f"/masterlist/proposals/{core['proposal_id']}/history"
        )
        groups_local = api.get("/masterlist/review-groups")
        decisions_local = api.get("/masterlist/batches/batch-1/decisions")

    assert decide.status_code == 503
    assert group_decide.status_code == 503
    assert history.status_code == 503
    assert groups_local.status_code == 503
    assert decisions_local.status_code == 503
    assert calls == []


def test_existing_proposal_api_response_includes_review_version_fields(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_full_dataset(database)
    assert analyze_via_api().status_code == 200
    with TestClient(app) as api:
        response = api.get("/masterlist/batches/batch-1/proposals")
    assert response.status_code == 200
    items = response.json()["proposals"]
    assert len(items) == 8
    for item in items:
        assert item["review_status"] == "pending"
        assert item["proposal_version"] == 1
        assert item["reviewed_at"] is None
        assert item["reviewed_by"] is None
        assert item["latest_decision_id"] is None
        assert item["updated_at"] is not None
    assert len(database[DECISION_COLLECTION].documents) == 0
