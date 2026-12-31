from __future__ import annotations

import multiprocessing
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import app.core.local_db as local_db
from app import worker
from app.api.task_manager import TaskManager
from app.core.local_db import get_connection
from app.services import gpu_resource_manager


@pytest.fixture()
def gpu_db(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_GPU_SLOT_MODE", "sqlite")
    monkeypatch.setenv("APP_GPU_SLOTS_PER_DEVICE", "2")
    monkeypatch.setenv("APP_GPU_SLOT_LEASE_SECONDS", "900")
    monkeypatch.setenv("APP_GPU_SLOT_POLL_SECONDS", "0.01")
    monkeypatch.setenv("APP_GPU_SLOT_WAIT_TIMEOUT_SECONDS", "900")
    monkeypatch.setenv("APP_GPU_MEMORY_ADMISSION_TIMEOUT_SECONDS", "120")
    monkeypatch.setenv("APP_GPU_INDEX", "0")
    monkeypatch.setenv("APP_LIP_SYNC_RESERVE_MB", "4096")
    monkeypatch.setenv("APP_GPU_MIN_FREE_MB", "3072")
    monkeypatch.setenv("APP_GPU_TTS_RESERVE_MB", "12288")
    monkeypatch.setenv("APP_GPU_TTS_MIN_FREE_MB", "4096")
    local_db._db_initialized_path = None  # noqa: SLF001
    local_db._storage_dirs_ready = False  # noqa: SLF001
    local_db.init_local_db()
    gpu_resource_manager._gpu_context.depth = 0  # noqa: SLF001
    gpu_resource_manager._gpu_context.slot_id = None  # noqa: SLF001
    try:
        yield
    finally:
        gpu_resource_manager._gpu_context.depth = 0  # noqa: SLF001
        gpu_resource_manager._gpu_context.slot_id = None  # noqa: SLF001
        local_db._db_initialized_path = None  # noqa: SLF001
        local_db._storage_dirs_ready = False  # noqa: SLF001


def _lease() -> str:
    return TaskManager._now_plus_seconds(15 * 60)  # noqa: SLF001


def _reserve(
    conn,
    task_id: str,
    worker_id: str,
    *,
    task_attempt: int = 1,
    lease_expires_at: str = "",
) -> bool:
    return gpu_resource_manager.try_reserve_lip_sync_claim(
        conn,
        task_id,
        worker_id,
        lease_expires_at or _lease(),
        task_attempt=task_attempt,
    )


def _reserve_in_process(
    db_path: str,
    task_id: str,
    worker_id: str,
    free_mb: int,
    start_event,
    result_queue,
) -> None:
    os.environ.update(
        {
            "APP_DATA_DIR": str(Path(db_path).parent),
            "APP_DB_PATH": db_path,
            "APP_TASK_EXECUTION_MODE": "worker",
            "APP_GPU_SLOT_MODE": "sqlite",
            "APP_GPU_SLOTS_PER_DEVICE": "2",
            "APP_GPU_INDEX": "0",
            "APP_LIP_SYNC_RESERVE_MB": "4096",
            "APP_GPU_MIN_FREE_MB": "3072",
        }
    )
    import app.core.local_db as child_local_db
    import app.services.gpu_resource_manager as child_gpu_manager

    child_local_db._db_initialized_path = None  # noqa: SLF001
    child_local_db._storage_dirs_ready = False  # noqa: SLF001
    child_local_db.init_local_db()
    child_gpu_manager._query_gpu_free_memory_mb = lambda: free_mb  # noqa: SLF001
    child_gpu_manager._lip_sync_models_loaded = lambda: False  # noqa: SLF001
    start_event.wait(20)
    with child_local_db.get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        allowed = child_gpu_manager.try_reserve_lip_sync_claim(
            conn,
            task_id,
            worker_id,
            _lease(),
            task_attempt=1,
        )
    result_queue.put((task_id, allowed))


def test_gpu_slot_schema_has_atomic_memory_reservation_columns(gpu_db) -> None:
    with get_connection() as conn:
        columns = {
            str(row["name"]): str(row["type"])
            for row in conn.execute("PRAGMA table_info(gpu_task_slots)").fetchall()
        }

    assert columns["memory_reservation_mb"] == "INTEGER"
    assert columns["memory_reservation_realized"] == "INTEGER"
    assert columns["task_attempt"] == "INTEGER"
    assert columns["claim_token"] == "TEXT"
    assert columns["model_family"] == "TEXT"


def test_worker_draining_quarantine_blocks_new_admissions_and_preserves_active_slots(
    gpu_db,
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO gpu_task_slots (
                worker_id, task_id, task_kind, gpu_index,
                acquired_at, lease_expires_at
            ) VALUES ('gpu-0-active:1', 'already-running', 'asr', '0', ?, ?)
            """,
            (now, _lease()),
        )

    assert gpu_resource_manager.begin_gpu_worker_draining(
        "gpu-0-idle:1",
        "boot-a",
    ) is True

    with get_connection() as conn:
        assert conn.execute(
            "SELECT 1 FROM gpu_task_slots WHERE task_id = 'already-running'"
        ).fetchone() is not None
        for task_kind in ("tts", "asr", "lip_sync", "background", "other"):
            assert gpu_resource_manager._gpu_task_family_allowed(  # noqa: SLF001
                conn,
                "0",
                task_kind,
            ) is False


def test_worker_draining_replaces_only_same_worker_generation_and_clears_exact_token(
    gpu_db,
) -> None:
    assert gpu_resource_manager.begin_gpu_worker_draining("gpu-0-1:1", "old-token") is True
    assert gpu_resource_manager.begin_gpu_worker_draining("gpu-0-2:1", "other-token") is True
    assert gpu_resource_manager.begin_gpu_worker_draining("gpu-0-1:1", "new-token") is True

    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT worker_id, claim_token
            FROM gpu_task_slots
            WHERE task_kind = 'gpu_worker_draining'
            ORDER BY worker_id
            """
        ).fetchall()
    assert [tuple(row) for row in rows] == [
        ("gpu-0-1:1", "new-token"),
        ("gpu-0-2:1", "other-token"),
    ]

    assert gpu_resource_manager.renew_gpu_worker_draining("gpu-0-1:1", "old-token") is False
    assert gpu_resource_manager.renew_gpu_worker_draining("gpu-0-1:1", "new-token") is True
    assert gpu_resource_manager.finish_gpu_worker_draining("gpu-0-1:1", "old-token") is False
    assert gpu_resource_manager.finish_gpu_worker_draining("gpu-0-1:1", "new-token") is True
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT worker_id FROM gpu_task_slots WHERE task_kind = 'gpu_worker_draining'"
        ).fetchall()
    assert [str(row[0]) for row in rows] == ["gpu-0-2:1"]


def test_worker_start_clears_every_stale_slot_for_exact_id_only(gpu_db) -> None:
    now = datetime.now(timezone.utc).isoformat()
    rows = []
    for worker_id in ("gpu-0-1:1", "gpu-0-2:1"):
        for ordinal, task_kind in enumerate(
            (
                "tts",
                "tts_resident",
                "lip_sync_resident",
                "gpu_worker_draining",
            ),
            start=1,
        ):
            rows.append(
                (
                    worker_id,
                    f"{worker_id}-{ordinal}",
                    task_kind,
                    "0",
                    now,
                    _lease(),
                )
            )
    with get_connection() as conn:
        conn.executemany(
            """
            INSERT INTO gpu_task_slots (
                worker_id, task_id, task_kind, gpu_index,
                acquired_at, lease_expires_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    assert gpu_resource_manager.clear_stale_gpu_worker_slots_on_start(
        "gpu-0-1:1"
    ) is True

    with get_connection() as conn:
        remaining = conn.execute(
            """
            SELECT worker_id, task_kind
            FROM gpu_task_slots
            ORDER BY worker_id, task_kind
            """
        ).fetchall()
    assert [tuple(row) for row in remaining] == [
        ("gpu-0-2:1", "gpu_worker_draining"),
        ("gpu-0-2:1", "lip_sync_resident"),
        ("gpu-0-2:1", "tts"),
        ("gpu-0-2:1", "tts_resident"),
    ]


def test_worker_start_cleanup_allows_immediate_different_family_admission(
    gpu_db,
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.executemany(
            """
            INSERT INTO gpu_task_slots (
                worker_id, task_id, task_kind, gpu_index,
                acquired_at, lease_expires_at
            ) VALUES ('gpu-0-1:1', ?, ?, '0', ?, ?)
            """,
            [
                ("old-active-tts", "tts", now, _lease()),
                ("old-tts-resident", "tts_resident", now, _lease()),
                ("old-lip-resident", "lip_sync_resident", now, _lease()),
                ("old-draining", "gpu_worker_draining", now, _lease()),
            ],
        )

    assert gpu_resource_manager.clear_stale_gpu_worker_slots_on_start(
        "gpu-0-1:1"
    ) is True
    with gpu_resource_manager.gpu_task_context(
        "new-asr-task",
        "gpu-0-1:1",
    ):
        slot_id = gpu_resource_manager._acquire_persistent_gpu_slot("asr")  # noqa: SLF001
    assert slot_id > 0
    gpu_resource_manager._release_persistent_gpu_slot(slot_id)  # noqa: SLF001


def test_cleanup_renews_marker_beyond_its_lease_until_verification_finishes(
    gpu_db,
    monkeypatch,
) -> None:
    observed_active: list[bool] = []
    monkeypatch.setattr(
        gpu_resource_manager,
        "_gpu_worker_draining_lease_seconds",
        lambda: 0.06,
    )
    monkeypatch.setattr(
        worker,
        "_gpu_worker_draining_renew_interval_seconds",
        lambda: 0.01,
    )
    monkeypatch.setattr(worker, "_gpu_release_hard_timeout_seconds", lambda: 1.0)
    monkeypatch.setattr(worker, "_gpu_startup_baseline_mb", 0.0)
    monkeypatch.setenv("APP_GPU_IDLE_RESIDUAL_ALLOWANCE_MB", "64")
    monkeypatch.setenv("APP_GPU_RELEASE_VERIFY_SAMPLES", "2")
    monkeypatch.setenv("APP_GPU_RELEASE_VERIFY_INTERVAL_SECONDS", "0")
    monkeypatch.setattr(worker, "_synchronize_cuda", lambda: None)
    monkeypatch.setattr(worker, "_current_process_cuda_memory_mb", lambda: 0.0)

    def slow_release(_worker_id: str) -> None:
        # Simulates a release taking several complete lease periods. The
        # callback runs on the cleanup daemon while the coordinator renews.
        time.sleep(0.2)
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            gpu_resource_manager._delete_expired_gpu_slots(  # noqa: SLF001
                conn,
                gpu_resource_manager._slot_now().isoformat(),  # noqa: SLF001
            )
            row = conn.execute(
                """
                SELECT 1 FROM gpu_task_slots
                WHERE worker_id = 'gpu-0-long-release:1'
                  AND task_kind = 'gpu_worker_draining'
                """
            ).fetchone()
        observed_active.append(row is not None)

    assert worker._drain_and_verify_gpu_worker(  # noqa: SLF001
        "gpu-0-long-release:1",
        "slow release",
        release_callback=slow_release,
    ) is False
    assert observed_active == [True]
    with get_connection() as conn:
        assert conn.execute(
            """
            SELECT 1 FROM gpu_task_slots
            WHERE worker_id = 'gpu-0-long-release:1'
              AND task_kind = 'gpu_worker_draining'
            """
        ).fetchone() is None


@pytest.mark.parametrize(
    ("active_kind", "requested_kind", "allowed"),
    [
        ("tts", "tts", False),
        ("tts", "asr", False),
        ("tts", "background", False),
        ("tts", "other", False),
        ("asr", "asr", True),
        ("asr", "tts", False),
        ("background", "tts", False),
        ("other", "tts", False),
    ],
)
def test_tts_is_serialized_and_asr_is_mutually_exclusive(
    gpu_db,
    active_kind: str,
    requested_kind: str,
    allowed: bool,
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO gpu_task_slots (
                worker_id, task_id, task_kind, gpu_index,
                acquired_at, lease_expires_at
            ) VALUES ('gpu-0-1:1', 'family-active', ?, '0', ?, ?)
            """,
            (active_kind, now, _lease()),
        )
    with get_connection() as conn:
        assert gpu_resource_manager._gpu_task_family_allowed(  # noqa: SLF001
            conn,
            "0",
            requested_kind,
        ) is allowed
        assert gpu_resource_manager._gpu_task_family_allowed(  # noqa: SLF001
            conn,
            "1",
            requested_kind,
        ) is True


def test_tts_concurrency_cannot_be_overridden_per_card(gpu_db, monkeypatch) -> None:
    # The former override was unsafe because process-local reservations cannot
    # prove that a second cold runtime fits while the first is loading.
    monkeypatch.setenv("APP_GPU_TTS_SLOTS_PER_DEVICE", "2")
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO gpu_task_slots (
                worker_id, task_id, task_kind, gpu_index,
                acquired_at, lease_expires_at
            ) VALUES ('gpu-0-1:1', 'tts-active', 'tts', '0', ?, ?)
            """,
            (now, _lease()),
        )
    with get_connection() as conn:
        assert gpu_resource_manager._gpu_task_family_allowed(  # noqa: SLF001
            conn,
            "0",
            "tts",
        ) is False


@pytest.mark.parametrize(
    ("models_loaded", "free_mb", "expected"),
    [
        (False, 12288 + 4096, True),
        (False, 12288 + 4096 - 1, False),
        (True, 4096, True),
        (True, 4095, False),
    ],
)
def test_tts_cold_budget_and_warm_memory_floor_are_exact(
    gpu_db,
    monkeypatch,
    models_loaded: bool,
    free_mb: int,
    expected: bool,
) -> None:
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: free_mb)
    monkeypatch.setattr(gpu_resource_manager, "_tts_models_loaded", lambda: models_loaded)
    reservation_mb = gpu_resource_manager._tts_reservation_mb()  # noqa: SLF001

    with get_connection() as conn:
        allowed, state = gpu_resource_manager._tts_memory_admission(  # noqa: SLF001
            conn,
            "0",
            reservation_mb,
        )

    assert allowed is expected
    assert state["reservation_mb"] == (0 if models_loaded else 12288)
    assert state["floor_mb"] == 4096


def test_tts_memory_probe_failure_is_fail_closed(gpu_db, monkeypatch) -> None:
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: None)

    with get_connection() as conn:
        allowed, state = gpu_resource_manager._tts_memory_admission(  # noqa: SLF001
            conn,
            "0",
            0,
        )

    assert allowed is False
    assert state["free_mb"] is None


def test_sustained_tts_memory_shortage_times_out_instead_of_waiting_forever(
    gpu_db,
    monkeypatch,
) -> None:
    monkeypatch.setenv("APP_GPU_MEMORY_ADMISSION_TIMEOUT_SECONDS", "0.02")
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: None)
    monkeypatch.setattr(gpu_resource_manager, "_tts_models_loaded", lambda: False)

    started = time.monotonic()
    with pytest.raises(
        gpu_resource_manager.GpuTaskSlotTimeout,
        match="GPU resource wait timed out",
    ) as raised:
        gpu_resource_manager._acquire_persistent_gpu_slot("tts")  # noqa: SLF001
    elapsed = time.monotonic() - started

    assert elapsed < 1.0
    assert raised.value.error_code == "GPU_MEMORY_ADMISSION_TIMEOUT"
    assert raised.value.reason == "insufficient_free_gpu_memory"
    assert raised.value.resource_state == {
        "active_slots": 0,
        "slot_count": 2,
        "free_mb": None,
        "pending_reservation_mb": 0,
        "reservation_mb": 12288,
        "floor_mb": 4096,
        "effective_free_mb": None,
    }
    with get_connection() as conn:
        assert int(conn.execute("SELECT COUNT(*) FROM gpu_task_slots").fetchone()[0]) == 0


@pytest.mark.parametrize("raw", ["nan", "inf", "-inf", "invalid"])
def test_invalid_gpu_wait_timeout_never_disables_the_deadline(gpu_db, monkeypatch, raw) -> None:
    monkeypatch.setenv("APP_GPU_SLOT_WAIT_TIMEOUT_SECONDS", raw)
    monkeypatch.setenv("APP_GPU_MEMORY_ADMISSION_TIMEOUT_SECONDS", raw)
    assert gpu_resource_manager._gpu_slot_wait_timeout_seconds() == 900.0  # noqa: SLF001
    assert gpu_resource_manager._gpu_memory_admission_timeout_seconds() == 120.0  # noqa: SLF001


def test_active_tts_slot_uses_queue_timeout_not_short_memory_timeout(gpu_db, monkeypatch) -> None:
    monkeypatch.setenv("APP_GPU_MEMORY_ADMISSION_TIMEOUT_SECONDS", "0.02")
    monkeypatch.setenv("APP_GPU_SLOT_WAIT_TIMEOUT_SECONDS", "0.25")
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO gpu_task_slots (
                worker_id, task_id, task_kind, gpu_index,
                acquired_at, lease_expires_at
            ) VALUES ('gpu-0-active:1', 'long-running-tts', 'tts', '0', ?, ?)
            """,
            (now, _lease()),
        )

    started = time.monotonic()
    with pytest.raises(
        gpu_resource_manager.GpuTaskSlotTimeout,
        match="no compatible GPU slot",
    ) as raised:
        gpu_resource_manager._acquire_persistent_gpu_slot("tts")  # noqa: SLF001
    elapsed = time.monotonic() - started

    assert elapsed >= 0.2
    assert raised.value.error_code == "GPU_SLOT_WAIT_TIMEOUT"
    assert raised.value.reason == "no_compatible_gpu_slot"
    assert raised.value.resource_state == {
        "active_slots": 1,
        "slot_count": 2,
    }


def test_gpu_wait_timeout_cleans_only_the_exact_waiting_claim(gpu_db, monkeypatch) -> None:
    monkeypatch.setenv("APP_GPU_SLOT_WAIT_TIMEOUT_SECONDS", "0.02")
    now = datetime.now(timezone.utc).isoformat()
    lease = _lease()
    with get_connection() as conn:
        conn.executemany(
            """
            INSERT INTO gpu_task_slots (
                worker_id, task_id, task_attempt, claim_token,
                task_kind, gpu_index, acquired_at, lease_expires_at
            ) VALUES (?, ?, 1, ?, 'other', '0', ?, ?)
            """,
            [
                ("gpu-0-wait:1", "waiting-timeout", "claim-timeout", now, lease),
                ("gpu-0-other:1", "unrelated", "other-token", now, lease),
            ],
        )

    with gpu_resource_manager.gpu_task_context(
        "waiting-timeout",
        "gpu-0-wait:1",
        1,
        "claim-timeout",
    ):
        with pytest.raises(gpu_resource_manager.GpuTaskSlotTimeout):
            gpu_resource_manager._acquire_persistent_gpu_slot("tts")  # noqa: SLF001

    with get_connection() as conn:
        remaining = [
            str(row[0])
            for row in conn.execute("SELECT task_id FROM gpu_task_slots ORDER BY task_id").fetchall()
        ]
    assert remaining == ["unrelated"]


def test_existing_gpu_slot_table_is_migrated_without_data_loss(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "legacy.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE gpu_task_slots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                worker_id TEXT NOT NULL,
                task_id TEXT NOT NULL DEFAULT '',
                task_kind TEXT NOT NULL DEFAULT 'other',
                gpu_index TEXT NOT NULL DEFAULT '0',
                acquired_at TEXT NOT NULL,
                lease_expires_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO gpu_task_slots (
                worker_id, task_id, task_kind, gpu_index,
                acquired_at, lease_expires_at
            ) VALUES ('legacy-worker', 'legacy-task', 'tts', '0', ?, ?)
            """,
            (datetime.now().isoformat(), _lease()),
        )

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    local_db._db_initialized_path = None  # noqa: SLF001
    local_db._storage_dirs_ready = False  # noqa: SLF001
    local_db.init_local_db()
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT task_id, task_attempt, claim_token,
                   memory_reservation_mb, memory_reservation_realized
            FROM gpu_task_slots WHERE task_id = 'legacy-task'
            """
        ).fetchone()

    assert tuple(row) == ("legacy-task", 0, "", 0, 1)


def test_expiry_cleanup_handles_legacy_naive_and_new_offset_leases(gpu_db) -> None:
    beijing_tz = timezone(timedelta(hours=8))
    now = datetime.now(beijing_tz)
    acquired = now.isoformat()
    rows = (
        ("legacy-past", (now - timedelta(minutes=1)).replace(tzinfo=None).isoformat()),
        ("legacy-future", (now + timedelta(minutes=5)).replace(tzinfo=None).isoformat()),
        ("offset-past", (now - timedelta(minutes=1)).isoformat()),
        ("offset-future", (now + timedelta(minutes=5)).isoformat()),
    )
    with get_connection() as conn:
        conn.executemany(
            """
            INSERT INTO gpu_task_slots (
                worker_id, task_id, task_kind, gpu_index,
                acquired_at, lease_expires_at
            ) VALUES ('timezone-test', ?, 'other', '0', ?, ?)
            """,
            [(task_id, acquired, lease) for task_id, lease in rows],
        )
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        gpu_resource_manager._delete_expired_gpu_slots(conn, now.isoformat())  # noqa: SLF001
    with get_connection() as conn:
        remaining = {
            str(row["task_id"])
            for row in conn.execute(
                "SELECT task_id FROM gpu_task_slots WHERE worker_id = 'timezone-test'"
            ).fetchall()
        }

    assert remaining == {"legacy-future", "offset-future"}


def test_ten_gib_free_admits_only_one_cold_lip_claim(gpu_db, monkeypatch) -> None:
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: 10 * 1024)
    monkeypatch.setattr(gpu_resource_manager, "_lip_sync_models_loaded", lambda: False)

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        first = _reserve(conn, "lip-cold-1", "gpu-0-1:1")
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        second = _reserve(conn, "lip-cold-2", "gpu-0-2:1")
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT task_id, memory_reservation_mb, memory_reservation_realized
            FROM gpu_task_slots
            ORDER BY id
            """
        ).fetchall()

    assert first is True
    assert second is False
    assert [tuple(row) for row in rows] == [("lip-cold-1", 4096, 0)]


def test_twelve_gib_free_atomically_admits_two_cold_lip_claims(gpu_db, monkeypatch) -> None:
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: 12 * 1024)
    monkeypatch.setattr(gpu_resource_manager, "_lip_sync_models_loaded", lambda: False)

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        assert _reserve(conn, "lip-cold-1", "gpu-0-1:1") is True
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        assert _reserve(conn, "lip-cold-2", "gpu-0-2:1") is True
    with get_connection() as conn:
        total = conn.execute(
            """
            SELECT COUNT(*) AS slot_count,
                   SUM(memory_reservation_mb) AS reserved_mb,
                   SUM(memory_reservation_realized) AS realized_count
            FROM gpu_task_slots
            """
        ).fetchone()

    assert tuple(total) == (2, 8192, 0)


@pytest.mark.parametrize(
    ("models_loaded", "free_mb", "expected"),
    [
        (False, 4096 + 3072, True),
        (False, 4096 + 3072 - 1, False),
        (True, 3072, True),
        (True, 3071, False),
    ],
)
def test_cold_and_warm_memory_floors_are_exact(
    gpu_db,
    monkeypatch,
    models_loaded: bool,
    free_mb: int,
    expected: bool,
) -> None:
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: free_mb)
    monkeypatch.setattr(
        gpu_resource_manager,
        "_lip_sync_models_loaded",
        lambda: models_loaded,
    )

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        allowed = _reserve(conn, "lip-boundary", "gpu-0-boundary:1")

    assert allowed is expected
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT memory_reservation_mb, memory_reservation_realized
            FROM gpu_task_slots
            """
        ).fetchall()
    if expected:
        assert [tuple(row) for row in rows] == [
            (0, 1) if models_loaded else (4096, 0)
        ]
    else:
        assert rows == []


def test_missing_memory_probe_fails_closed_and_keeps_lip_pending(gpu_db, monkeypatch) -> None:
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: None)
    monkeypatch.setattr(gpu_resource_manager, "_lip_sync_models_loaded", lambda: False)

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        allowed = _reserve(conn, "lip-no-probe", "gpu-0-no-probe:1")

    assert allowed is False
    with get_connection() as conn:
        assert int(conn.execute("SELECT COUNT(*) FROM gpu_task_slots").fetchone()[0]) == 0


def test_two_real_processes_cannot_double_spend_ten_gib(gpu_db) -> None:
    db_path = str(local_db.get_db_path())
    context = multiprocessing.get_context("spawn")
    start_event = context.Event()
    result_queue = context.Queue()
    processes = [
        context.Process(
            target=_reserve_in_process,
            args=(db_path, f"lip-process-{index}", f"gpu-0-{index}:1", 10 * 1024, start_event, result_queue),
        )
        for index in (1, 2)
    ]
    try:
        for process in processes:
            process.start()
        start_event.set()
        results = [result_queue.get(timeout=30) for _ in processes]
    finally:
        for process in processes:
            process.join(timeout=15)
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)

    assert [process.exitcode for process in processes] == [0, 0]
    assert sorted(allowed for _task_id, allowed in results) == [False, True]
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT task_id, memory_reservation_mb, memory_reservation_realized
            FROM gpu_task_slots
            """
        ).fetchall()
    assert len(rows) == 1
    assert tuple(rows[0])[1:] == (4096, 0)


def test_realized_reservation_is_not_double_subtracted(gpu_db, monkeypatch) -> None:
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: 8 * 1024)
    monkeypatch.setattr(gpu_resource_manager, "_lip_sync_models_loaded", lambda: False)

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        assert _reserve(conn, "lip-realized", "gpu-0-1:1") is True
        slot_id = int(
            conn.execute(
                "SELECT id FROM gpu_task_slots WHERE task_id = 'lip-realized'"
            ).fetchone()[0]
        )

    gpu_resource_manager._gpu_context.slot_id = slot_id  # noqa: SLF001
    gpu_resource_manager.mark_lip_sync_memory_reservation_realized()

    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT memory_reservation_mb, memory_reservation_realized
            FROM gpu_task_slots WHERE id = ?
            """,
            (slot_id,),
        ).fetchone()
        allowed, state = gpu_resource_manager._lip_sync_memory_admission(  # noqa: SLF001
            conn,
            "0",
            0,
        )

    assert tuple(row) == (4096, 1)
    assert state["pending_reservation_mb"] == 0
    assert allowed is True


def test_warm_lip_residency_blocks_other_gpu_families_until_worker_release(
    gpu_db,
    monkeypatch,
) -> None:
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: 10 * 1024)
    monkeypatch.setattr(gpu_resource_manager, "_lip_sync_models_loaded", lambda: False)
    lease_expires_at = _lease()
    claim_token = gpu_resource_manager.build_gpu_claim_token(1, lease_expires_at)
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        assert _reserve(
            conn,
            "lip-resident",
            "gpu-0-resident:1",
            lease_expires_at=lease_expires_at,
        ) is True
        slot_id = int(
            conn.execute(
                "SELECT id FROM gpu_task_slots WHERE task_id = 'lip-resident'"
            ).fetchone()[0]
        )

    with gpu_resource_manager.gpu_task_context(
        "lip-resident",
        "gpu-0-resident:1",
        1,
        claim_token,
    ):
        gpu_resource_manager._gpu_context.slot_id = slot_id  # noqa: SLF001
        gpu_resource_manager.mark_lip_sync_memory_reservation_realized()

    with get_connection() as conn:
        residency = conn.execute(
            """
            SELECT worker_id, task_kind, memory_reservation_realized
            FROM gpu_task_slots WHERE task_kind = 'lip_sync_resident'
            """
        ).fetchone()
        assert gpu_resource_manager._gpu_task_family_allowed(  # noqa: SLF001
            conn,
            "0",
            "tts",
        ) is False
        assert gpu_resource_manager._gpu_task_family_allowed(  # noqa: SLF001
            conn,
            "0",
            "lip_sync",
        ) is True

    assert tuple(residency) == ("gpu-0-resident:1", "lip_sync_resident", 1)
    # The active task slot normally leaves first when gpu_task exits.  The
    # separate warm-residency marker must continue blocking other families
    # until the worker decides there is no immediately consecutive lip task.
    gpu_resource_manager._release_persistent_gpu_slot(slot_id)  # noqa: SLF001
    with get_connection() as conn:
        assert gpu_resource_manager._gpu_task_family_allowed(  # noqa: SLF001
            conn,
            "0",
            "tts",
        ) is False
    gpu_resource_manager._release_lip_sync_residency("gpu-0-resident:1")  # noqa: SLF001
    with get_connection() as conn:
        assert gpu_resource_manager._gpu_task_family_allowed(  # noqa: SLF001
            conn,
            "0",
            "tts",
        ) is True


def test_successful_tts_publishes_residency_before_active_slot_release(
    gpu_db,
    monkeypatch,
) -> None:
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: 20 * 1024)
    release_observations: list[tuple[int, int]] = []
    original_release = gpu_resource_manager._release_persistent_gpu_slot  # noqa: SLF001

    def observed_release(slot_id: int) -> None:
        with get_connection() as conn:
            active = int(
                conn.execute(
                    "SELECT COUNT(*) FROM gpu_task_slots WHERE id = ? AND task_kind = 'tts'",
                    (slot_id,),
                ).fetchone()[0]
            )
            resident = int(
                conn.execute(
                    "SELECT COUNT(*) FROM gpu_task_slots WHERE task_kind = 'tts_resident'",
                ).fetchone()[0]
            )
        release_observations.append((active, resident))
        original_release(slot_id)

    monkeypatch.setattr(gpu_resource_manager, "_release_persistent_gpu_slot", observed_release)
    with gpu_resource_manager.gpu_task_context(
        "tts-success",
        "gpu-0-owner:1",
        1,
        "claim-success",
        tts_engine="cosyvoice3",
    ):
        with gpu_resource_manager.gpu_task("tts"):
            pass

    assert release_observations == [(1, 1)]
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT worker_id, task_kind, model_family
            FROM gpu_task_slots ORDER BY id
            """
        ).fetchall()
    assert [tuple(row) for row in rows] == [
        ("gpu-0-owner:1", "tts_resident", "cosyvoice3")
    ]


def test_tts_residency_allows_only_same_worker_and_same_engine(
    gpu_db,
) -> None:
    assert gpu_resource_manager._touch_tts_residency(  # noqa: SLF001
        "gpu-0-owner:1",
        "cosyvoice3",
        create_if_missing=True,
    ) is True
    assert gpu_resource_manager.renew_tts_residency(
        "gpu-0-owner:1",
        "cosyvoice3",
    ) is True
    assert gpu_resource_manager.renew_tts_residency(
        "gpu-0-other:1",
        "cosyvoice3",
    ) is False

    def allowed(worker_id: str, engine: str, task_kind: str = "tts") -> bool:
        with gpu_resource_manager.gpu_task_context(
            "next-task",
            worker_id,
            1,
            "next-claim",
            tts_engine=engine,
        ):
            with get_connection() as conn:
                return gpu_resource_manager._gpu_task_family_allowed(  # noqa: SLF001
                    conn,
                    "0",
                    task_kind,
                )

    assert allowed("gpu-0-owner:1", "cosyvoice3") is True
    assert allowed("gpu-0-owner:1", "indextts2") is False
    assert allowed("gpu-0-other:1", "cosyvoice3") is False
    assert allowed("gpu-0-owner:1", "", "asr") is False
    assert allowed("gpu-0-owner:1", "", "other") is False


def test_waiting_tts_worker_cannot_cross_residency_release_boundary(
    gpu_db,
    monkeypatch,
) -> None:
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: 20 * 1024)
    assert gpu_resource_manager._touch_tts_residency(  # noqa: SLF001
        "gpu-0-owner:1",
        "cosyvoice3",
        create_if_missing=True,
    ) is True
    started = threading.Event()
    acquired = threading.Event()
    failures: list[BaseException] = []

    def wait_for_slot() -> None:
        try:
            with gpu_resource_manager.gpu_task_context(
                "waiting-tts",
                "gpu-0-other:1",
                1,
                "waiting-claim",
                tts_engine="cosyvoice3",
            ):
                started.set()
                slot_id = gpu_resource_manager._acquire_persistent_gpu_slot("tts")  # noqa: SLF001
                acquired.set()
                gpu_resource_manager._release_persistent_gpu_slot(slot_id)  # noqa: SLF001
        except BaseException as exc:  # pragma: no cover - asserted below
            failures.append(exc)
            acquired.set()

    thread = threading.Thread(target=wait_for_slot, daemon=True)
    thread.start()
    assert started.wait(1)
    time.sleep(0.05)
    assert acquired.is_set() is False

    gpu_resource_manager._release_tts_residency("gpu-0-owner:1", "cosyvoice3")  # noqa: SLF001
    assert acquired.wait(1)
    thread.join(timeout=1)
    assert failures == []


def test_tts_failure_clears_warm_residency_and_active_slot(gpu_db, monkeypatch) -> None:
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: 20 * 1024)
    assert gpu_resource_manager._touch_tts_residency(  # noqa: SLF001
        "gpu-0-owner:1",
        "cosyvoice3",
        create_if_missing=True,
    ) is True

    with gpu_resource_manager.gpu_task_context(
        "tts-failed",
        "gpu-0-owner:1",
        1,
        "claim-failed",
        tts_engine="cosyvoice3",
    ):
        with pytest.raises(RuntimeError, match="synthesis failed"):
            with gpu_resource_manager.gpu_task("tts"):
                raise RuntimeError("synthesis failed")

    with get_connection() as conn:
        assert int(conn.execute("SELECT COUNT(*) FROM gpu_task_slots").fetchone()[0]) == 0


def test_expired_tts_residency_does_not_block_another_family(gpu_db) -> None:
    expired_at = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    acquired_at = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO gpu_task_slots (
                worker_id, task_id, task_kind, model_family, gpu_index,
                acquired_at, lease_expires_at
            ) VALUES ('gpu-0-gone:1', 'old-tts', 'tts_resident', 'cosyvoice3', '0', ?, ?)
            """,
            (acquired_at, expired_at),
        )

    with gpu_resource_manager.gpu_task_context(
        "next-asr",
        "gpu-0-other:1",
        1,
        "next-asr-claim",
    ):
        slot_id = gpu_resource_manager._acquire_persistent_gpu_slot("asr")  # noqa: SLF001
    gpu_resource_manager._release_persistent_gpu_slot(slot_id)  # noqa: SLF001

    with get_connection() as conn:
        assert int(
            conn.execute(
                "SELECT COUNT(*) FROM gpu_task_slots WHERE task_kind = 'tts_resident'"
            ).fetchone()[0]
        ) == 0


def test_tts_residency_lease_is_long_enough_for_task_finalization(gpu_db) -> None:
    assert gpu_resource_manager._tts_residency_lease_seconds() >= 90  # noqa: SLF001


def test_handler_adopts_preclaimed_slot_without_duplicate(gpu_db, monkeypatch) -> None:
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: 10 * 1024)
    monkeypatch.setattr(gpu_resource_manager, "_lip_sync_models_loaded", lambda: False)

    lease_expires_at = _lease()
    claim_token = gpu_resource_manager.build_gpu_claim_token(1, lease_expires_at)
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        assert _reserve(
            conn,
            "lip-adopt",
            "gpu-0-1:1",
            lease_expires_at=lease_expires_at,
        ) is True
        expected_id = int(
            conn.execute(
                "SELECT id FROM gpu_task_slots WHERE task_id = 'lip-adopt'"
            ).fetchone()[0]
        )

    with gpu_resource_manager.gpu_task_context(
        "lip-adopt",
        "gpu-0-1:1",
        1,
        claim_token,
    ):
        adopted_id = gpu_resource_manager._acquire_persistent_gpu_slot("lip_sync")  # noqa: SLF001

    with get_connection() as conn:
        count = int(conn.execute("SELECT COUNT(*) FROM gpu_task_slots").fetchone()[0])

    assert adopted_id == expected_id
    assert count == 1


def test_preclaim_cleanup_is_scoped_to_exact_worker_attempt(gpu_db, monkeypatch) -> None:
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: 20 * 1024)
    monkeypatch.setattr(gpu_resource_manager, "_lip_sync_models_loaded", lambda: False)

    old_lease = _lease()
    old_token = gpu_resource_manager.build_gpu_claim_token(1, old_lease)
    new_lease = TaskManager._now_plus_seconds(16 * 60)  # noqa: SLF001
    new_token = gpu_resource_manager.build_gpu_claim_token(1, new_lease)
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        assert _reserve(
            conn,
            "same-task",
            "gpu-0-old:1",
            lease_expires_at=old_lease,
        ) is True
        conn.execute(
            """
            INSERT INTO gpu_task_slots (
                worker_id, task_id, task_attempt, claim_token,
                task_kind, gpu_index,
                memory_reservation_mb, memory_reservation_realized,
                acquired_at, lease_expires_at
            ) VALUES (?, ?, 1, ?, 'lip_sync', '0', 0, 1, ?, ?)
            """,
            (
                "gpu-0-new:1",
                "same-task",
                new_token,
                datetime.now().isoformat(),
                new_lease,
            ),
        )

    gpu_resource_manager.release_preclaimed_gpu_slot(
        "same-task",
        "gpu-0-old:1",
        1,
        old_token,
    )

    with get_connection() as conn:
        workers = [
            str(row["worker_id"])
            for row in conn.execute(
                "SELECT worker_id FROM gpu_task_slots WHERE task_id = 'same-task'"
            ).fetchall()
        ]
    assert workers == ["gpu-0-new:1"]


def test_restarted_fixed_worker_replaces_reset_attempt_with_new_claim_token(
    gpu_db,
    monkeypatch,
) -> None:
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: 20 * 1024)
    monkeypatch.setattr(gpu_resource_manager, "_lip_sync_models_loaded", lambda: False)

    old_lease = _lease()
    old_token = gpu_resource_manager.build_gpu_claim_token(1, old_lease)
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        assert _reserve(
            conn,
            "retry-task",
            "gpu-0-fixed:1",
            task_attempt=1,
            lease_expires_at=old_lease,
        ) is True
        conn.execute(
            """
            UPDATE gpu_task_slots
            SET memory_reservation_realized = 1
            WHERE task_id = 'retry-task'
            """
        )

    new_lease = TaskManager._now_plus_seconds(16 * 60)  # noqa: SLF001
    new_token = gpu_resource_manager.build_gpu_claim_token(1, new_lease)
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        assert _reserve(
            conn,
            "retry-task",
            "gpu-0-fixed:1",
            task_attempt=1,
            lease_expires_at=new_lease,
        ) is True
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT task_attempt, claim_token,
                   memory_reservation_mb, memory_reservation_realized
            FROM gpu_task_slots WHERE task_id = 'retry-task'
            """
        ).fetchall()

    assert [tuple(row) for row in rows] == [(1, new_token, 4096, 0)]

    gpu_resource_manager.release_preclaimed_gpu_slot(
        "retry-task",
        "gpu-0-fixed:1",
        1,
        old_token,
    )
    with get_connection() as conn:
        assert int(
            conn.execute(
                "SELECT COUNT(*) FROM gpu_task_slots WHERE task_id = 'retry-task'"
            ).fetchone()[0]
        ) == 1
    gpu_resource_manager.release_preclaimed_gpu_slot(
        "retry-task",
        "gpu-0-fixed:1",
        1,
        new_token,
    )
    with get_connection() as conn:
        assert int(
            conn.execute(
                "SELECT COUNT(*) FROM gpu_task_slots WHERE task_id = 'retry-task'"
            ).fetchone()[0]
        ) == 0


def test_running_voice_claim_blocks_new_lip_without_unloading_voice(gpu_db, monkeypatch) -> None:
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: 20 * 1024)
    monkeypatch.setattr(gpu_resource_manager, "_lip_sync_models_loaded", lambda: False)
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, task_type, status, queue_name, handler_name,
                payload_json, priority, created_at, updated_at, user_id
            ) VALUES (
                'voice-running', 'tts_v3_library_clone', 'running', 'gpu',
                'tts_v3_library_clone', '{}', 100, ?, ?, 'voice-user'
            )
            """,
            (datetime.now().isoformat(), datetime.now().isoformat()),
        )
        conn.execute(
            "UPDATE async_tasks SET worker_id = 'gpu-0-1:1' WHERE task_id = 'voice-running'"
        )
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        allowed = _reserve(conn, "lip-behind-voice", "gpu-0-2:1")

    assert allowed is False


def test_voice_claim_on_another_gpu_does_not_block_local_lip_claim(
    gpu_db,
    monkeypatch,
) -> None:
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: 20 * 1024)
    monkeypatch.setattr(gpu_resource_manager, "_lip_sync_models_loaded", lambda: False)
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, task_type, status, queue_name, handler_name,
                payload_json, priority, created_at, updated_at, user_id,
                worker_id
            ) VALUES (
                'voice-on-gpu-1', 'tts_v3_library_clone', 'running', 'gpu',
                'tts_v3_library_clone', '{}', 100, ?, ?, 'voice-user',
                'gpu-1-1:1'
            )
            """,
            (datetime.now().isoformat(), datetime.now().isoformat()),
        )
        conn.execute(
            """
            INSERT INTO gpu_task_slots (
                worker_id, task_id, task_kind, gpu_index,
                acquired_at, lease_expires_at
            ) VALUES (
                'gpu-1-1:1', 'voice-on-gpu-1', 'tts', '1', ?, ?
            )
            """,
            (datetime.now().isoformat(), _lease()),
        )
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        allowed = _reserve(conn, "lip-on-gpu-0", "gpu-0-1:1")

    assert allowed is True


def test_unknown_gpu_worker_name_blocks_lip_claim_fail_closed(
    gpu_db,
    monkeypatch,
) -> None:
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: 20 * 1024)
    monkeypatch.setattr(gpu_resource_manager, "_lip_sync_models_loaded", lambda: False)
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, task_type, status, queue_name, handler_name,
                payload_json, priority, created_at, updated_at, user_id,
                worker_id
            ) VALUES (
                'voice-unknown-worker', 'tts_v3_library_clone', 'running', 'gpu',
                'tts_v3_library_clone', '{}', 100, ?, ?, 'voice-user',
                'legacy-worker'
            )
            """,
            (datetime.now().isoformat(), datetime.now().isoformat()),
        )
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        allowed = _reserve(conn, "lip-blocked-fail-closed", "gpu-0-1:1")

    assert allowed is False


def test_only_registered_lip_handler_context_enables_worker_residency() -> None:
    assert gpu_resource_manager.worker_manages_lip_sync_residency() is False
    with gpu_resource_manager.gpu_task_context(
        "task-lip-context",
        "gpu-0-1:1",
        1,
        "claim-token",
        manage_lip_sync_residency=True,
    ):
        assert gpu_resource_manager.worker_manages_lip_sync_residency() is True
    assert gpu_resource_manager.worker_manages_lip_sync_residency() is False


@pytest.mark.parametrize("invalidate_mode", ["cancel", "replacement_claim"])
def test_waiting_gpu_task_aborts_when_queue_claim_is_no_longer_current(
    gpu_db,
    monkeypatch,
    invalidate_mode: str,
) -> None:
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: 20 * 1024)
    claim_started_at = datetime.now(timezone(timedelta(hours=8))).isoformat()
    claim_token = gpu_resource_manager.build_gpu_claim_token(1, claim_started_at)
    lease_expires_at = _lease()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO async_tasks (
                task_id, task_type, status, queue_name, handler_name,
                payload_json, priority, created_at, updated_at, user_id,
                worker_id, attempts, fair_claim_started_at, lease_expires_at
            ) VALUES (
                'waiting-tts', 'tts_v3_library_clone', 'running', 'gpu',
                'tts_v3_library_clone', '{}', 100, ?, ?, 'claim-user',
                'gpu-0-wait:1', 1, ?, ?
            )
            """,
            (
                datetime.now().isoformat(),
                datetime.now().isoformat(),
                claim_started_at,
                lease_expires_at,
            ),
        )
        conn.execute(
            """
            INSERT INTO gpu_task_slots (
                worker_id, task_id, task_kind, gpu_index,
                acquired_at, lease_expires_at
            ) VALUES (
                'gpu-0-lip:1', 'warm-lip', 'lip_sync_resident', '0', ?, ?
            )
            """,
            (datetime.now().isoformat(), lease_expires_at),
        )

    result: list[BaseException | int] = []

    def wait_for_slot() -> None:
        try:
            with gpu_resource_manager.gpu_task_context(
                "waiting-tts",
                "gpu-0-wait:1",
                1,
                claim_token,
                validate_task_claim=True,
            ):
                result.append(
                    gpu_resource_manager._acquire_persistent_gpu_slot("tts")  # noqa: SLF001
                )
        except BaseException as exc:  # test captures the waiter thread outcome
            result.append(exc)

    thread = threading.Thread(target=wait_for_slot, daemon=True)
    thread.start()
    time.sleep(0.25)
    assert thread.is_alive()

    with get_connection() as conn:
        if invalidate_mode == "cancel":
            conn.execute(
                "UPDATE async_tasks SET status = 'cancelled' WHERE task_id = 'waiting-tts'"
            )
        else:
            replacement_started_at = (
                datetime.now(timezone(timedelta(hours=8))) + timedelta(seconds=1)
            ).isoformat()
            conn.execute(
                """
                UPDATE async_tasks
                SET fair_claim_started_at = ?
                WHERE task_id = 'waiting-tts'
                """,
                (replacement_started_at,),
            )

    thread.join(timeout=3)
    assert thread.is_alive() is False
    assert len(result) == 1
    assert isinstance(result[0], gpu_resource_manager.GpuTaskClaimInvalidated)
    with get_connection() as conn:
        assert int(
            conn.execute(
                "SELECT COUNT(*) FROM gpu_task_slots WHERE task_id = 'waiting-tts'"
            ).fetchone()[0]
        ) == 0


def test_realization_fails_closed_when_preclaimed_slot_disappears(
    gpu_db,
) -> None:
    with gpu_resource_manager.gpu_task_context(
        "missing-slot-task",
        "gpu-0-missing:1",
        1,
        "missing-token",
        manage_lip_sync_residency=True,
    ):
        gpu_resource_manager._gpu_context.slot_id = 999999  # noqa: SLF001
        assert gpu_resource_manager.mark_lip_sync_memory_reservation_realized() is False

    with get_connection() as conn:
        assert int(
            conn.execute(
                "SELECT COUNT(*) FROM gpu_task_slots WHERE task_kind = 'lip_sync_resident'"
            ).fetchone()[0]
        ) == 0
