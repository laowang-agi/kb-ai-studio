from app.api.task_manager import TaskInfo, TaskManager, TaskStatus


def test_public_technical_log_redacts_internal_identifiers_and_paths():
    raw = "\n".join(
        [
            "[2026-07-09T14:55:42+08:00] [任务][字幕识别生成] 开始 user=user_4323028425f04516b584235d657f3a8b 项目=0708 worker=gpu-1:1 - 正在生成字幕时间轴",
            "[SubtitleService] 输入: /app/backend/data/projects/_users/user_4323028425f04516b584235d657f3a8b-ee93e2bc/0708-b56e59e3/03_metahuman_video/metahuman_video.mp4",
            "[FasterWhisperTranscriber] 检测到GPU: NVIDIA GEFORCE RTX 3090",
            "[FasterWhisperTranscriber] download_root=/app/backend/models/faster-whisper",
            "[faster-whisper] Successfully loaded from /app/backend/models/faster-whisper/models--example/snapshots/abc123",
            "Authorization: Bearer abc.def.ghi",
            "api_key=sk-test-secret",
            "storage_state=/app/backend/data/browser/state.json",
            "[SubtitleService]   ASR原始段[0] 0.000-2.060: 各位领导、各位同事、大家好",
        ]
    )

    redacted = TaskManager._redact_public_technical_log(raw)

    assert "user_4323028425f04516b584235d657f3a8b" not in redacted
    assert "/app/backend/data" not in redacted
    assert "/app/backend/models" not in redacted
    assert "gpu-1:1" not in redacted
    assert "NVIDIA GEFORCE RTX 3090" not in redacted
    assert "abc.def.ghi" not in redacted
    assert "sk-test-secret" not in redacted
    assert "state.json" not in redacted
    assert "user=[用户:432302...3a8b]" in redacted
    assert "worker=[gpu-1]" in redacted
    assert "[项目文件]/0708/03_metahuman_video/metahuman_video.mp4" in redacted
    assert "检测到GPU: [GPU设备]" in redacted
    assert "Authorization: Bearer [redacted]" in redacted
    assert "api_key=[redacted]" in redacted
    assert "storage_state=[redacted]" in redacted
    assert "ASR原始段[0] 0.000-2.060: 各位领导、各位同事、大家好" in redacted


def test_public_technical_log_uses_username_when_available():
    raw = "开始 user=user_4323028425f04516b584235d657f3a8b worker=gpu-1:1"

    redacted = TaskManager._redact_public_technical_log(
        raw,
        user_labels={"user_4323028425f04516b584235d657f3a8b": "demo_user_01"},
    )

    assert "user_4323028425f04516b584235d657f3a8b" not in redacted
    assert "gpu-1:1" not in redacted
    assert "user=demo_user_01 [432302...3a8b]" in redacted
    assert "worker=[gpu-1]" in redacted


def test_user_progress_log_groups_tasks_with_plain_language_status():
    events = [
        {
            "task_id": "tts-task",
            "task_type": "tts_v2_library_clone",
            "event": "入队",
            "message": "等待后端开始处理",
            "level": "user",
            "fields": {"task_started_at": "2026-07-09T16:09:51+08:00"},
            "created_at": "2026-07-09T16:09:51+08:00",
        },
        {
            "task_id": "tts-task",
            "task_type": "tts_v2_library_clone",
            "event": "加载",
            "message": "音色和情感参考加载完成，开始模型推理",
            "level": "user",
            "fields": {"task_started_at": "2026-07-09T16:09:51+08:00"},
            "created_at": "2026-07-09T16:10:05+08:00",
        },
        {
            "task_id": "tts-task",
            "task_type": "tts_v2_library_clone",
            "event": "失败",
            "message": "音色文件不存在",
            "level": "user",
            "fields": {"task_started_at": "2026-07-09T16:09:51+08:00"},
            "created_at": "2026-07-09T16:10:25+08:00",
        },
        {
            "task_id": "subtitle-task",
            "task_type": "subtitle_generate",
            "event": "完成",
            "message": "字幕生成完成",
            "level": "user",
            "fields": {"task_started_at": "2026-07-09T16:01:00+08:00"},
            "created_at": "2026-07-09T16:02:00+08:00",
        },
    ]
    task_info_by_id = {
        "tts-task": TaskInfo(
            task_id="tts-task",
            task_type="tts_v2_library_clone",
            status=TaskStatus.FAILED,
            created_at="2026-07-09T16:09:51+08:00",
            progress=0.4,
            error="音色文件不存在",
        ),
        "subtitle-task": TaskInfo(
            task_id="subtitle-task",
            task_type="subtitle_generate",
            status=TaskStatus.COMPLETED,
            created_at="2026-07-09T16:01:00+08:00",
            progress=1.0,
        ),
    }

    formatted = TaskManager._format_user_progress_log(events, task_info_by_id=task_info_by_id)

    assert "最近有 1 个任务处理失败" in formatted
    assert "━━━━━━━━━━━━━━━━━━━━" in formatted
    assert "功能：配音生成" in formatted
    assert "任务：TTS 方案一配音" in formatted
    assert "处理失败" in formatted
    assert "失败原因：音色文件不存在" in formatted
    assert "建议处理：请重新选择音色后再试一次。" in formatted
    assert "已提交任务，正在排队等待" in formatted
    assert "16:09:51" in formatted
    assert "功能：字幕生成" in formatted
    assert "结果：字幕生成已完成，可以继续下一步。" in formatted


def test_user_progress_log_shows_percentage_when_progress_is_visible():
    events = [
        {
            "task_id": "tts-v3-task",
            "task_type": "tts_v3_library_clone",
            "event": "生成",
            "message": "正在生成配音",
            "level": "user",
            "fields": {"task_started_at": "2026-07-10T08:11:00+08:00"},
            "created_at": "2026-07-10T08:11:10+08:00",
        }
    ]
    task_info = TaskInfo(
        task_id="tts-v3-task",
        task_type="tts_v3_library_clone",
        status=TaskStatus.RUNNING,
        created_at="2026-07-10T08:11:00+08:00",
        progress=0.9,
        progress_visible=True,
        message="正在生成配音",
    )

    formatted = TaskManager._format_user_progress_log(
        events,
        task_info_by_id={"tts-v3-task": task_info},
    )

    assert "进度：90%" in formatted
    assert "当前状态：正在生成配音（90%）" in formatted


def test_user_progress_log_keeps_newest_tasks_but_renders_latest_at_bottom():
    events = []
    task_info_by_id = {}
    for index in range(1, 7):
        task_id = f"task-{index}"
        created_at = f"2026-07-10T08:{index:02d}:00+08:00"
        events.append(
            {
                "task_id": task_id,
                "task_type": "tts_v2_library_clone",
                "event": "完成",
                "message": f"第 {index} 个任务完成",
                "level": "user",
                "created_at": created_at,
            }
        )
        task_info_by_id[task_id] = TaskInfo(
            task_id=task_id,
            task_type="tts_v2_library_clone",
            status=TaskStatus.COMPLETED,
            created_at=created_at,
            progress=1.0,
        )

    formatted = TaskManager._format_user_progress_log(
        events,
        task_info_by_id=task_info_by_id,
        task_limit=5,
    )

    assert "第 1 个任务完成" not in formatted
    positions = [formatted.index(f"第 {index} 个任务完成") for index in range(2, 7)]
    assert positions == sorted(positions)


def test_running_current_status_prefers_live_task_message_over_stale_event():
    info = TaskInfo(
        task_id="tts-live",
        task_type="tts_v2_library_clone",
        status=TaskStatus.RUNNING,
        created_at="2026-07-10T12:00:00+08:00",
        progress=0.52,
        progress_visible=True,
        message="正在生成配音",
    )
    stale_event = {"message": "音色和情感参考准备完成"}

    current = TaskManager._current_user_progress_message("running", stale_event, info, "TTS 方案一配音")

    assert current == "正在生成配音（52%）"


def test_english_error_is_replaced_with_chinese_fallback_and_error_code():
    friendly = TaskManager._friendly_user_error("RuntimeError: model returned no audio")

    assert friendly.startswith("处理过程中出现异常，请稍后重试（错误码：")
    assert "model returned no audio" not in friendly


def test_framework_event_messages_distinguish_queue_start_and_failure(monkeypatch):
    recorded = []
    manager = TaskManager.__new__(TaskManager)
    monkeypatch.setattr(manager, "_persist_task_event_payload", lambda payload: recorded.append(payload))
    monkeypatch.setattr(manager, "_append_user_task_event_log", lambda payload: None)
    monkeypatch.setattr(manager, "_append_task_console_log", lambda payload: None)
    info = TaskInfo(
        task_id="task-events",
        task_type="tts_v2_library_clone",
        status=TaskStatus.PENDING,
        created_at="2026-07-10T12:00:00+08:00",
        message="等待后端开始处理",
        progress=0.02,
        progress_visible=True,
    )

    manager._record_task_event(info, "入队")
    info.status = TaskStatus.RUNNING
    manager._record_task_event(info, "开始")
    info.status = TaskStatus.FAILED
    info.error = "Voice library entry not found"
    manager._record_task_event(info, "失败")

    assert [item["message"] for item in recorded] == [
        "已提交任务，正在排队等待",
        "",
        "处理过程中出现异常，请稍后重试（错误码：VOICE_NOT_FOUND）",
    ]
    assert all("progress" in item["fields"] for item in recorded)
    assert recorded[0]["fields"]["progress_visible"] is True
