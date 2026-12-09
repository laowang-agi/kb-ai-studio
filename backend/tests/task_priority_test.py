from app.api.task_priority import resolve_task_priority
from app.api.task_manager import TaskManager
from app.api.task_registry import register_task_handler
from app.api.routers import tasks as tasks_router
from app.core.local_db import get_connection


@register_task_handler("priority_policy_test_task", queue_name="gpu")
def _priority_policy_test_task(_task_id: str, _payload: dict) -> dict:
    return {}


def test_interactive_task_is_high_priority_by_default(monkeypatch):
    monkeypatch.delenv("APP_TASK_DEFAULT_PRIORITY", raising=False)

    assert resolve_task_priority({}) == 100


def test_full_workflow_start_uses_start_priority(monkeypatch):
    monkeypatch.delenv("APP_TASK_WORKFLOW_START_PRIORITY", raising=False)

    assert resolve_task_priority({"workflow_id": "workflow-1", "workflow_step_index": 0}) == 0


def test_full_workflow_continuation_uses_continuation_priority(monkeypatch):
    monkeypatch.delenv("APP_TASK_WORKFLOW_CONTINUATION_PRIORITY", raising=False)
    monkeypatch.delenv("APP_TASK_WORKFLOW_STEP_PRIORITY_WEIGHT", raising=False)

    assert resolve_task_priority({"workflow_id": "workflow-1", "workflow_step_index": 2}) == 52
    assert resolve_task_priority({"workflow_id": "workflow-1", "workflow_continuation": True}) == 50


def test_explicit_priority_wins_over_policy():
    assert resolve_task_priority({"priority": 7, "workflow_id": "workflow-1", "workflow_step_index": 3}) == 7


def test_manual_priority_class_can_preempt_workflows():
    assert resolve_task_priority({"priority_class": "interactive"}) > resolve_task_priority(
        {"workflow_id": "workflow-1", "workflow_step_index": 3}
    )


def test_worker_claim_order_prefers_manual_then_workflow_continuation(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")

    task_manager = TaskManager()
    workflow_start = task_manager.submit(
        "priority_policy_test",
        _priority_policy_test_task,
        {},
        task_context={"workflow_id": "workflow-1", "workflow_step_index": 0},
        pass_task_id=True,
    )
    workflow_step1 = task_manager.submit(
        "priority_policy_test",
        _priority_policy_test_task,
        {},
        task_context={"workflow_id": "workflow-1", "workflow_step_index": 1},
        pass_task_id=True,
    )
    workflow_step2 = task_manager.submit(
        "priority_policy_test",
        _priority_policy_test_task,
        {},
        task_context={"workflow_id": "workflow-1", "workflow_step_index": 2},
        pass_task_id=True,
    )
    next_workflow_start = task_manager.submit(
        "priority_policy_test",
        _priority_policy_test_task,
        {},
        task_context={"workflow_id": "workflow-2", "workflow_step_index": 0},
        pass_task_id=True,
    )
    manual_task = task_manager.submit(
        "priority_policy_test",
        _priority_policy_test_task,
        {},
        task_context={},
        pass_task_id=True,
    )

    claimed = [
        task_manager.claim_next(["gpu"], f"test-worker-{index}").task_id
        for index in range(5)
    ]

    assert claimed == [
        manual_task,
        workflow_step2,
        workflow_step1,
        workflow_start,
        next_workflow_start,
    ]


def test_worker_claim_rotates_workflow_users_without_losing_per_user_priority(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")
    task_manager = TaskManager()

    def submit_workflow(task_id: str, user_id: str, step_index: int) -> str:
        return task_manager.submit(
            "priority_policy_test",
            _priority_policy_test_task,
            {},
            task_context={
                "user_id": user_id,
                "workflow_id": f"workflow-{user_id}",
                "workflow_item_id": f"item-{task_id}",
                "workflow_step_index": step_index,
            },
            pass_task_id=True,
            task_id_override=task_id,
        )

    # User A owns a high-priority continuation backlog.  B and C only have a
    # new workflow start, but must still receive a claim before A gets a second
    # worker slot.
    a_highest = submit_workflow("faira0001", "user-a", 7)
    a_second = submit_workflow("faira0002", "user-a", 6)
    submit_workflow("faira0003", "user-a", 5)
    b_start = submit_workflow("fairb0001", "user-b", 0)
    c_start = submit_workflow("fairc0001", "user-c", 0)

    claimed = [task_manager.claim_next(["gpu"], f"fair-worker-{index}") for index in range(4)]

    assert [task.user_id for task in claimed] == ["user-a", "user-b", "user-c", "user-a"]
    assert [task.task_id for task in claimed] == [a_highest, b_start, c_start, a_second]


def test_workflow_queue_position_replays_fair_user_rotation(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")

    task_manager = TaskManager()

    def submit_workflow(task_id: str, user_id: str, step_index: int) -> str:
        return task_manager.submit(
            "priority_policy_test",
            _priority_policy_test_task,
            {},
            task_context={
                "user_id": user_id,
                "workflow_id": f"workflow-{user_id}",
                "workflow_item_id": f"item-{task_id}",
                "workflow_step_index": step_index,
            },
            pass_task_id=True,
            task_id_override=task_id,
        )

    a_first = submit_workflow("queuea001", "user-a", 7)
    a_second = submit_workflow("queuea002", "user-a", 6)
    b_first = submit_workflow("queueb001", "user-b", 0)
    c_first = submit_workflow("queuec001", "user-c", 0)

    queue_states = task_manager.get_queue_states(
        [
            task_manager.get(a_first),
            task_manager.get(a_second),
            task_manager.get(b_first),
            task_manager.get(c_first),
        ]
    )
    assert queue_states[a_first]["queue_position"] == 1
    assert queue_states[b_first]["queue_position"] == 2
    assert queue_states[c_first]["queue_position"] == 3
    assert queue_states[a_second]["queue_position"] == 4

    claimed = task_manager.claim_next(["gpu"], "queue-worker")
    assert claimed.task_id == a_first
    assert task_manager.get_queue_state(task_manager.get(b_first))["queue_position"] == 2
    assert task_manager.get_queue_state(task_manager.get(c_first))["queue_position"] == 3
    assert task_manager.get_queue_state(task_manager.get(a_second))["queue_position"] == 4


def test_bulk_queue_state_builds_one_snapshot_per_queue(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")

    task_manager = TaskManager()
    task_ids = [
        task_manager.submit(
            "priority_policy_test",
            _priority_policy_test_task,
            {},
            task_context={"user_id": f"bulk-user-{index}"},
            pass_task_id=True,
            task_id_override=f"bulkpos{index:02d}",
        )
        for index in range(20)
    ]
    calls: list[str] = []
    original_snapshot = task_manager._queue_position_snapshot  # noqa: SLF001

    def counted_snapshot(queue_name: str, target_task_ids=None):
        calls.append(queue_name)
        return original_snapshot(queue_name, target_task_ids)

    monkeypatch.setattr(task_manager, "_queue_position_snapshot", counted_snapshot)
    states = task_manager.get_queue_states([task_manager.get(task_id) for task_id in task_ids])

    assert calls == ["gpu"]
    assert [states[task_id]["queue_position"] for task_id in task_ids] == list(range(1, 21))


def test_queue_state_mirrors_expired_lease_requeue_and_ignores_handlerless_running(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")
    monkeypatch.setenv("APP_TASK_QUEUE_POSITION_CACHE_TTL_SECONDS", "0")

    task_manager = TaskManager()
    expired = task_manager.submit(
        "priority_policy_test",
        _priority_policy_test_task,
        {},
        task_context={},
        pass_task_id=True,
        task_id_override="expired001",
    )
    waiting = task_manager.submit(
        "priority_policy_test",
        _priority_policy_test_task,
        {},
        task_context={},
        pass_task_id=True,
        task_id_override="waiting001",
    )
    assert task_manager.claim_next(["gpu"], "expired-worker").task_id == expired
    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET lease_expires_at = '2000-01-01T00:00:00+00:00' WHERE task_id = ?",
            (expired,),
        )

    # claim_next would first requeue the expired older task, so it is still one
    # place ahead even though it no longer counts as actively running.
    assert task_manager.get_queue_state(task_manager.get(waiting))["queue_position"] == 2

    with get_connection() as conn:
        conn.execute(
            "UPDATE async_tasks SET handler_name = '' WHERE task_id = ?",
            (expired,),
        )
    assert task_manager.get_queue_state(task_manager.get(waiting))["queue_position"] == 1


def test_manual_queue_position_still_preempts_fair_workflow_rotation(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")

    task_manager = TaskManager()
    workflow_a = task_manager.submit(
        "priority_policy_test",
        _priority_policy_test_task,
        {},
        task_context={
            "user_id": "user-a",
            "workflow_id": "workflow-a",
            "workflow_item_id": "item-a",
            "workflow_step_index": 7,
        },
        pass_task_id=True,
        task_id_override="positiona1",
    )
    workflow_b = task_manager.submit(
        "priority_policy_test",
        _priority_policy_test_task,
        {},
        task_context={
            "user_id": "user-b",
            "workflow_id": "workflow-b",
            "workflow_item_id": "item-b",
            "workflow_step_index": 0,
        },
        pass_task_id=True,
        task_id_override="positionb1",
    )
    manual = task_manager.submit(
        "priority_policy_test",
        _priority_policy_test_task,
        {},
        task_context={"user_id": "manual-user"},
        pass_task_id=True,
        task_id_override="positionm1",
    )

    assert task_manager.get_queue_state(task_manager.get(manual))["queue_position"] == 1
    assert task_manager.get_queue_state(task_manager.get(workflow_a))["queue_position"] == 2
    assert task_manager.get_queue_state(task_manager.get(workflow_b))["queue_position"] == 3


def test_admin_and_user_queue_positions_share_the_same_fair_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")

    task_manager = TaskManager()
    task_ids = []
    for index, user_id in enumerate(("user-a", "user-a", "user-b")):
        task_ids.append(
            task_manager.submit(
                "priority_policy_test",
                _priority_policy_test_task,
                {},
                task_context={
                    "user_id": user_id,
                    "workflow_id": f"workflow-{user_id}",
                    "workflow_item_id": f"admin-item-{index}",
                    "workflow_step_index": 7 - index,
                },
                pass_task_id=True,
                task_id_override=f"adminpos{index:02d}",
            )
        )
    tasks = [task_manager.get(task_id) for task_id in task_ids]
    monkeypatch.setattr(tasks_router, "get_task_manager", lambda: task_manager)

    _usernames, admin_states = tasks_router._load_admin_task_extras(tasks)  # noqa: SLF001
    user_states = task_manager.get_queue_states(tasks)
    records = [tasks_router._to_admin_task_record(task, {}, admin_states) for task in tasks]  # noqa: SLF001

    assert admin_states == user_states
    assert {record.task_id: record.queue_position for record in records} == {
        task_id: state["queue_position"] for task_id, state in user_states.items()
    }


def test_worker_claim_fairness_survives_fast_workflow_completion_and_manual_preempts(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")

    task_manager = TaskManager()

    def submit_workflow(task_id: str, user_id: str, step_index: int) -> str:
        return task_manager.submit(
            "priority_policy_test",
            _priority_policy_test_task,
            {},
            task_context={
                "user_id": user_id,
                "workflow_id": f"workflow-{user_id}",
                "workflow_item_id": f"item-{task_id}",
                "workflow_step_index": step_index,
            },
            pass_task_id=True,
            task_id_override=task_id,
        )

    submit_workflow("fasta0001", "user-a", 7)
    submit_workflow("fasta0002", "user-a", 6)
    submit_workflow("fastb0001", "user-b", 0)
    submit_workflow("fastc0001", "user-c", 0)
    manual_task = task_manager.submit(
        "priority_policy_test",
        _priority_policy_test_task,
        {},
        task_context={"user_id": "manual-user"},
        pass_task_id=True,
        task_id_override="manual0001",
    )

    assert task_manager.claim_next(["gpu"], "manual-worker").task_id == manual_task

    workflow_users = []
    for index in range(3):
        claimed = task_manager.claim_next(["gpu"], f"fast-worker-{index}")
        workflow_users.append(claimed.user_id)
        # Simulate a short task finishing before the next worker polls.  The
        # durable per-user queue cursor must still drive round-robin order.
        with get_connection() as conn:
            conn.execute(
                """
                UPDATE async_tasks
                SET status = 'completed', finished_at = updated_at,
                    lease_expires_at = ''
                WHERE task_id = ?
                """,
                (claimed.task_id,),
            )

    assert workflow_users == ["user-a", "user-b", "user-c"]


def test_workflow_fairness_cursor_never_moves_backwards(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")

    task_manager = TaskManager()
    task_manager.submit(
        "priority_policy_test",
        _priority_policy_test_task,
        {},
        task_context={
            "user_id": "user-a",
            "workflow_id": "workflow-a",
            "workflow_item_id": "cursor-item-a",
            "workflow_step_index": 1,
        },
        pass_task_id=True,
        task_id_override="cursorback1",
    )
    newer = "2099-01-01T00:00:00+00:00"
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO workflow_queue_fairness (queue_name, user_id, last_claimed_at)
            VALUES ('gpu', 'user-a', ?)
            """,
            (newer,),
        )
    monkeypatch.setattr(task_manager, "_now", lambda: "2000-01-01T00:00:00+00:00")

    assert task_manager.claim_next(["gpu"], "cursor-worker") is not None
    with get_connection() as conn:
        stored = conn.execute(
            """
            SELECT last_claimed_at FROM workflow_queue_fairness
            WHERE queue_name = 'gpu' AND user_id = 'user-a'
            """
        ).fetchone()[0]
    assert stored == newer


def test_queue_state_counts_running_and_higher_priority_tasks(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")

    task_manager = TaskManager()
    first = task_manager.submit(
        "priority_policy_test",
        _priority_policy_test_task,
        {},
        task_context={},
        pass_task_id=True,
    )
    second = task_manager.submit(
        "priority_policy_test",
        _priority_policy_test_task,
        {},
        task_context={},
        pass_task_id=True,
    )
    waiting = task_manager.submit(
        "priority_policy_test",
        _priority_policy_test_task,
        {},
        task_context={},
        pass_task_id=True,
    )

    assert task_manager.claim_next(["gpu"], "test-worker-1").task_id == first
    assert task_manager.claim_next(["gpu"], "test-worker-2").task_id == second
    assert task_manager.get_queue_state(task_manager.get(waiting)) == {
        "queue_position": 3,
        "queue_ahead": 2,
    }

    priority_waiting = task_manager.submit(
        "priority_policy_test",
        _priority_policy_test_task,
        {},
        task_context={"priority": 200},
        pass_task_id=True,
    )

    assert task_manager.get_queue_state(task_manager.get(priority_waiting)) == {
        "queue_position": 3,
        "queue_ahead": 2,
    }
    assert task_manager.get_queue_state(task_manager.get(waiting)) == {
        "queue_position": 4,
        "queue_ahead": 3,
    }
    assert task_manager.get_queue_state(task_manager.get(first)) == {
        "queue_position": 0,
        "queue_ahead": 0,
    }
