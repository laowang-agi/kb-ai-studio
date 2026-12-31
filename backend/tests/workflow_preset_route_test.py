from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routers import workflow


class _FakeOrchestrator:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    @staticmethod
    def _run(*, status: str = "active") -> dict:
        return {
            "run_id": "run-1",
            "user_id": "user-a",
            "name": "background task",
            "preset_name": "source-1",
            "client_request_id": "enqueue-route-0001",
            "preset_snapshot": {"steps": {"step2_tts": {"voice_id": "secret"}}},
            "status": status,
            "items": [
                {
                    "item_id": "item-1",
                    "user_id": "user-a",
                    "project_name": "clone-1",
                }
            ],
        }

    def preflight(
        self,
        user_id: str,
        source_project_name: str,
        client_request_id: str = "",
    ) -> dict:
        self.calls.append(("preflight", user_id, source_project_name, client_request_id))
        return {"ok": True, "errors": [], "warnings": []}

    def create_run(
        self,
        user_id: str,
        *,
        source_project_name: str,
        client_request_id: str,
        name: str = "",
    ) -> dict:
        self.calls.append(("create", user_id, source_project_name, client_request_id))
        result = self._run()
        result["name"] = name
        result["preset_name"] = source_project_name
        result["client_request_id"] = client_request_id
        return result

    def query_runs(self, user_id: str, **filters) -> dict:
        self.calls.append(
            (
                "list",
                user_id,
                str(filters["group"]),
                str(filters["query"]),
                str(filters["page"]),
                str(filters["page_size"]),
            )
        )
        return {
            "runs": [self._run()],
            "total": 1,
            "page": int(filters["page"]),
            "page_size": int(filters["page_size"]),
            "has_more": False,
            "counts": {"active": 1, "paused": 0, "failed": 0, "completed": 0, "cancelled": 0, "history": 0, "all": 1},
        }

    def get_run(self, user_id: str, run_id: str) -> dict:
        self.calls.append(("get", user_id, run_id))
        return self._run()

    def get_item_execution_log(self, user_id: str, run_id: str, item_id: str) -> dict:
        self.calls.append(("execution-log", user_id, run_id, item_id))
        if user_id != "user-a" or run_id != "run-1" or item_id != "item-1":
            raise LookupError("批量条目不存在")
        return {
            "item_id": item_id,
            "run_id": run_id,
            "project_name": "clone-1",
            "status": "failed",
            "current_step": 5,
            "current_phase": "subtitle_render",
            "error_summary": "任务硬超时",
            "recovery_pending": True,
            "excluded_internal_tasks": 1,
            "raw_log": "must not leak",
            "user_id": user_id,
            "tasks": [
                {
                    "task_id": "task-1",
                    "task_type": "subtitle_render",
                    "step_index": 5,
                    "step_key": "step5_subtitle",
                    "phase": "subtitle_render",
                    "status": "completed",
                    "queue_name": "subtitle",
                    "worker_id": "subtitle-1:1",
                    "message": "字幕视频已生成",
                    "created_at": "2026-07-15T01:00:00+00:00",
                    "started_at": "2026-07-15T01:00:01+00:00",
                    "finished_at": "2026-07-15T01:06:38+00:00",
                    "context_json": "must not leak",
                    "payload_json": "must not leak",
                    "error": "must not leak",
                    "events": [
                        {
                            "id": 1,
                            "event": "字幕合成",
                            "message": "正在合成字幕视频 42%",
                            "stage": "字幕合成",
                            "created_at": "2026-07-15T01:05:00+00:00",
                            "progress": 0.42,
                            "detail": "must not leak",
                            "fields_json": "must not leak",
                        }
                    ],
                }
            ],
        }

    def cancel_run(self, user_id: str, run_id: str) -> dict:
        self.calls.append(("cancel", user_id, run_id))
        return self._run(status="cancelled")

    def archive_run(self, user_id: str, run_id: str, *, expected_version: int) -> dict:
        self.calls.append(("archive", user_id, run_id, str(expected_version)))
        result = self._run(status="completed")
        result["archived_at"] = "2026-07-15T00:00:00+00:00"
        return result

    def delete_run_record(self, user_id: str, run_id: str, *, expected_version: int) -> dict:
        self.calls.append(("delete", user_id, run_id, str(expected_version)))
        return {"run_id": run_id, "deleted": True}


def _client(monkeypatch) -> tuple[TestClient, _FakeOrchestrator]:
    orchestrator = _FakeOrchestrator()
    monkeypatch.setattr(workflow, "get_current_user_id", lambda _request: "user-a")
    monkeypatch.setattr(workflow, "get_workflow_orchestrator", lambda: orchestrator)
    app = FastAPI()
    app.include_router(workflow.router)
    return TestClient(app), orchestrator


def test_product_preset_crud_is_removed(monkeypatch) -> None:
    client, _orchestrator = _client(monkeypatch)

    assert client.get("/workflow-presets").status_code == 404
    assert client.post(
        "/workflow-presets",
        json={"name": "legacy", "source_project_name": "source"},
    ).status_code == 404


def test_preflight_and_create_accept_only_current_source_project(monkeypatch) -> None:
    client, orchestrator = _client(monkeypatch)

    preflight = client.post(
        "/workflows/preflight",
        json={
            "source_project_name": "source-1",
            "client_request_id": "enqueue-route-0001",
        },
    )
    created = client.post(
        "/workflows",
        json={
            "source_project_name": "source-1",
            "client_request_id": "enqueue-route-0001",
        },
    )

    assert preflight.status_code == 200
    assert preflight.json()["item_count"] == 1
    assert created.status_code == 202
    assert created.json()["source_project_name"] == "source-1"
    assert created.json()["items"] == [{"item_id": "item-1", "project_name": "clone-1"}]
    assert "user_id" not in created.json()
    assert "preset_snapshot" not in created.json()
    assert "client_request_id" not in created.json()
    assert orchestrator.calls == [
        ("preflight", "user-a", "source-1", "enqueue-route-0001"),
        ("create", "user-a", "source-1", "enqueue-route-0001"),
    ]


def test_legacy_multi_copy_payload_is_rejected(monkeypatch) -> None:
    client, orchestrator = _client(monkeypatch)

    response = client.post(
        "/workflows",
        json={
            "source_project_name": "source",
            "client_request_id": "enqueue-route-legacy",
            "copies": ["one", "two"],
        },
    )

    assert response.status_code == 422
    assert orchestrator.calls == []


def test_create_requires_a_valid_client_request_id(monkeypatch) -> None:
    client, orchestrator = _client(monkeypatch)

    missing = client.post("/workflows", json={"source_project_name": "source"})
    invalid = client.post(
        "/workflows",
        json={"source_project_name": "source", "client_request_id": "bad key"},
    )

    assert missing.status_code == 422
    assert invalid.status_code == 422
    assert orchestrator.calls == []


def test_public_run_endpoints_expose_source_without_frozen_snapshot_or_user_id(
    monkeypatch,
) -> None:
    client, orchestrator = _client(monkeypatch)

    responses = [
        client.get("/workflows"),
        client.get("/workflows/run-1"),
        client.post("/workflows/run-1/cancel"),
    ]

    assert [response.status_code for response in responses] == [200, 200, 200]
    payloads = [responses[0].json()["runs"][0], responses[1].json(), responses[2].json()]
    for payload in payloads:
        assert payload["source_project_name"] == "source-1"
        assert "preset_snapshot" not in payload
        assert "user_id" not in payload
        assert "client_request_id" not in payload
        assert payload["items"] == [{"item_id": "item-1", "project_name": "clone-1"}]

    assert payloads[2]["status"] == "cancelled"
    assert orchestrator.calls == [
        ("list", "user-a", "all", "", "1", "20"),
        ("get", "user-a", "run-1"),
        ("cancel", "user-a", "run-1"),
    ]


def test_execution_log_contract_is_scoped_and_does_not_expose_internal_payloads(
    monkeypatch,
) -> None:
    client, orchestrator = _client(monkeypatch)

    response = client.get("/workflows/run-1/items/item-1/execution-log")

    assert response.status_code == 200
    body = response.json()
    assert body["excluded_internal_tasks"] == 1
    assert body["recovery_pending"] is True
    assert "user_id" not in body
    assert "raw_log" not in body
    assert [task["task_id"] for task in body["tasks"]] == ["task-1"]
    task = body["tasks"][0]
    assert "context_json" not in task
    assert "payload_json" not in task
    assert "error" not in task
    assert [event["id"] for event in task["events"]] == [1]
    assert "detail" not in task["events"][0]
    assert "fields_json" not in task["events"][0]
    assert orchestrator.calls == [
        ("execution-log", "user-a", "run-1", "item-1"),
    ]

    monkeypatch.setattr(workflow, "get_current_user_id", lambda _request: "user-b")
    forbidden = client.get("/workflows/run-1/items/item-1/execution-log")
    assert forbidden.status_code == 404
    assert orchestrator.calls[-1] == (
        "execution-log",
        "user-b",
        "run-1",
        "item-1",
    )


def test_task_center_query_and_terminal_record_actions_forward_versions(monkeypatch) -> None:
    client, orchestrator = _client(monkeypatch)

    listed = client.get(
        "/workflows",
        params={"group": "failed", "query": "needle", "page": 2, "page_size": 5},
    )
    archived = client.post("/workflows/run-1/archive", json={"expected_version": 7})
    deleted = client.post("/workflows/run-1/delete-record", json={"expected_version": 8})

    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["page"] == 2
    assert listed.json()["page_size"] == 5
    assert "counts" in listed.json()
    assert archived.status_code == 200
    assert archived.json()["archived_at"]
    assert deleted.status_code == 200
    assert deleted.json() == {"run_id": "run-1", "deleted": True}
    assert orchestrator.calls == [
        ("list", "user-a", "failed", "needle", "2", "5"),
        ("archive", "user-a", "run-1", "7"),
        ("delete", "user-a", "run-1", "8"),
    ]
