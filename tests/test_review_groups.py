from __future__ import annotations

import copy

from fastapi.testclient import TestClient
from pymongo.errors import PyMongoError

from backend.app.main import app
from backend.app.masterlist_upload_store import UPLOAD_ENTRIES_COLLECTION
from backend.app.proposal_service import PROPOSAL_COLLECTION
from backend.app.review_service import (
    DECISION_COLLECTION,
    REVIEW_GROUP_COLLECTION,
)
from tests.review_fakes import (
    AMD_9654_PAGE,
    PROPOSED_CHANGE_FIELDS,
    SOURCE_URL,
    analyze_via_api,
    memory_client,
    proposal_for_entry_field,
    seed_batch,
    seed_entry,
    seed_full_dataset,
    seed_snapshot,
)


SOURCE_URL_P = SOURCE_URL.replace("amd-epyc-9654", "amd-epyc-9654p")
AMD_9654P_PAGE = AMD_9654_PAGE.replace("9654", "9654P")


def seed_two_similar(database) -> None:
    seed_batch(database)
    seed_entry(database, "batch-1", 1, fields=PROPOSED_CHANGE_FIELDS, entry_id="entry-1")
    seed_entry(database, "batch-1", 2, fields=PROPOSED_CHANGE_FIELDS, entry_id="entry-2")
    seed_snapshot(
        database,
        "snapshot-1",
        canonical_url=SOURCE_URL,
        text=AMD_9654_PAGE,
    )


def list_groups(batch_id: str = "batch-1") -> list[dict]:
    with TestClient(app) as api:
        response = api.get(
            "/masterlist/review-groups",
            params={"batch_id": batch_id, "limit": 500},
        )
    assert response.status_code == 200
    return response.json()["groups"]


def group_for_field(groups: list[dict], field_path: str) -> dict:
    matches = [group for group in groups if group["field_path"] == field_path]
    assert len(matches) == 1
    return matches[0]


def group_decision_body(
    *,
    action: str = "APPROVE",
    reviewer_id: str = "sme_group",
    reason: str | None = "Group verified against official AMD source",
    request_id: str = "group-req-1",
    expected_proposal_version: int | None = 1,
) -> dict:
    body = {
        "action": action,
        "reviewer_id": reviewer_id,
        "reason": reason,
        "request_id": request_id,
    }
    if expected_proposal_version is not None:
        body["expected_proposal_version"] = expected_proposal_version
    return body


def test_similar_proposals_group_with_full_evidence_summary(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_two_similar(database)
    analyze = analyze_via_api()
    assert analyze.status_code == 200
    summary = analyze.json()
    assert summary["proposals_created"] == 16
    assert summary["review_groups_total"] == 8
    assert summary["review_groups_created"] == 8

    groups = list_groups()
    assert len(groups) == 8
    for group in groups:
        assert len(group["proposal_ids"]) == 2
        assert group["affected_record_count"] == 2
        assert group["affected_proposal_count"] == 2
        assert group["group_status"] == "pending"
        assert group["review_status"] == "pending"
        assert group["batch_id"] == "batch-1"
        assert group["list_type"] == "CPU"
        assert group["created_at"] is not None
        assert group["group_id"].startswith("rg-")
        summary_payload = group["evidence_summary"]
        assert summary_payload["source_url"] == SOURCE_URL
        assert summary_payload["snapshot_id"] == "snapshot-1"
        assert summary_payload["supporting_text"] in AMD_9654_PAGE
        assert summary_payload["parser_version"] == "amd-cpu-text-v1"
        assert summary_payload["sku_tokens"] == ["9654"]
    group = group_for_field(groups, "core_count")
    assert group["original_value"] == "64"
    assert group["proposed_value"] == "96"
    assert group["comparison_status"] == "PROPOSED_CHANGE"
    assert group["product_key"] == "AMD EPYC 9654"
    assert group["sku_tokens"] == ["9654"]


def test_review_groups_pagination_and_status_filters(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_two_similar(database)
    assert analyze_via_api().status_code == 200

    with TestClient(app) as api:
        page_one = api.get(
            "/masterlist/review-groups",
            params={"batch_id": "batch-1", "limit": 3, "offset": 0},
        )
        page_two = api.get(
            "/masterlist/review-groups",
            params={"batch_id": "batch-1", "limit": 3, "offset": 3},
        )
        pending = api.get(
            "/masterlist/review-groups",
            params={"batch_id": "batch-1", "status": "pending"},
        )
        uppercase_pending = api.get(
            "/masterlist/review-groups",
            params={"batch_id": "batch-1", "status": "PENDING"},
        )
        approved = api.get(
            "/masterlist/review-groups",
            params={"batch_id": "batch-1", "status": "approved"},
        )
        all_batches = api.get("/masterlist/review-groups")
        bad_limit = api.get(
            "/masterlist/review-groups",
            params={"limit": 0},
        )
        bad_offset = api.get(
            "/masterlist/review-groups",
            params={"offset": -1},
        )
        missing_batch = api.get(
            "/masterlist/review-groups",
            params={"batch_id": "missing"},
        )

    assert page_one.status_code == 200
    first = page_one.json()
    second = page_two.json()
    assert first["total"] == 8
    assert first["limit"] == 3
    assert first["offset"] == 0
    assert len(first["groups"]) == 3
    assert len(second["groups"]) == 3
    assert {
        group["group_id"] for group in first["groups"]
    }.isdisjoint({group["group_id"] for group in second["groups"]})
    assert pending.json()["total"] == 8
    assert uppercase_pending.json()["total"] == 8
    assert approved.json()["total"] == 0
    assert all_batches.status_code == 200
    assert all_batches.json()["total"] == 8
    assert bad_limit.status_code == 422
    assert bad_offset.status_code == 422
    assert missing_batch.status_code == 404


def test_different_sku_isolation_and_mixed_group_rejection(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_batch(database)
    seed_entry(
        database,
        "batch-1",
        1,
        fields=PROPOSED_CHANGE_FIELDS,
        entry_id="entry-9654",
        source_url=SOURCE_URL,
    )
    seed_entry(
        database,
        "batch-1",
        2,
        fields={**PROPOSED_CHANGE_FIELDS, "CPUModel": "AMD EPYC 9654P"},
        entry_id="entry-9654p",
        source_url=SOURCE_URL_P,
    )
    seed_snapshot(database, "snapshot-1", canonical_url=SOURCE_URL, text=AMD_9654_PAGE)
    seed_snapshot(
        database,
        "snapshot-2",
        canonical_url=SOURCE_URL_P,
        text=AMD_9654P_PAGE,
    )
    assert analyze_via_api().status_code == 200

    groups = list_groups()
    core_groups = [group for group in groups if group["field_path"] == "core_count"]
    assert len(core_groups) == 2
    assert all(group["affected_record_count"] == 1 for group in core_groups)
    assert {tuple(group["sku_tokens"]) for group in core_groups} == {
        ("9654",),
        ("9654p",),
    }
    assert all(
        group["original_value"] == "64" and group["proposed_value"] == "96"
        for group in core_groups
    )
    group_9654 = next(group for group in core_groups if group["sku_tokens"] == ["9654"])
    group_9654p = next(group for group in core_groups if group["sku_tokens"] == ["9654p"])

    proposals = database[PROPOSAL_COLLECTION].documents
    proposal_9654 = next(
        item for item in proposals if item["uploaded_entry_id"] == "entry-9654"
        and item["field_path"] == "core_count"
    )
    proposal_9654p = next(
        item for item in proposals if item["uploaded_entry_id"] == "entry-9654p"
        and item["field_path"] == "core_count"
    )
    database[REVIEW_GROUP_COLLECTION].insert_one(
        {
            "group_id": "rg-mixed",
            "batch_id": "batch-1",
            "field_path": "core_count",
            "proposal_ids": sorted(
                [proposal_9654["proposal_id"], proposal_9654p["proposal_id"]]
            ),
            "proposal_versions": {
                proposal_9654["proposal_id"]: 1,
                proposal_9654p["proposal_id"]: 1,
            },
            "affected_record_count": 2,
            "group_status": "pending",
            "group_fingerprint": group_9654.get("group_fingerprint"),
            "created_at": proposal_9654["created_at"],
        }
    )

    with TestClient(app) as api:
        mapped_group = api.post(
            "/masterlist/review-groups/rg-mixed/decision",
            json=group_decision_body(request_id="mixed-1"),
        )
        sku_group = api.post(
            f"/masterlist/review-groups/{group_9654p['group_id']}/decision",
            json=group_decision_body(request_id="sku-group-1"),
        )

    assert mapped_group.status_code == 409
    assert sku_group.status_code == 200
    assert sku_group.json()["group_status"] == "approved"
    decisions = database[DECISION_COLLECTION].documents
    assert len(decisions) == 1
    assert decisions[0]["proposal_id"] == proposal_9654p["proposal_id"]
    assert len(proposal_9654["product_key"]) > 0


def test_group_decision_rejects_tampered_membership(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_two_similar(database)
    assert analyze_via_api().status_code == 200
    group = group_for_field(list_groups(), "core_count")
    stored_group = next(
        item
        for item in database[REVIEW_GROUP_COLLECTION].documents
        if item["group_id"] == group["group_id"]
    )
    stored_group["proposal_ids"] = stored_group["proposal_ids"][:1]

    with TestClient(app) as api:
        response = api.post(
            f"/masterlist/review-groups/{group['group_id']}/decision",
            json=group_decision_body(request_id="tampered-membership-1"),
        )

    assert response.status_code == 409
    assert len(database[DECISION_COLLECTION].documents) == 0
    assert all(
        item["review_status"] == "pending"
        for item in database[PROPOSAL_COLLECTION].documents
    )


def test_different_source_evidence_is_not_grouped(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    alternate_url = SOURCE_URL + "-alternate"
    seed_batch(database)
    seed_entry(
        database,
        "batch-1",
        1,
        fields=PROPOSED_CHANGE_FIELDS,
        entry_id="entry-source-1",
        source_url=SOURCE_URL,
    )
    seed_entry(
        database,
        "batch-1",
        2,
        fields=PROPOSED_CHANGE_FIELDS,
        entry_id="entry-source-2",
        source_url=alternate_url,
    )
    seed_snapshot(database, "snapshot-1", canonical_url=SOURCE_URL, text=AMD_9654_PAGE)
    seed_snapshot(
        database,
        "snapshot-2",
        canonical_url=alternate_url,
        text=AMD_9654_PAGE,
    )
    assert analyze_via_api().status_code == 200

    groups = list_groups()
    core_groups = [group for group in groups if group["field_path"] == "core_count"]
    assert len(core_groups) == 2
    assert {group["evidence_summary"]["snapshot_id"] for group in core_groups} == {
        "snapshot-1",
        "snapshot-2",
    }
    assert {group["evidence_summary"]["source_url"] for group in core_groups} == {
        SOURCE_URL,
        alternate_url,
    }
    assert all(group["affected_record_count"] == 1 for group in core_groups)


def test_group_approval_applies_to_all_proposals_with_group_reference(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_two_similar(database)
    assert analyze_via_api().status_code == 200
    entry_snapshot = copy.deepcopy(database[UPLOAD_ENTRIES_COLLECTION].documents)
    group = group_for_field(list_groups(), "core_count")
    group_id = group["group_id"]
    proposal_ids = set(group["proposal_ids"])
    proposals_before = {
        item["proposal_id"]: copy.deepcopy(item)
        for item in database[PROPOSAL_COLLECTION].documents
        if item["proposal_id"] in proposal_ids
    }
    body = group_decision_body(request_id="group-approve-1")

    with TestClient(app) as api:
        response = api.post(
            f"/masterlist/review-groups/{group_id}/decision",
            json=body,
        )
        retry = api.post(
            f"/masterlist/review-groups/{group_id}/decision",
            json=body,
        )
        history_one = api.get(
            f"/masterlist/proposals/{group['proposal_ids'][0]}/history"
        )
        batch_decisions = api.get(
            "/masterlist/batches/batch-1/decisions",
            params={"action": "APPROVE"},
        )
        groups_after = api.get(
            "/masterlist/review-groups",
            params={"batch_id": "batch-1", "status": "approved"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["group_id"] == group_id
    assert payload["group_status"] == "approved"
    assert payload["review_status"] == "approved"
    assert payload["affected_record_count"] == 2
    assert payload["idempotent"] is False
    assert len(payload["decisions"]) == 2
    group_decision_id = payload["decisions"][0]["group_decision_id"]
    assert len({item["decision_id"] for item in payload["decisions"]}) == 2
    assert {item["proposal_id"] for item in payload["decisions"]} == proposal_ids
    for decision in payload["decisions"]:
        assert decision["action"] == "APPROVE"
        assert decision["reviewer_id"] == "sme_group"
        assert decision["reason"] == "Group verified against official AMD source"
        assert decision["previous_status"] == "pending"
        assert decision["new_status"] == "approved"
        assert decision["group_id"] == group_id
        assert decision["group_decision_id"] == group_decision_id
        assert decision["scope"] == "group"
        assert decision["proposal_version"] == 1
        assert decision["decision_version"] == 1
        assert decision["request_id"] == "group-approve-1"
        source_proposal = proposals_before[decision["proposal_id"]]
        assert decision["evidence_reference"] == source_proposal["evidence_reference"]
        assert decision["snapshot_id"] == source_proposal["snapshot_id"]

    assert retry.status_code == 200
    assert retry.json()["idempotent"] is True
    assert retry.json()["group_status"] == "approved"
    assert len(database[DECISION_COLLECTION].documents) == 2

    stored_proposals = {
        item["proposal_id"]: item
        for item in database[PROPOSAL_COLLECTION].documents
        if item["proposal_id"] in proposal_ids
    }
    for proposal_id, before in proposals_before.items():
        after = stored_proposals[proposal_id]
        assert after["review_status"] == "approved"
        assert after["reviewed_by"] == "sme_group"
        assert after["proposal_version"] == 1
        matching_decision = next(
            item
            for item in payload["decisions"]
            if item["proposal_id"] == proposal_id
        )
        assert after["latest_decision_id"] == matching_decision["decision_id"]
        for key in ("original_value", "proposed_value", "evidence"):
            assert after[key] == before[key]

    stored_group = next(
        item
        for item in database[REVIEW_GROUP_COLLECTION].documents
        if item["group_id"] == group_id
    )
    assert stored_group["group_status"] == "approved"
    assert stored_group["latest_group_decision_id"] == group_decision_id
    assert database[UPLOAD_ENTRIES_COLLECTION].documents == entry_snapshot

    assert history_one.status_code == 200
    assert history_one.json()["total"] == 1
    assert history_one.json()["decisions"][0]["group_id"] == group_id
    assert batch_decisions.status_code == 200
    assert batch_decisions.json()["total"] == 2
    assert groups_after.status_code == 200
    assert groups_after.json()["total"] == 1
    assert groups_after.json()["groups"][0]["group_id"] == group_id


def test_group_rejection_and_request_changes_require_reason(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_two_similar(database)
    assert analyze_via_api().status_code == 200
    groups = list_groups()
    tdp_group = group_for_field(groups, "tdp")
    core_group = group_for_field(groups, "core_count")

    with TestClient(app) as api:
        reject_no_reason = api.post(
            f"/masterlist/review-groups/{tdp_group['group_id']}/decision",
            json=group_decision_body(
                action="REJECT",
                reason=None,
                request_id="reject-missing",
            ),
        )
        request_no_reason = api.post(
            f"/masterlist/review-groups/{core_group['group_id']}/decision",
            json=group_decision_body(
                action="REQUEST_CHANGES",
                reason="  ",
                request_id="request-missing",
            ),
        )
        rejected = api.post(
            f"/masterlist/review-groups/{tdp_group['group_id']}/decision",
            json=group_decision_body(
                action="REJECT",
                reason="Evidence text is incomplete",
                request_id="reject-group-1",
            ),
        )
        after_rejection = api.post(
            f"/masterlist/review-groups/{tdp_group['group_id']}/decision",
            json=group_decision_body(
                action="APPROVE",
                request_id="reject-group-2",
            ),
        )
        changes = api.post(
            f"/masterlist/review-groups/{core_group['group_id']}/decision",
            json=group_decision_body(
                action="REQUEST_CHANGES",
                reason="Needs a newer snapshot",
                request_id="changes-group-1",
            ),
        )
        after_changes = api.post(
            f"/masterlist/review-groups/{core_group['group_id']}/decision",
            json=group_decision_body(
                action="APPROVE",
                request_id="changes-group-2",
            ),
        )

    assert reject_no_reason.status_code == 422
    assert request_no_reason.status_code == 422
    assert rejected.status_code == 200
    assert rejected.json()["group_status"] == "rejected"
    assert all(
        item["action"] == "REJECT" and item["new_status"] == "rejected"
        for item in rejected.json()["decisions"]
    )
    assert after_rejection.status_code == 409
    assert changes.status_code == 200
    assert changes.json()["group_status"] == "needs_changes"
    assert all(
        item["action"] == "REQUEST_CHANGES"
        and item["new_status"] == "needs_changes"
        for item in changes.json()["decisions"]
    )
    assert after_changes.status_code == 409
    assert len(database[DECISION_COLLECTION].documents) == 4


def test_group_decision_rejects_partially_reviewed_group(memory_client) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_two_similar(database)
    assert analyze_via_api().status_code == 200
    group = group_for_field(list_groups(), "core_count")
    proposal_one = proposal_for_entry_field(database, "entry-1", "core_count")
    proposal_two = proposal_for_entry_field(database, "entry-2", "core_count")

    with TestClient(app) as api:
        individual = api.post(
            f"/masterlist/proposals/{proposal_one['proposal_id']}/decision",
            json={
                "action": "APPROVE",
                "reviewer_id": "sme_001",
                "reason": "Approved individually",
                "expected_proposal_version": 1,
                "request_id": "individual-1",
            },
        )
        group_decision = api.post(
            f"/masterlist/review-groups/{group['group_id']}/decision",
            json=group_decision_body(request_id="group-after-individual"),
        )

    assert individual.status_code == 200
    assert group_decision.status_code == 409
    stored = {
        item["proposal_id"]: item
        for item in database[PROPOSAL_COLLECTION].documents
    }
    assert stored[proposal_one["proposal_id"]]["review_status"] == "approved"
    assert stored[proposal_two["proposal_id"]]["review_status"] == "pending"
    assert len(database[DECISION_COLLECTION].documents) == 1


def test_partial_group_failure_rolls_back_and_never_reports_success(
    memory_client,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_two_similar(database)
    assert analyze_via_api().status_code == 200
    entry_snapshot = copy.deepcopy(database[UPLOAD_ENTRIES_COLLECTION].documents)
    group = group_for_field(list_groups(), "core_count")
    group_id = group["group_id"]
    proposals_collection = database[PROPOSAL_COLLECTION]
    decisions_collection = database[DECISION_COLLECTION]
    update_calls = {"approved_updates": 0}

    def fail_second_approved_update(query, update) -> bool:
        set_values = update.get("$set") or {}
        if set_values.get("review_status") == "approved":
            update_calls["approved_updates"] += 1
            return update_calls["approved_updates"] == 2
        return False

    proposals_collection.update_fail_when = fail_second_approved_update
    body = group_decision_body(request_id="group-partial-1")
    with TestClient(app) as api:
        failed = api.post(
            f"/masterlist/review-groups/{group_id}/decision",
            json=body,
        )
    proposals_collection.update_fail_when = None

    assert failed.status_code == 503
    assert len(decisions_collection.documents) == 0
    stored_proposals = {
        item["proposal_id"]: item
        for item in proposals_collection.documents
        if item["proposal_id"] in set(group["proposal_ids"])
    }
    for proposal in stored_proposals.values():
        assert proposal["review_status"] == "pending"
        assert proposal["reviewed_at"] is None
        assert proposal["reviewed_by"] is None
        assert proposal["latest_decision_id"] is None
    stored_group = next(
        item
        for item in database[REVIEW_GROUP_COLLECTION].documents
        if item["group_id"] == group_id
    )
    assert stored_group["group_status"] == "pending"
    assert "latest_group_decision_id" not in stored_group
    assert database[UPLOAD_ENTRIES_COLLECTION].documents == entry_snapshot

    with TestClient(app) as api:
        retry = api.post(
            f"/masterlist/review-groups/{group_id}/decision",
            json=body,
        )
    assert retry.status_code == 200
    assert retry.json()["group_status"] == "approved"
    assert len(decisions_collection.documents) == 2
    assert all(
        item["review_status"] == "approved"
        for item in proposals_collection.documents
        if item["proposal_id"] in set(group["proposal_ids"])
    )


def test_partial_group_decision_insert_failure_removes_inserted_decisions(
    memory_client,
    monkeypatch,
) -> None:
    database = memory_client["masterlist_automation_poc"]
    seed_two_similar(database)
    assert analyze_via_api().status_code == 200
    group = group_for_field(list_groups(), "core_count")
    group_id = group["group_id"]
    proposals_collection = database[PROPOSAL_COLLECTION]
    decisions_collection = database[DECISION_COLLECTION]
    original_insert = decisions_collection.insert_one
    insert_calls = {"count": 0}

    def fail_second_insert(document, session=None):
        insert_calls["count"] += 1
        if insert_calls["count"] == 2:
            raise PyMongoError("simulated decision insert failure")
        return original_insert(document, session=session)

    monkeypatch.setattr(decisions_collection, "insert_one", fail_second_insert)
    body = group_decision_body(request_id="group-partial-insert")
    with TestClient(app) as api:
        failed = api.post(
            f"/masterlist/review-groups/{group_id}/decision",
            json=body,
        )

    assert failed.status_code == 503
    assert insert_calls["count"] == 2
    assert decisions_collection.documents == []
    stored_proposals = {
        item["proposal_id"]: item
        for item in proposals_collection.documents
        if item["proposal_id"] in set(group["proposal_ids"])
    }
    for proposal in stored_proposals.values():
        assert proposal["review_status"] == "pending"
        assert proposal["reviewed_at"] is None
        assert proposal["reviewed_by"] is None
        assert proposal["latest_decision_id"] is None
    stored_group = next(
        item
        for item in database[REVIEW_GROUP_COLLECTION].documents
        if item["group_id"] == group_id
    )
    assert stored_group["group_status"] == "pending"
    assert "latest_group_decision_id" not in stored_group

    monkeypatch.setattr(decisions_collection, "insert_one", original_insert)
    with TestClient(app) as api:
        retry = api.post(
            f"/masterlist/review-groups/{group_id}/decision",
            json=body,
        )
    assert retry.status_code == 200
    assert retry.json()["group_status"] == "approved"
    assert len(decisions_collection.documents) == 2
