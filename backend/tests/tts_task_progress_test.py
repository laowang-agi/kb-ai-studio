import asyncio
import wave
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from routes import tts


def _write_test_wav(path, *, frames=2400, sample_rate=24000):
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(sample_rate)
        audio.writeframes(b"\x00\x00" * frames)
    return str(path)


def test_generated_audio_validation_rejects_header_only_wav(tmp_path):
    output = tmp_path / "empty.wav"
    _write_test_wav(output, frames=0)

    with pytest.raises(RuntimeError, match="配音为空"):
        tts._validate_generated_tts_audio(output)

    assert not output.exists()


def test_generated_audio_validation_returns_real_duration(tmp_path):
    output = tmp_path / "valid.wav"
    _write_test_wav(output, frames=4800, sample_rate=24000)

    assert tts._validate_generated_tts_audio(output) == pytest.approx(0.2)


@pytest.mark.parametrize(
    ("model_progress", "expected"),
    [
        (-1, 0.30),
        (0, 0.30),
        (0.36, 0.516),
        (1, 0.90),
        (2, 0.90),
    ],
)
def test_v2_model_progress_is_mapped_into_generation_slice(model_progress, expected):
    assert tts._map_tts_v2_model_progress(model_progress) == pytest.approx(expected)


@pytest.mark.parametrize("model_progress", [None, "unknown", float("nan"), float("inf")])
def test_v2_model_progress_ignores_invalid_values(model_progress):
    assert tts._map_tts_v2_model_progress(model_progress) is None


def test_v2_model_progress_never_regresses_or_reaches_completion_early():
    previous = tts._TTS_GENERATION_START
    mapped = []
    for model_progress in (0, 0.6, 0.2, 1.0):
        previous = tts._map_tts_v2_model_progress(model_progress, previous)
        mapped.append(previous)

    assert mapped == sorted(mapped)
    assert mapped[-1] == pytest.approx(tts._TTS_GENERATION_END)
    assert mapped[-1] < 1.0


def test_v2_callback_reports_mapped_visible_progress(monkeypatch):
    updates = []
    events = []
    monkeypatch.setattr(tts, "_update_task_progress", lambda *args, **kwargs: updates.append((args, kwargs)))
    monkeypatch.setattr(tts, "task_log", lambda stage, message, **kwargs: events.append((stage, message, kwargs)))

    callback = tts._build_tts_progress_callback("task-v2", show_progress_bar=True)
    callback(0.5, desc="diffusion inference 12/25")
    callback(0.25, desc="speech synthesis 1/1")
    callback(1.0, desc="saving audio")

    progresses = [item[0][1] for item in updates]
    assert progresses == pytest.approx([0.60, 0.60, 0.90])
    assert all(item[1]["progress_visible"] is True for item in updates)
    assert updates[0][0][2] == "正在生成配音 60%"
    assert updates[-1][0][2] == "正在保存配音结果"
    assert events[0][0] == "生成进度"
    assert events[0][1] == "正在生成配音 60%"
    assert events[0][2]["progress"] == pytest.approx(0.60)


def test_v3_callback_reports_visible_mapped_progress(monkeypatch):
    updates = []
    monkeypatch.setattr(tts, "_update_task_progress", lambda *args, **kwargs: updates.append((args, kwargs)))
    monkeypatch.setattr(tts, "task_log", lambda *args, **kwargs: None)

    callback = tts._build_tts_progress_callback("task-v3", show_progress_bar=True)
    callback(0.28, desc="OmniVoice 模型推理中")
    callback(0.95, desc="音频保存完成")

    assert [item[0][1] for item in updates] == pytest.approx([0.468, 0.87])
    assert all(item[1]["progress_visible"] is True for item in updates)
    assert [item[0][2] for item in updates] == ["正在生成配音 47%（该阶段约需 10-30 秒）", "正在保存配音结果"]


def test_v3_voice_reference_progress_message_is_not_mislabeled_as_generation():
    assert tts._normalize_tts_progress_message("加载音色参考") == "正在准备声音参考"


@pytest.mark.parametrize(
    ("language", "text", "expected"),
    [
        ("English", "这是一段中文配音文案。", None),
        ("en", "这是一段中文内容 mixed", None),
        ("English", "This is an English narration.", "English"),
        ("Chinese", "这是一段中文配音文案。", "Chinese"),
        ("auto", "任意内容", None),
    ],
)
def test_v3_language_fallback_ignores_stale_english_for_chinese_copy(language, text, expected):
    assert tts._resolve_v3_language_for_text(language, text) == expected


def test_direct_reference_duration_guard_runs_before_gpu_generation(monkeypatch):
    monkeypatch.setattr(tts, "probe_audio", lambda _path: SimpleNamespace(duration_seconds=10.0))
    assert tts._ensure_direct_tts_reference_duration("voice.wav") == pytest.approx(10.0)

    monkeypatch.setattr(tts, "probe_audio", lambda _path: SimpleNamespace(duration_seconds=10.01))
    with pytest.raises(ValueError, match="超过 10 秒安全上限"):
        tts._ensure_direct_tts_reference_duration("voice.wav")

    monkeypatch.setattr(tts, "probe_audio", lambda _path: SimpleNamespace(duration_seconds=2.99))
    with pytest.raises(ValueError, match="少于 3 秒最低要求"):
        tts._ensure_direct_tts_reference_duration("voice.wav")

    monkeypatch.setattr(
        tts,
        "probe_audio",
        lambda _path: (_ for _ in ()).throw(ValueError("无法读取参考音频时长，请重新上传有效音频")),
    )
    with pytest.raises(ValueError, match="无法读取参考音频时长"):
        tts._ensure_direct_tts_reference_duration("voice.wav")


@pytest.mark.parametrize("remote_url", ["https://example.test/voice.wav", " HTTP://example.test/voice.wav "])
def test_direct_reference_duration_guard_rejects_remote_audio_before_probe(monkeypatch, remote_url):
    monkeypatch.setattr(
        tts,
        "probe_audio",
        lambda _path: (_ for _ in ()).throw(AssertionError("remote references must not be probed or loaded")),
    )

    with pytest.raises(ValueError, match="暂不支持远程参考音频链接"):
        tts._ensure_direct_tts_reference_duration(remote_url)


@pytest.mark.parametrize(
    ("handler", "payload"),
    [
        (tts.clone_voice_v2, tts.TTSRequestV2(ref_audio_url="https://example.test/voice.wav", text="测试")),
        (tts.clone_voice_v3, tts.TTSRequestV3(ref_audio_url="https://example.test/voice.wav", text="测试")),
    ],
)
def test_direct_clone_routes_return_friendly_client_error_for_remote_reference(monkeypatch, handler, payload):
    monkeypatch.setattr(tts, "require_sensitive_consent", lambda _request: "default_user")
    monkeypatch.setattr(tts, "acquire_project_write_lease", lambda *_args, **_kwargs: "")
    monkeypatch.setattr(tts, "release_project_write_lease", lambda _lease_id: None)
    monkeypatch.setattr(
        tts,
        "get_tts_service",
        lambda: (_ for _ in ()).throw(AssertionError("remote references must be rejected before TTS setup")),
    )

    with pytest.raises(tts.HTTPException) as caught:
        asyncio.run(handler(payload, object()))

    assert caught.value.status_code == 400
    assert caught.value.detail == "暂不支持远程参考音频链接，请先将音频上传到当前账号后再生成配音"


def test_v3_reference_without_matching_text_fails_before_internal_asr():
    for mode in ("auto", "zero_shot", "cross_lingual", "instruct"):
        with pytest.raises(ValueError, match="缺少与参考音频匹配的文案"):
            tts._require_v3_reference_text(mode, "voice.wav", "")

    tts._require_v3_reference_text("instruct", "", "")


@pytest.mark.parametrize(
    ("raw_error", "expected_fragment"),
    [
        ("CUDA out of memory at /app/models/private.bin", "系统已自动回收资源"),
        (
            "GPU resource wait timed out: insufficient free GPU memory; free_mb=8000, floor_mb=4096",
            "等待 1–2 分钟",
        ),
        ("GPU resource wait timed out: no compatible GPU slot", "任务中心"),
        ("参考音频时长为 67.4 秒，超过 10 秒安全上限", "参考音频过长"),
        ("音色缺少与参考音频匹配的文案", "开启参考文本识别"),
        ("internal checkpoint /app/models/private.bin", "生成配音时遇到问题"),
    ],
)
def test_tts_project_error_is_safe_to_persist(raw_error, expected_fragment):
    message = tts._friendly_tts_project_error(raw_error)

    assert expected_fragment in message
    assert "CUDA" not in message
    assert "/app/" not in message
    assert "checkpoint" not in message


def test_fail_tts_project_state_never_persists_raw_worker_error(monkeypatch):
    captured = {}

    def fake_compare_and_update_step(project_name, step_key, **kwargs):
        captured.update(
            project_name=project_name,
            step_key=step_key,
            **kwargs,
        )
        return True, {}

    monkeypatch.setattr(tts.project_service, "compare_and_update_step", fake_compare_and_update_step)

    tts._fail_tts_project_state(
        "project-1",
        "task-1",
        "cosyvoice3",
        {"source_text": "测试文案"},
        "CUDA out of memory at /app/models/private.bin",
        "user-1",
    )

    assert captured["expected_fields"] == {"task_id": "task-1"}
    assert captured["reconcile_task_id"] == "task-1"
    assert captured["allowed_existing_task_statuses"] == ("running", "failed")
    assert captured["updates"]["status"] == "error"
    assert captured["updates"]["error_message"] == (
        "生成资源暂时不足，系统已自动回收资源，请稍后重新生成。若仍失败，请重新处理所选音色。"
    )


def test_fail_tts_project_state_does_not_overwrite_newer_task(monkeypatch):
    captured = {}

    def reject_stale_task(project_name, step_key, **kwargs):
        captured.update(project_name=project_name, step_key=step_key, **kwargs)
        return False, {"steps": {"step2_tts": {"task_id": "task-new"}}}

    monkeypatch.setattr(
        tts.project_service,
        "compare_and_update_step",
        reject_stale_task,
    )

    assert tts._fail_tts_project_state(
        "project-1",
        "task-old",
        "cosyvoice3",
        {"source_text": "旧文案"},
        "GPU resource wait timed out",
        "user-1",
    ) is False
    assert captured["expected_fields"] == {"task_id": "task-old"}
    assert captured["updates"]["task_id"] == "task-old"


def test_finalize_tts_project_state_uses_same_atomic_task_guard(monkeypatch):
    captured = {}

    def fake_compare(project_name, step_key, **kwargs):
        captured.update(project_name=project_name, step_key=step_key, **kwargs)
        return False, {"steps": {"step2_tts": {"task_id": "task-new"}}}

    monkeypatch.setattr(tts.project_service, "compare_and_update_step", fake_compare)

    assert tts._finalize_tts_project_state(
        "project-1",
        "task-old",
        "cosyvoice3",
        {"source_text": "旧文案"},
        {"audio_url": "/old.wav", "engine": "cosyvoice3"},
        "user-1",
    ) is False
    assert captured["expected_fields"] == {"task_id": "task-old"}
    assert captured["reconcile_task_id"] == "task-old"
    assert captured["allowed_existing_task_statuses"] == ("running", "failed")


@pytest.mark.parametrize(
    ("handler", "engine", "require_reference_text"),
    [
        (tts._run_clone_voice_v2_library_task, "indextts2", False),
        (tts._run_clone_voice_v3_library_task, "cosyvoice3", True),
    ],
)
@pytest.mark.parametrize(("attempts", "max_attempts", "expected_failures"), [(1, 3, 0), (3, 3, 1)])
def test_outer_tts_gpu_admission_timeout_closes_only_final_attempt(
    monkeypatch,
    handler,
    engine,
    require_reference_text,
    attempts,
    max_attempts,
    expected_failures,
):
    failure = tts.GpuTaskSlotTimeout(
        "GPU resource wait timed out after 120.0s for tts: insufficient free GPU memory"
    )
    recorded = []

    monkeypatch.setattr(tts, "require_sensitive_consent_for_user", lambda _user_id: None)
    monkeypatch.setattr(
        tts.voice_library_service,
        "ensure_safe_tts_reference",
        lambda *_args, **kwargs: {
            "audio_path": "safe.wav",
            "reference_text": "参考文案" if kwargs.get("require_reference_text", True) else "",
        },
    )

    @contextmanager
    def failing_gpu_task(_kind):
        raise failure
        yield  # pragma: no cover

    monkeypatch.setattr(tts, "gpu_task", failing_gpu_task)
    monkeypatch.setattr(
        tts,
        "get_task_manager",
        lambda: SimpleNamespace(
            get=lambda _task_id: SimpleNamespace(
                status="running",
                attempts=attempts,
                max_attempts=max_attempts,
            )
        ),
    )
    monkeypatch.setattr(
        tts,
        "_fail_tts_project_state",
        lambda *args, **kwargs: recorded.append((args, kwargs)) or True,
    )

    with pytest.raises(tts.GpuTaskSlotTimeout):
        handler(
            "task-admission",
            {
                "voice_id": "voice-1",
                "user_id": "user-1",
                "project_name": "project-1",
                "text": "测试配音",
            },
        )

    assert len(recorded) == expected_failures
    if recorded:
        assert recorded[0][0][2] == engine


@pytest.mark.parametrize(
    ("route_handler", "request_payload"),
    [
        (
            tts.clone_voice_v2_from_library_task,
            tts.TTSLibraryRequestV2(voice_id="voice-1", text="测试配音"),
        ),
        (
            tts.clone_voice_v3_from_library_task,
            tts.TTSLibraryRequestV3(voice_id="voice-1", text="测试配音"),
        ),
    ],
)
def test_clone_tts_tasks_have_bounded_gpu_recovery_budget(monkeypatch, route_handler, request_payload):
    captured = {}

    class FakeTaskManager:
        @staticmethod
        def submit(*args, **kwargs):
            captured.update(kwargs)
            return kwargs["task_id_override"]

    monkeypatch.setattr(tts, "require_sensitive_consent", lambda _request: "user-1")
    monkeypatch.setattr(tts, "get_task_manager", lambda: FakeTaskManager())
    monkeypatch.setattr(
        tts.voice_library_service,
        "get_entry",
        lambda *_args, **_kwargs: {"name": "测试音色", "referenceText": "参考文案"},
    )

    created = asyncio.run(route_handler(object(), request_payload))

    assert created.task_id == captured["task_id_override"]
    assert len(created.task_id) == 12
    assert captured["task_context"]["max_attempts"] == 3


@pytest.mark.parametrize(
    ("route_handler", "request_payload", "expected_task_type"),
    [
        (
            tts.clone_voice_v2_from_library_task,
            tts.TTSLibraryRequestV2(
                voice_id="voice-1",
                text="测试配音",
                project_name="atomic-submit-project",
            ),
            "tts_v2_library_clone",
        ),
        (
            tts.clone_voice_v3_from_library_task,
            tts.TTSLibraryRequestV3(
                voice_id="voice-1",
                text="测试配音",
                project_name="atomic-submit-project",
            ),
            "tts_v3_library_clone",
        ),
    ],
)
@pytest.mark.parametrize("fail_project_callback", [False, True])
def test_clone_tts_task_and_processing_state_commit_atomically(
    tmp_path,
    monkeypatch,
    route_handler,
    request_payload,
    expected_task_type,
    fail_project_callback,
):
    from app.api.task_manager import TaskManager
    from app.core.local_db import get_connection, init_local_db
    from app.services.project_service import ProjectService

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("APP_DATA_DIR", str(data_dir))
    monkeypatch.setenv("APP_DB_PATH", str(data_dir / "app.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")
    monkeypatch.setenv("APP_TASK_SUBMISSION_PAUSED", "false")
    init_local_db()
    service = ProjectService(projects_dir=tmp_path / "projects")
    service.create_project("atomic-submit-project", "atomic-user")
    manager = TaskManager()
    original_atomic_update = service.update_existing_step_in_transaction

    if fail_project_callback:
        def update_then_fail(conn, *args, **kwargs):
            original_atomic_update(conn, *args, **kwargs)
            raise RuntimeError("simulated process-boundary persistence failure")

        monkeypatch.setattr(
            service,
            "update_existing_step_in_transaction",
            update_then_fail,
        )

    monkeypatch.setattr(tts.uuid, "uuid4", lambda: SimpleNamespace(hex="atomictask01abcdef"))
    monkeypatch.setattr(tts, "require_sensitive_consent", lambda _request: "atomic-user")
    monkeypatch.setattr(tts, "require_project_mutable", lambda *_args: None)
    monkeypatch.setattr(tts, "project_service", service)
    monkeypatch.setattr(tts, "get_task_manager", lambda: manager)
    monkeypatch.setattr(
        tts.voice_library_service,
        "get_entry",
        lambda *_args, **_kwargs: {"name": "测试音色", "referenceText": "参考文案"},
    )

    if fail_project_callback:
        with pytest.raises(tts.HTTPException, match="simulated process-boundary"):
            asyncio.run(route_handler(object(), request_payload))
        with get_connection() as conn:
            task_count = int(
                conn.execute("SELECT COUNT(*) FROM async_tasks").fetchone()[0]
            )
        assert task_count == 0
        step = service.get_project("atomic-submit-project", "atomic-user")["steps"]["step2_tts"]
        assert step["status"] == "pending"
        assert not step.get("task_id")
        return

    created = asyncio.run(route_handler(object(), request_payload))
    task = manager.get(created.task_id)
    step = service.get_project("atomic-submit-project", "atomic-user")["steps"]["step2_tts"]
    assert task is not None
    assert task.status.value == "pending"
    assert task.task_type == expected_task_type
    assert step["task_id"] == created.task_id
    assert step["status"] == "processing"
    assert step["source_text"] == "测试配音"


@pytest.mark.parametrize(
    ("route_handler", "request_payload", "task_type"),
    [
        (
            tts.clone_voice_v2_from_library_task,
            tts.TTSLibraryRequestV2(
                voice_id="voice-1",
                text="测试配音",
                project_name="race-project",
            ),
            "tts_v2_library_clone",
        ),
        (
            tts.clone_voice_v3_from_library_task,
            tts.TTSLibraryRequestV3(
                voice_id="voice-1",
                text="测试配音",
                project_name="race-project",
            ),
            "tts_v3_library_clone",
        ),
    ],
)
def test_clone_tts_route_persists_processing_before_immediate_terminal_failure(
    monkeypatch,
    route_handler,
    request_payload,
    task_type,
):
    state = {}

    class FakeProjectService:
        @staticmethod
        def update_existing_step_in_transaction(_conn, project_name, step_key, updates, user_id):
            assert project_name == "race-project"
            assert step_key == "step2_tts"
            assert user_id == "user-1"
            state.clear()
            state.update(updates)

        @staticmethod
        def compare_and_update_step(project_name, step_key, **kwargs):
            assert project_name == "race-project"
            assert step_key == "step2_tts"
            assert kwargs["user_id"] == "user-1"
            assert kwargs["reconcile_task_id"] == state["task_id"]
            if not all(state.get(key) == value for key, value in kwargs["expected_fields"].items()):
                return False, {"steps": {step_key: dict(state)}}
            state.update(kwargs["updates"])
            return True, {"steps": {step_key: dict(state)}}

    class ImmediateFailureTaskManager:
        @staticmethod
        def submit(submitted_type, _handler, payload, **kwargs):
            task_id = kwargs["task_id_override"]
            assert submitted_type == task_type
            kwargs["persist_transaction_callback"](object())
            assert state["status"] == "processing"
            assert state["task_id"] == task_id
            terminal_info = SimpleNamespace(
                status="failed",
                task_id=task_id,
                task_type=task_type,
                handler_name=task_type,
                step_key="step2_tts",
                project_name="race-project",
                user_id="user-1",
                payload={"args": [payload], "kwargs": {}, "pass_task_id": True},
                context={
                    "error_code": "GPU_WORKER_RELEASE_FAILED",
                    "failure_message": "GPU 服务安全切换失败，任务未开始执行，请重新提交。",
                },
                error="GPU 服务安全切换失败，任务未开始执行，请重新提交。",
                message="GPU 服务安全切换失败，任务未开始执行，请重新提交。",
            )
            assert tts.reconcile_terminal_tts_project_failure(terminal_info) is True
            return task_id

    monkeypatch.setattr(tts, "require_sensitive_consent", lambda _request: "user-1")
    monkeypatch.setattr(tts, "require_project_mutable", lambda *_args: None)
    monkeypatch.setattr(tts, "project_service", FakeProjectService())
    monkeypatch.setattr(tts, "get_task_manager", lambda: ImmediateFailureTaskManager())
    monkeypatch.setattr(
        tts.voice_library_service,
        "get_entry",
        lambda *_args, **_kwargs: {"name": "测试音色", "referenceText": "参考文案"},
    )

    created = asyncio.run(route_handler(object(), request_payload))

    assert created.task_id == state["task_id"]
    assert state["status"] == "error"
    assert state["completed"] is False
    assert state["task_id"] == created.task_id


@pytest.mark.parametrize(
    ("route_handler", "request_payload"),
    [
        (
            tts.clone_voice_v2_from_library_task,
            tts.TTSLibraryRequestV2(
                voice_id="voice-1",
                text="测试配音",
                project_name="submit-failure-project",
            ),
        ),
        (
            tts.clone_voice_v3_from_library_task,
            tts.TTSLibraryRequestV3(
                voice_id="voice-1",
                text="测试配音",
                project_name="submit-failure-project",
            ),
        ),
    ],
)
@pytest.mark.parametrize("install_replacement", [False, True])
def test_clone_tts_submit_failure_rolls_back_only_its_own_processing_state(
    monkeypatch,
    route_handler,
    request_payload,
    install_replacement,
):
    state = {
        "task_id": "",
        "status": "draft",
        "source_text": "原草稿",
    }

    class FakeProjectService:
        @staticmethod
        def update_existing_step_in_transaction(_conn, _project_name, _step_key, updates, _user_id):
            state.clear()
            state.update(updates)

        @staticmethod
        def compare_and_update_step(_project_name, _step_key, **kwargs):
            assert kwargs["reconcile_task_id"] == ""
            assert kwargs["allowed_existing_task_statuses"] == ()
            if not all(state.get(key) == value for key, value in kwargs["expected_fields"].items()):
                return False, {"steps": {"step2_tts": dict(state)}}
            state.update(kwargs["updates"])
            return True, {"steps": {"step2_tts": dict(state)}}

    class RejectingTaskManager:
        @staticmethod
        def submit(*_args, **_kwargs):
            if install_replacement:
                state.update(
                    {
                        "task_id": "newtask00001",
                        "status": "processing",
                        "source_text": "新任务文案",
                    }
                )
            raise RuntimeError("task submission maintenance")

    monkeypatch.setattr(tts.uuid, "uuid4", lambda: SimpleNamespace(hex="oldtask00001"))
    monkeypatch.setattr(tts, "require_sensitive_consent", lambda _request: "user-1")
    monkeypatch.setattr(tts, "require_project_mutable", lambda *_args: None)
    monkeypatch.setattr(tts, "project_service", FakeProjectService())
    monkeypatch.setattr(tts, "get_task_manager", lambda: RejectingTaskManager())
    monkeypatch.setattr(
        tts.voice_library_service,
        "get_entry",
        lambda *_args, **_kwargs: {"name": "测试音色", "referenceText": "参考文案"},
    )

    with pytest.raises(tts.HTTPException, match="task submission maintenance"):
        asyncio.run(route_handler(object(), request_payload))

    if install_replacement:
        assert state["task_id"] == "newtask00001"
        assert state["status"] == "processing"
        assert state["source_text"] == "新任务文案"
    else:
        assert state == {
            "task_id": "",
            "status": "draft",
            "source_text": "原草稿",
        }


def test_direct_v3_reference_missing_text_is_transcribed_on_cpu(monkeypatch):
    calls = []
    monkeypatch.setattr(
        tts.voice_library_service,
        "transcribe_tts_reference_on_cpu",
        lambda path: calls.append(path) or "CPU 识别文案",
    )

    assert tts._prepare_direct_v3_reference_text("voice.wav", "") == "CPU 识别文案"
    assert calls == ["voice.wav"]
    assert tts._prepare_direct_v3_reference_text("voice.wav", "已有文案") == "已有文案"
    assert calls == ["voice.wav"]


@pytest.mark.parametrize(
    ("handler", "implementation", "require_reference_text"),
    [
        (tts._run_clone_voice_v2_library_task, "_run_clone_voice_v2_library_task_impl", False),
        (tts._run_clone_voice_v3_library_task, "_run_clone_voice_v3_library_task_impl", True),
    ],
)
def test_library_reference_is_guarded_before_tts_slot(
    monkeypatch,
    handler,
    implementation,
    require_reference_text,
):
    events = []
    safe_reference = {
        "audio_path": "safe.wav",
        "reference_text": "安全参考文案",
        "prepared_duration_seconds": 9.0,
        "reference_optimized": True,
    }

    monkeypatch.setattr(tts, "require_sensitive_consent_for_user", lambda _user_id: None)
    def fake_safe_reference(*_args, **kwargs):
        assert kwargs.get("require_reference_text", True) is require_reference_text
        events.append("guard")
        return safe_reference

    monkeypatch.setattr(tts.voice_library_service, "ensure_safe_tts_reference", fake_safe_reference)

    @contextmanager
    def fake_gpu_task(kind):
        events.append(f"enter:{kind}")
        yield
        events.append(f"exit:{kind}")

    def fake_impl(task_id, payload):
        events.append("implementation")
        assert task_id == "task-safe"
        assert payload["_safe_tts_reference"] is safe_reference
        return {"ok": True}

    monkeypatch.setattr(tts, "gpu_task", fake_gpu_task)
    monkeypatch.setattr(tts, implementation, fake_impl)

    assert handler("task-safe", {"voice_id": "voice-1", "user_id": "default_user"}) == {"ok": True}
    assert events == ["guard", "enter:tts", "implementation", "exit:tts"]


def test_cold_tts_model_load_writes_loading_and_ready_milestones(monkeypatch):
    from libs.voicevloning.indextts2 import inference_v2

    updates = []
    events = []
    loaded = object()
    monkeypatch.setattr(inference_v2, "_tts_v2_instance", None)
    monkeypatch.setattr(inference_v2, "_tts_v2_low_vram", None)

    def fake_loader(*, low_vram):
        inference_v2._tts_v2_instance = loaded
        inference_v2._tts_v2_low_vram = low_vram
        return loaded

    monkeypatch.setattr(inference_v2, "get_tts_v2_instance", fake_loader)
    monkeypatch.setattr(tts, "_update_task_progress", lambda *args, **kwargs: updates.append((args, kwargs)))
    monkeypatch.setattr(tts, "task_log", lambda stage, message, **kwargs: events.append((stage, message, kwargs)))

    assert tts._prepare_tts_model_for_task("task-v2", "indextts2", low_vram=True) is True

    assert [item[1]["message"] for item in updates] == [
        "正在加载语音模型（首次约需 30-60 秒）",
        "语音模型加载完成，开始生成配音",
    ]
    assert [event[0] for event in events] == ["加载模型", "模型就绪"]
    assert [event[2]["progress"] for event in events] == pytest.approx([0.10, 0.30])


def test_warm_tts_model_skips_loading_milestone(monkeypatch):
    from libs.voicevloning.indextts2 import inference_v2

    events = []
    monkeypatch.setattr(inference_v2, "_tts_v2_instance", object())
    monkeypatch.setattr(inference_v2, "_tts_v2_low_vram", True)
    monkeypatch.setattr(
        inference_v2,
        "get_tts_v2_instance",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("warm model must not reload")),
    )
    monkeypatch.setattr(tts, "_update_task_progress", lambda *args, **kwargs: None)
    monkeypatch.setattr(tts, "task_log", lambda stage, message, **kwargs: events.append((stage, message, kwargs)))

    assert tts._prepare_tts_model_for_task("task-v2", "indextts2", low_vram=True) is False
    assert [event[0] for event in events] == ["开始生成"]
    assert events[0][1] == "开始生成配音（该阶段约需 10-30 秒）"


def test_progress_callback_is_best_effort_when_task_state_write_fails(monkeypatch):
    class BrokenTaskManager:
        @staticmethod
        def _update_task(*args, **kwargs):
            raise RuntimeError("database is temporarily locked")

    monkeypatch.setattr(tts, "get_task_manager", lambda: BrokenTaskManager())

    callback = tts._build_tts_progress_callback("task-v2", show_progress_bar=True)
    callback(0.5, desc="diffusion inference 12/25")


def test_v2_task_uses_full_flow_progress_and_plain_language(monkeypatch, tmp_path):
    updates = []
    events = []

    def capture_update(task_id, progress=None, message="", next_message="", progress_visible=False):
        updates.append(
            {
                "progress": progress,
                "message": message,
                "next_message": next_message,
                "progress_visible": progress_visible,
            }
        )

    class FakeTTSService:
        @staticmethod
        def clone_voice_v2(**kwargs):
            kwargs["progress_callback"](0.0, desc="starting inference")
            kwargs["progress_callback"](0.5, desc="diffusion inference 12/25")
            kwargs["progress_callback"](1.0, desc="saving audio")
            return _write_test_wav(tmp_path / "v2.wav")

    def fake_prepare(task_id, engine, **kwargs):
        capture_update(task_id, 0.30, "语音模型加载完成，开始生成配音", "保存配音结果", True)
        events.append(("模型就绪", "语音模型加载完成，开始生成配音", {"progress": 0.30, "progress_visible": True}))
        return True

    monkeypatch.setattr(tts, "_update_task_progress", capture_update)
    monkeypatch.setattr(tts, "task_log", lambda stage, message, **kwargs: events.append((stage, message, kwargs)))
    monkeypatch.setattr(tts, "_prepare_tts_model_for_task", fake_prepare)
    monkeypatch.setattr(tts, "get_tts_service", lambda: FakeTTSService())
    monkeypatch.setattr(tts.voice_library_service, "get_audio_path", lambda *args, **kwargs: "voice.wav")

    tts._run_clone_voice_v2_library_task_impl(
        "task-v2",
        {
            "voice_id": "voice-1",
            "text": "测试配音",
            "speaking_speed": 1.0,
            "volume": 1.0,
            "emo_alpha": 1.0,
            "low_vram": True,
            "user_id": "default_user",
        },
    )

    progresses = [item["progress"] for item in updates if item["progress"] is not None]
    assert progresses == sorted(progresses)
    assert progresses[-2:] == pytest.approx([0.95, 0.98])
    assert all(item["progress_visible"] is True for item in updates)
    assert [event[2]["progress"] for event in events] == pytest.approx([0.05, 0.10, 0.30, 0.60, 0.95, 0.98])
    assert all(event[2]["progress_visible"] is True for event in events)
    assert not any(term in event[1] for event in events for term in ("OmniVoice", "diffusion", "speech synthesis"))


def test_v3_task_exposes_continuous_progress(monkeypatch, tmp_path):
    updates = []
    events = []
    clone_calls = []

    def capture_update(task_id, progress=None, message="", next_message="", progress_visible=False):
        updates.append(
            {
                "progress": progress,
                "message": message,
                "next_message": next_message,
                "progress_visible": progress_visible,
            }
        )

    class FakeTTSService:
        @staticmethod
        def clone_voice_v3(**kwargs):
            clone_calls.append(kwargs)
            kwargs["progress_callback"](0.05, desc="加载 OmniVoice 模型")
            kwargs["progress_callback"](0.28, desc="OmniVoice 模型推理中")
            kwargs["progress_callback"](0.95, desc="音频保存完成")
            return _write_test_wav(tmp_path / "v3.wav")

    def fake_prepare(task_id, engine, **kwargs):
        capture_update(task_id, 0.30, "语音模型加载完成，开始生成配音", "保存配音结果", True)
        events.append(("模型就绪", "语音模型加载完成，开始生成配音", {"progress": 0.30, "progress_visible": True}))
        return True

    monkeypatch.setattr(tts, "_update_task_progress", capture_update)
    monkeypatch.setattr(tts, "task_log", lambda stage, message, **kwargs: events.append((stage, message, kwargs)))
    monkeypatch.setattr(tts, "_prepare_tts_model_for_task", fake_prepare)
    monkeypatch.setattr(tts, "get_tts_service", lambda: FakeTTSService())
    monkeypatch.setattr(tts.voice_library_service, "get_entry", lambda *args, **kwargs: {"referenceText": "参考文案"})

    tts._run_clone_voice_v3_library_task_impl(
        "task-v3",
        {
            "voice_id": "voice-1",
            "text": "测试配音",
            "speed": 1.0,
            "volume": 1.0,
            "mode": "zero_shot",
            "language": "English",
            "user_id": "default_user",
            "_safe_tts_reference": {
                "audio_path": "voice-safe.wav",
                "reference_text": "安全参考文案",
                "prepared_duration_seconds": 9.0,
                "reference_optimized": True,
            },
        },
    )

    callback_updates = updates[3:6]
    assert [item["message"] for item in callback_updates] == [
        "正在准备音色参考",
        "正在生成配音 47%（该阶段约需 10-30 秒）",
        "正在保存配音结果",
    ]
    assert all(item["progress_visible"] is True for item in updates)
    assert clone_calls[0]["ref_audio_path"] == "voice-safe.wav"
    assert clone_calls[0]["prompt_text"] == "安全参考文案"
    assert clone_calls[0]["language"] is None
    assert [event[2]["progress"] for event in events] == pytest.approx([0.05, 0.10, 0.30, 0.468, 0.95, 0.98])
    assert all(event[2]["progress_visible"] is True for event in events)
    assert not any(term in event[1] for event in events for term in ("OmniVoice", "diffusion", "speech synthesis"))


def test_voice_reference_text_accepts_service_and_legacy_field_shapes():
    assert tts._voice_reference_text({"referenceText": "  服务字段  "}) == "服务字段"
    assert tts._voice_reference_text({"reference_text": "  旧字段  "}) == "旧字段"
    assert tts._voice_reference_text({}) == ""


def test_project_completion_event_is_not_written_when_project_finalize_fails(monkeypatch, tmp_path):
    updates = []
    events = []

    def capture_update(task_id, progress=None, message="", next_message="", progress_visible=False):
        updates.append(progress)

    class FakeTTSService:
        @staticmethod
        def clone_voice_v2(**kwargs):
            return str(tmp_path / "v2.wav")

    monkeypatch.setattr(tts, "_update_task_progress", capture_update)
    monkeypatch.setattr(tts, "task_log", lambda stage, message, **kwargs: events.append((stage, message)))
    monkeypatch.setattr(tts, "_prepare_tts_model_for_task", lambda *args, **kwargs: False)
    monkeypatch.setattr(tts, "get_tts_service", lambda: FakeTTSService())
    monkeypatch.setattr(tts.voice_library_service, "get_audio_path", lambda *args, **kwargs: "voice.wav")
    monkeypatch.setattr(tts, "_sync_generated_audio_to_project", lambda *args, **kwargs: tmp_path / "project.wav")
    monkeypatch.setattr(
        tts,
        "_finalize_tts_project_state",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("project state write failed")),
    )
    monkeypatch.setattr(tts, "_fail_tts_project_state", lambda *args, **kwargs: None)

    with pytest.raises(RuntimeError, match="project state write failed"):
        tts._run_clone_voice_v2_library_task_impl(
            "task-v2",
            {
                "voice_id": "voice-1",
                "text": "测试配音",
                "project_name": "project-1",
                "speaking_speed": 1.0,
                "volume": 1.0,
                "emo_alpha": 1.0,
                "low_vram": True,
                "user_id": "default_user",
            },
        )

    assert tts._TTS_RESULT_SAVED_PROGRESS not in updates
    assert not any(stage == "保存完成" or message == "配音已完成" for stage, message in events)
