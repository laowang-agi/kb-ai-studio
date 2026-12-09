"""Smoke test for server-style multi-user and multi-worker concurrency.

This test uses a temporary SQLite database. It verifies:
- auth-required HTTP flow with admin, activation codes, and two users
- same project name isolation between users
- disabling a user revokes the old session without affecting another user
- multiple worker processes can claim and execute queued tasks without duplicates
- task lists and task events remain user-scoped
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"


def configure_temp_environment() -> Path:
    root = Path(tempfile.mkdtemp(prefix="kb-ai-concurrency-smoke-"))
    os.environ["APP_DATA_DIR"] = str(root)
    os.environ["APP_DB_PATH"] = str(root / "app.db")
    os.environ["APP_AUTH_REQUIRED"] = "true"
    os.environ["APP_ADMIN_USERNAME"] = "admin"
    os.environ["APP_ADMIN_PASSWORD"] = "adminpass123"
    os.environ["APP_TASK_EXECUTION_MODE"] = "queue"
    os.environ["APP_TASK_RESET_INCOMPLETE_ON_START"] = "false"
    os.environ["APP_TASK_MAX_ATTEMPTS"] = "1"
    os.environ["APP_SQLITE_BUSY_TIMEOUT_MS"] = "30000"
    os.environ["PROJECT_CLEANUP_ENABLED"] = "false"
    return root


def ensure_backend_on_path() -> None:
    backend = str(BACKEND_ROOT)
    if backend not in sys.path:
        sys.path.insert(0, backend)


def run_schema_multiuser_smoke() -> None:
    from app.core.local_db import get_connection, init_local_db

    init_local_db()
    user_scoped_tables = {
        "benchmark_libraries",
        "style_templates",
        "subtitle_templates",
        "subtitle_presets",
        "cover_templates",
        "general_settings_configs",
        "rewrite_templates",
        "title_templates",
        "forbidden_word_templates",
        "forbidden_word_dictionary",
        "topic_templates",
        "projects",
        "project_steps",
        "project_files",
        "async_tasks",
        "async_task_events",
        "publish_accounts",
        "material_libraries",
        "material_assets",
        "video_assets",
        "voice_library_entries",
        "emotion_reference_entries",
        "bgm_library_entries",
        "digital_human_entries",
        "digital_human_temp_uploads",
        "video_group_entries",
        "video_group_temp_uploads",
    }
    with get_connection() as conn:
        for table_name in sorted(user_scoped_tables):
            columns = {str(row["name"]) for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}
            assert "user_id" in columns, f"{table_name} missing user_id: {columns}"

        publish_indexes = {
            str(row["name"])
            for row in conn.execute("PRAGMA index_list(publish_accounts)").fetchall()
        }
        assert "idx_publish_accounts_user_platform_name" in publish_indexes, publish_indexes


def run_http_multiuser_smoke() -> tuple[str, str]:
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        assert client.get("/api/tasks").status_code == 401
        for protected_path in (
            "/project-summary",
            "/translate/target-languages",
            "/forbidden-word/templates",
        ):
            response = client.get(protected_path)
            assert response.status_code == 401, (protected_path, response.status_code, response.text)

        def _auth_headers_from_response(resp) -> dict[str, str]:
            body = resp.json() if resp.content else {}
            token = (body.get("token") if isinstance(body, dict) else None) or resp.cookies.get("kb_auth_token") or client.cookies.get("kb_auth_token")
            assert token, f"Missing auth token: {resp.status_code} {resp.text}"
            client.cookies.clear()
            return {"Authorization": f"Bearer {token}"}

        def _accept_legal_if_needed(headers: dict[str, str]) -> None:
            st = client.get("/api/auth/legal/status", headers=headers)
            assert st.status_code == 200, st.text
            docs = st.json().get("documents") or []
            if docs:
                acc = client.post(
                    "/api/auth/legal/accept",
                    headers={**headers, "X-Request-Id": f"smoke_{int(time.time() * 1000)}"},
                    json={
                        "agreements": [
                            {
                                "document_id": d["document_id"],
                                "document_key": d["document_key"],
                                "version": d["version"],
                                "content_sha256": d["content_sha256"],
                            }
                            for d in docs
                        ]
                    },
                )
                assert acc.status_code == 200, acc.text

        admin_login = client.post("/api/auth/login", json={"username": "admin", "password": "adminpass123"})
        assert admin_login.status_code == 200, admin_login.text
        admin_headers = _auth_headers_from_response(admin_login)
        _accept_legal_if_needed(admin_headers)

        code_res = client.post(
            "/api/admin/activation-codes",
            json={"count": 2, "label": "smoke", "valid_days": 30},
            headers=admin_headers,
        )
        assert code_res.status_code == 200, code_res.text
        raw_codes = code_res.json().get("codes") or code_res.json().get("items") or []
        codes = [item["code"] if isinstance(item, dict) else str(item) for item in raw_codes]

        pub_legal = client.get("/api/auth/legal/status").json()
        cur_legal_ver = str(pub_legal.get("current_version") or "kb-ai-legal-v1")

        alice_reg = client.post(
            "/api/auth/register",
            json={
                "username": "alice",
                "password": "secret123",
                "activation_code": codes[0],
                "legal_agreement_accepted": True,
                "legal_agreement_version": cur_legal_ver,
            },
            headers={"User-Agent": "AliceSmoke"},
        )
        assert alice_reg.status_code in {200, 201}, alice_reg.text
        alice_headers = _auth_headers_from_response(alice_reg)
        _accept_legal_if_needed(alice_headers)

        bob_reg = client.post(
            "/api/auth/register",
            json={
                "username": "bob",
                "password": "secret123",
                "activation_code": codes[1],
                "legal_agreement_accepted": True,
                "legal_agreement_version": cur_legal_ver,
            },
            headers={"User-Agent": "BobSmoke"},
        )
        assert bob_reg.status_code in {200, 201}, bob_reg.text
        bob_headers = _auth_headers_from_response(bob_reg)
        _accept_legal_if_needed(bob_headers)

        assert client.post("/project", json={"name": "same-project"}, headers=alice_headers).status_code == 200
        assert client.post("/project", json={"name": "same-project"}, headers=bob_headers).status_code == 200
        assert (
            client.put(
                "/project/same-project/step",
                json={"step_key": "step1_copywriting", "updates": {"text": "alice text"}},
                headers=alice_headers,
            ).status_code
            == 200
        )
        assert (
            client.put(
                "/project/same-project/step",
                json={"step_key": "step1_copywriting", "updates": {"text": "bob text"}},
                headers=bob_headers,
            ).status_code
            == 200
        )
        assert client.get("/project/same-project", headers=alice_headers).json()["steps"]["step1_copywriting"]["text"] == "alice text"
        assert client.get("/project/same-project", headers=bob_headers).json()["steps"]["step1_copywriting"]["text"] == "bob text"
        run_business_crud_isolation_smoke(client, alice_headers, bob_headers)

        users = client.get("/api/admin/users", headers=admin_headers).json()
        alice_user = next(item for item in users if item["username"] == "alice")
        bob_user = next(item for item in users if item["username"] == "bob")
        assert client.patch(f"/api/admin/users/{alice_user['id']}", json={"status": "disabled"}, headers=admin_headers).status_code == 200
        assert client.get("/api/tasks", headers=alice_headers).status_code == 401
        assert client.get("/api/tasks", headers=bob_headers).status_code == 200
        return str(alice_user["id"]), str(bob_user["id"])


def run_business_crud_isolation_smoke(client, alice_headers: dict[str, str], bob_headers: dict[str, str]) -> None:
    for base_path in ("/rewrite/templates", "/title/templates", "/topic/templates"):
        assert client.post(base_path, json={"name": "shared", "content": "alice content"}, headers=alice_headers).status_code == 200
        assert client.post(base_path, json={"name": "shared", "content": "bob content"}, headers=bob_headers).status_code == 200
        alice_template = client.get(f"{base_path}/shared", headers=alice_headers)
        bob_template = client.get(f"{base_path}/shared", headers=bob_headers)
        assert alice_template.status_code == 200, alice_template.text
        assert bob_template.status_code == 200, bob_template.text
        assert alice_template.json()["content"] == "alice content"
        assert bob_template.json()["content"] == "bob content"

    alice_settings = client.get("/api/general-settings", headers=alice_headers)
    bob_settings = client.get("/api/general-settings", headers=bob_headers)
    assert alice_settings.status_code == 200, alice_settings.text
    assert bob_settings.status_code == 200, bob_settings.text
    for response, brand, headers in (
        (alice_settings, "Alice Brand", alice_headers),
        (bob_settings, "Bob Brand", bob_headers),
    ):
        payload = response.json()
        update_payload = {
            "product_brand": brand,
            "text_platform": payload["text_platform"],
            "text_configs": payload["text_configs"],
            "vision_platform": payload["vision_platform"],
            "vision_configs": payload["vision_configs"],
        }
        saved = client.post("/api/general-settings", json=update_payload, headers=headers)
        assert saved.status_code == 200, saved.text
        assert saved.json()["product_brand"] == brand

    assert client.get("/api/general-settings", headers=alice_headers).json()["product_brand"] == "Alice Brand"
    assert client.get("/api/general-settings", headers=bob_headers).json()["product_brand"] == "Bob Brand"

    for headers in (alice_headers, bob_headers):
        created = client.post("/materials/libraries", json={"name": "shared-library"}, headers=headers)
        assert created.status_code == 200, created.text
        assert created.json()["success"] is True
        libraries = client.get("/materials/libraries", headers=headers)
        assert libraries.status_code == 200, libraries.text
        names = {
            item["name"] if isinstance(item, dict) else str(item)
            for item in libraries.json()["libraries"]
        }
        assert "shared-library" in names


def register_smoke_task():
    from app.api.task_registry import register_task_handler

    @register_task_handler("smoke_concurrency_task", queue_name="cpu")
    def smoke_concurrency_task(task_id: str, value: int, user_id: str, delay_seconds: float = 0.02) -> dict:
        from app.core.user_context import get_current_user_id

        active_user = get_current_user_id()
        if active_user != user_id:
            raise RuntimeError(f"user context mismatch: expected={user_id} active={active_user}")
        time.sleep(delay_seconds)
        return {"task_id": task_id, "value": value, "user_id": user_id}

    return smoke_concurrency_task


def worker_code() -> str:
    return textwrap.dedent(
        f"""
        import os
        import sys
        import time
        from pathlib import Path

        sys.path.insert(0, {str(BACKEND_ROOT)!r})

        from app.api.task_registry import register_task_handler

        @register_task_handler("smoke_concurrency_task", queue_name="cpu")
        def smoke_concurrency_task(task_id, value, user_id, delay_seconds=0.02):
            from app.core.user_context import get_current_user_id
            active_user = get_current_user_id()
            if active_user != user_id:
                raise RuntimeError(f"user context mismatch: expected={{user_id}} active={{active_user}}")
            time.sleep(delay_seconds)
            return {{"task_id": task_id, "value": value, "user_id": user_id}}

        from app.api.task_manager import TaskManager
        from app.core.local_db import get_connection

        worker_id = os.environ.get("SMOKE_WORKER_ID", "smoke-worker")
        manager = TaskManager(max_workers=1)
        deadline = time.time() + 60
        idle_rounds = 0
        while time.time() < deadline:
            info = manager.claim_next(["cpu"], worker_id=worker_id, lease_seconds=60)
            if info is not None:
                idle_rounds = 0
                manager.execute_claimed(info)
                continue
            with get_connection() as conn:
                remaining = conn.execute(
                    "SELECT COUNT(*) AS count FROM async_tasks WHERE handler_name = 'smoke_concurrency_task' AND status IN ('pending', 'running')"
                ).fetchone()["count"]
            if remaining == 0:
                break
            idle_rounds += 1
            time.sleep(min(0.02 * idle_rounds, 0.2))
        """
    )


def gpu_slot_worker_code() -> str:
    return textwrap.dedent(
        f"""
        import os
        import sys
        import time

        sys.path.insert(0, {str(BACKEND_ROOT)!r})

        from app.core.local_db import get_connection, init_local_db
        from app.services.gpu_resource_manager import gpu_task, gpu_task_context

        init_local_db()
        worker_id = os.environ["SMOKE_GPU_WORKER_ID"]
        task_id = os.environ["SMOKE_GPU_TASK_ID"]
        hold_seconds = float(os.environ.get("SMOKE_GPU_HOLD_SECONDS", "0.35"))

        with get_connection() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS smoke_gpu_intervals ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "worker_id TEXT NOT NULL, "
                "task_id TEXT NOT NULL, "
                "entered_at REAL NOT NULL, "
                "exited_at REAL)"
            )

        with gpu_task_context(task_id, worker_id):
            with gpu_task("lip_sync"):
                entered_at = time.time()
                with get_connection() as conn:
                    cursor = conn.execute(
                        "INSERT INTO smoke_gpu_intervals (worker_id, task_id, entered_at, exited_at) VALUES (?, ?, ?, NULL)",
                        (worker_id, task_id, entered_at),
                    )
                    row_id = cursor.lastrowid
                time.sleep(hold_seconds)
                exited_at = time.time()
                with get_connection() as conn:
                    conn.execute("UPDATE smoke_gpu_intervals SET exited_at = ? WHERE id = ?", (exited_at, row_id))
        """
    )


def run_queue_concurrency_smoke(alice_user_id: str, bob_user_id: str) -> None:
    from app.api.task_manager import TaskManager, TaskStatus
    from app.core.local_db import get_connection, get_data_dir

    from fastapi import HTTPException

    task_fn = register_smoke_task()
    manager = TaskManager(max_workers=2)
    submitted: list[tuple[str, str]] = []
    for index in range(40):
        user_id = alice_user_id if index % 2 == 0 else bob_user_id
        task_id = manager.submit(
            "smoke_concurrency_task",
            task_fn,
            index,
            user_id,
            0.02,
            task_context={
                "user_id": user_id,
                "project_name": f"project-{index}",
                "step_key": "smoke",
                "message": "smoke concurrency",
            },
            pass_task_id=True,
        )
        submitted.append((task_id, user_id))

    # Verify per-user queued task admission cap (429 anti-DoS protection)
    try:
        manager.submit(
            "smoke_concurrency_task",
            task_fn,
            999,
            alice_user_id,
            0.02,
            task_context={"user_id": alice_user_id, "project_name": "overflow", "step_key": "smoke"},
            pass_task_id=True,
        )
        raise AssertionError("Expected HTTPException(429) when exceeding per-user queue admission limit")
    except HTTPException as exc:
        assert exc.status_code == 429, f"Expected 429, got {exc.status_code}: {exc.detail}"

    env = os.environ.copy()
    workers = []
    for index in range(6):
        worker_env = env.copy()
        worker_env["SMOKE_WORKER_ID"] = f"smoke-worker-{index + 1}"
        workers.append(
            subprocess.Popen(
                [sys.executable, "-c", worker_code()],
                cwd=str(REPO_ROOT),
                env=worker_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        )

    deadline = time.time() + 90
    while time.time() < deadline:
        statuses = [manager.get(task_id).status for task_id, _ in submitted]
        if all(status in {TaskStatus.COMPLETED, TaskStatus.FAILED} for status in statuses):
            break
        time.sleep(0.1)

    failures = []
    for proc in workers:
        stdout, stderr = proc.communicate(timeout=10)
        if proc.returncode not in (0, None):
            failures.append((proc.returncode, stdout, stderr))
    if failures:
        raise AssertionError(f"worker subprocess failed: {failures[:2]}")

    infos = [manager.get(task_id) for task_id, _ in submitted]
    failed = [info for info in infos if info.status != TaskStatus.COMPLETED]
    assert not failed, [(info.task_id, info.status, info.error) for info in failed[:5]]

    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT task_id, COUNT(*) AS starts
            FROM async_task_events
            WHERE event = '开始' AND task_id IN ({})
            GROUP BY task_id
            HAVING starts != 1
            """.format(",".join("?" for _ in submitted)),
            tuple(task_id for task_id, _ in submitted),
        ).fetchall()
    assert not rows, [dict(row) for row in rows[:5]]

    alice_tasks = manager.list_recent(user_id=alice_user_id, limit=100)
    bob_tasks = manager.list_recent(user_id=bob_user_id, limit=100)
    assert len([item for item in alice_tasks if item.handler_name == "smoke_concurrency_task"]) == 20
    assert len([item for item in bob_tasks if item.handler_name == "smoke_concurrency_task"]) == 20

    alice_task_id = next(task_id for task_id, user_id in submitted if user_id == alice_user_id)
    assert manager.list_events(alice_task_id, alice_user_id)
    assert manager.list_events(alice_task_id, bob_user_id) == []
    for user_id in (alice_user_id, bob_user_id):
        log_path = get_data_dir() / "logs" / "task_events" / "users" / f"{user_id}.jsonl"
        assert log_path.exists(), log_path
        lines = [line for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        assert lines, log_path
        parsed = [json.loads(line) for line in lines]
        assert {item["user_id"] for item in parsed} == {user_id}


def run_gpu_slot_concurrency_smoke() -> None:
    from app.core.local_db import get_connection, init_local_db

    init_local_db()
    with get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS smoke_gpu_intervals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                worker_id TEXT NOT NULL,
                task_id TEXT NOT NULL,
                entered_at REAL NOT NULL,
                exited_at REAL
            )
            """
        )
        conn.execute("DELETE FROM smoke_gpu_intervals")
        conn.execute("DELETE FROM gpu_task_slots")

    env = os.environ.copy()
    env["APP_GPU_SLOT_MODE"] = "sqlite"
    env["APP_GPU_SLOTS_PER_DEVICE"] = "2"
    env["APP_GPU_SLOT_LEASE_SECONDS"] = "60"
    env["APP_GPU_SLOT_POLL_SECONDS"] = "0.02"
    env["APP_GPU_INDEX"] = "0"
    env["SMOKE_GPU_HOLD_SECONDS"] = "0.45"

    workers = []
    for index in range(6):
        worker_env = env.copy()
        worker_env["SMOKE_GPU_WORKER_ID"] = f"smoke-gpu-worker-{index + 1}"
        worker_env["SMOKE_GPU_TASK_ID"] = f"smoke-gpu-task-{index + 1}"
        workers.append(
            subprocess.Popen(
                [sys.executable, "-c", gpu_slot_worker_code()],
                cwd=str(REPO_ROOT),
                env=worker_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        )

    max_slot_rows = 0
    deadline = time.time() + 30
    while time.time() < deadline:
        with get_connection() as conn:
            active = conn.execute("SELECT COUNT(*) AS count FROM gpu_task_slots WHERE gpu_index = '0'").fetchone()["count"]
        max_slot_rows = max(max_slot_rows, int(active or 0))
        if all(proc.poll() is not None for proc in workers):
            break
        time.sleep(0.02)
    else:
        for proc in workers:
            proc.kill()
        raise AssertionError("GPU slot smoke workers timed out")

    failures = []
    for proc in workers:
        stdout, stderr = proc.communicate(timeout=10)
        if proc.returncode != 0:
            failures.append((proc.returncode, stdout, stderr))
    if failures:
        raise AssertionError(f"GPU slot worker failed: {failures[:2]}")

    with get_connection() as conn:
        rows = [
            dict(row)
            for row in conn.execute(
                "SELECT worker_id, task_id, entered_at, exited_at FROM smoke_gpu_intervals ORDER BY entered_at"
            ).fetchall()
        ]
        remaining_slots = int(conn.execute("SELECT COUNT(*) AS count FROM gpu_task_slots").fetchone()["count"] or 0)

    assert len(rows) == 6, rows
    assert all(row["exited_at"] is not None for row in rows), rows

    points: list[tuple[float, int]] = []
    for row in rows:
        points.append((float(row["entered_at"]), 1))
        points.append((float(row["exited_at"]), -1))
    points.sort(key=lambda item: (item[0], item[1]))

    current = 0
    max_overlap = 0
    for _, delta in points:
        current += delta
        max_overlap = max(max_overlap, current)

    assert max_slot_rows <= 2, max_slot_rows
    assert max_overlap <= 2, rows
    assert max(max_slot_rows, max_overlap) == 2, {"max_slot_rows": max_slot_rows, "max_overlap": max_overlap, "rows": rows}
    assert remaining_slots == 0, remaining_slots


def main() -> None:
    import shutil

    root = configure_temp_environment()
    try:
        ensure_backend_on_path()
        run_schema_multiuser_smoke()
        alice_user_id, bob_user_id = run_http_multiuser_smoke()
        run_queue_concurrency_smoke(alice_user_id, bob_user_id)
        run_gpu_slot_concurrency_smoke()
        print("OK multi-user schema + HTTP + 429 anti-DoS cap + multi-process queue + GPU slot concurrency smoke passed")
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()
