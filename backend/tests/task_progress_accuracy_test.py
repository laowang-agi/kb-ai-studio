from contextlib import nullcontext
import re

from app.api import task_manager as task_manager_module
from app.api.routers import material, publish, video_generation
from app.api.task_manager import TaskInfo, TaskManager, TaskStatus
from app.services import gpu_resource_manager


def test_gpu_slot_wait_emits_one_user_visible_event_after_five_seconds(monkeypatch):
    state = {"count_reads": 0}
    events = []

    class Cursor:
        def __init__(self, row=None, lastrowid=0):
            self._row = row
            self.lastrowid = lastrowid

        def fetchone(self):
            return self._row

        def fetchall(self):
            return []

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=()):
            if "SELECT COALESCE(SUM(memory_reservation_mb), 0)" in sql:
                return Cursor((0,))
            if "SELECT COUNT(*) FROM gpu_task_slots" in sql:
                state["count_reads"] += 1
                return Cursor((1 if state["count_reads"] == 1 else 0,))
            if "INSERT INTO gpu_task_slots" in sql:
                return Cursor(lastrowid=7)
            return Cursor()

    monotonic_values = iter([0.0, 6.0])
    monkeypatch.setattr(gpu_resource_manager, "get_connection", lambda: Connection())
    monkeypatch.setattr(gpu_resource_manager, "_gpu_index", lambda: "0")
    monkeypatch.setattr(gpu_resource_manager, "_gpu_slot_count", lambda: 1)
    monkeypatch.setattr(gpu_resource_manager, "_gpu_slot_lease_seconds", lambda: 900)
    monkeypatch.setattr(gpu_resource_manager, "_query_gpu_free_memory_mb", lambda: 24576)
    monkeypatch.setattr(gpu_resource_manager, "_current_task_id", lambda: "gpu-wait-task")
    monkeypatch.setattr(gpu_resource_manager, "monotonic", lambda: next(monotonic_values))
    monkeypatch.setattr(gpu_resource_manager.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(
        task_manager_module,
        "task_log",
        lambda stage, message, **kwargs: events.append((stage, message, kwargs)),
    )

    slot_id = gpu_resource_manager._acquire_persistent_gpu_slot("tts")

    assert slot_id == 7
    assert events == [
        (
            "资源排队",
            "正在排队等待 GPU 资源",
            {
                "fields": {"gpu_index": "0", "active_slots": 1, "slot_count": 1},
                "task_id": "gpu-wait-task",
            },
        )
    ]


def test_nonqueued_handler_cannot_overwrite_failed_status_with_completion(monkeypatch):
    manager = TaskManager.__new__(TaskManager)
    info = TaskInfo(
        task_id="nonqueued-failure",
        task_type="test",
        status=TaskStatus.PENDING,
        created_at="2026-07-10T12:00:00+08:00",
    )
    updates = []
    events = []

    def fake_update(task_id, **kwargs):
        updates.append(kwargs)
        if kwargs.get("status") is not None:
            info.status = kwargs["status"]
        return True

    def handler(task_id):
        fake_update(task_id, status=TaskStatus.FAILED, error="真实失败")
        events.append("失败")
        return {"success": False}

    monkeypatch.setattr(manager, "get", lambda task_id: info)
    monkeypatch.setattr(manager, "_update_task", fake_update)
    monkeypatch.setattr(manager, "_print_task_event", lambda task_id, event, detail="": events.append(event))
    monkeypatch.setattr(manager, "_capture_task_console_output", lambda task_id, user_id="": nullcontext())

    manager._run(info.task_id, handler, (), {}, pass_task_id=True)

    assert info.status == TaskStatus.FAILED
    assert events[-1] == "失败"
    assert "完成" not in events
    assert not any(update.get("status") == TaskStatus.COMPLETED for update in updates)


def test_metahuman_user_message_keeps_debug_parameters_only_in_fields(monkeypatch):
    events = []
    monkeypatch.setattr(
        video_generation,
        "task_log",
        lambda stage, message, **kwargs: events.append((stage, message, kwargs)),
    )

    video_generation._log_metahuman_progress(
        "task-1",
        "口型推理完成，output=metahuman_video.mp4，batch_size=16",
        user_message="口型推理完成",
        fields={"output": "metahuman_video.mp4", "batch_size": 16},
    )

    assert events[0][1] == "口型推理完成"
    assert "output=" not in events[0][1]
    assert "batch_size=" not in events[0][1]
    assert events[0][2]["fields"]["output"] == "metahuman_video.mp4"
    assert events[0][2]["fields"]["batch_size"] == 16


def test_material_progress_is_visible_and_model_details_stay_out_of_message(monkeypatch):
    updates = []
    events = []

    class Manager:
        @staticmethod
        def _update_task(task_id, **kwargs):
            updates.append((task_id, kwargs))

    monkeypatch.setattr(material, "get_task_manager", lambda: Manager())
    monkeypatch.setattr(material, "task_log", lambda stage, message, **kwargs: events.append((stage, message, kwargs)))
    callback = material._build_material_analyze_progress_callback("material-task")

    callback(0.30, "正在请求视觉模型：provider/internal-model")

    assert updates[0][1]["message"] == "正在识别素材内容"
    assert updates[0][1]["progress_visible"] is True
    assert events[0][1] == "正在识别素材 30%"
    assert "internal-model" not in events[0][1]
    assert events[0][2]["fields"]["detail"] == "正在请求视觉模型：provider/internal-model"


def test_publish_progress_is_visible(monkeypatch):
    updates = []

    class Manager:
        @staticmethod
        def _update_task(task_id, **kwargs):
            updates.append((task_id, kwargs))

    monkeypatch.setattr(publish, "get_task_manager", lambda: Manager())

    publish._update_publish_task_progress(
        "publish-task",
        {"current": 1, "total": 2, "stage": "account_start", "account_name": "测试账号"},
    )

    assert updates[0][1]["message"] == "正在发布到第 1/2 个账号：测试账号"
    assert updates[0][1]["progress_visible"] is True


def test_new_user_messages_pass_frontend_internal_detail_filter():
    messages = [
        "已提交任务，正在排队等待",
        "正在加载语音模型（首次约需 30-60 秒）",
        "语音模型加载完成，开始生成配音",
        "开始生成配音",
        "开始生成配音（该阶段约需 10-30 秒）",
        "正在生成配音 60%（第 1/3 段）",
        "配音生成完成，正在保存结果",
        "配音已完成",
        "正在准备声音参考",
        "正在生成配音（该阶段约需 10-30 秒）",
        "正在加载识别模型（首次约需 30 秒）",
        "正在对参考音频进行提纯降噪",
        "提纯完成，正在识别参考文本",
        "识别完成，音色已入库",
        "正在加载音频处理模型（首次约需 30 秒）",
        "正在对情感参考音频进行提纯降噪",
        "提纯完成，正在整理情感参考音频",
        "处理完成，情感参考已入库",
        "正在排队等待 GPU 资源",
        "正在检查素材信息",
        "正在识别素材内容",
        "正在整理素材识别结果",
        "正在识别素材 30%",
        "正在准备发布视频",
        "口播生成参数已确认",
        "开始口型推理",
        "口型推理完成",
        "开始替换视频背景",
        "背景替换完成",
        "口播生成任务开始",
        "口播生成出现异常",
        "上传音频口播任务开始",
        "上传音频口播生成出现异常",
        "正在准备视频和字幕参考",
        "正在提取视频声音",
        "正在识别视频语音",
        "语音识别完成，正在整理字幕时间轴",
        "字幕时间轴已整理完成，正在保存结果",
        "字幕已生成，可以继续设置样式",
        "正在准备视频、字幕和样式",
        "正在生成字幕画面",
        "正在生成字幕画面并合成视频",
        "字幕画面生成完成，正在合成字幕视频",
        "正在合成字幕视频 60%",
        "正在合成字幕视频 …",
        "字幕视频合成完成，正在保存结果",
        "字幕视频已生成",
        "正在准备视频和剪辑参数",
        "正在检查视频和剪辑设置",
        "静音片段处理完成",
        "剪辑处理完成，正在保存视频结果",
        "智能剪辑视频已生成",
        "正在准备视频和时间线参数",
        "正在识别语音并生成时间线",
        "时间线已生成，正在整理结果",
        "自定义画中画时间线已生成",
        "正在准备音频识别",
        "正在识别音频内容",
        "正在准备视频识别",
        "正在提取并识别视频声音",
        "正在解析分享链接",
        "链接解析完成，正在获取视频",
        "视频已获取，正在识别内容",
        "识别完成，正在整理原文",
        "原文已提取完成",
        "正在解析目标主页链接",
        "主页链接解析完成，正在获取账号信息",
        "账号信息获取完成，正在获取作品列表",
        "正在获取第 1/5 页作品",
        "作品获取完成，正在整理主页数据",
        "主页数据已整理完成",
        "正在准备视频和背景音乐设置",
        "正在从音乐库选择背景音乐",
        "正在把背景音乐合成到视频",
        "背景音乐合成完成，正在保存视频",
        "背景音乐视频已生成",
        "正在准备视频和封面设置",
        "正在生成封面并合成到视频",
        "封面合成完成，正在保存结果",
        "封面视频已生成",
        "正在准备文案和标题要求",
        "正在生成标题和选题",
        "标题生成完成，正在整理结果",
        "正在检查原文和目标语言",
        "正在翻译文案内容",
        "翻译完成，正在整理译文",
        "正在准备文案和检查规则",
        "正在检查文案中的风险词",
        "检查完成，正在整理风险提示",
        "正在准备解析参考视频",
        "参考文案已提取，正在分析表达风格",
        "风格分析完成，正在整理结果",
        "正在检查字幕样式和预览素材",
        "正在生成字幕模板预览",
        "预览生成完成，正在保存字幕模板",
    ]
    markers = [
        "batch_size",
        "bigvgan",
        "checkpoint",
        "cosyvoice",
        "cuda",
        "diffusion",
        "engine=",
        "exception",
        "gpt",
        "indextts",
        "latent",
        "model=",
        "omnivoice",
        "onnx",
        "output=",
        "provider",
        "stack trace",
        "traceback",
    ]

    def has_internal_detail(value: str) -> bool:
        lower = value.lower()
        return bool(
            re.search(r"[a-z]:[\\/]", value, re.IGNORECASE)
            or re.search(r"(?:^|\s)\\\\[^\s]+", value)
            or re.search(r"/(?:api|app|data|home|mnt|opt|root|tmp|usr|users|var|workspace)/", value, re.IGNORECASE)
            or re.search(r"https?://", value, re.IGNORECASE)
            or re.search(
                r"\.(?:bin|ckpt|dll|json|mp3|mp4|onnx|pt|pth|py|safetensors|so|wav|ya?ml)(?:\b|$)",
                value,
                re.IGNORECASE,
            )
            or any(marker in lower for marker in markers)
            or "模型文件" in value
        )

    assert [message for message in messages if has_internal_detail(message)] == []


def test_mixed_chinese_failure_with_technical_url_is_replaced_by_error_code():
    raw_error = "风格分析失败：CUDA driver 不可用，详情见 https://www.nvidia.com/driver-help"

    friendly = TaskManager._friendly_user_error(raw_error)

    assert friendly == "处理过程中出现异常，请稍后重试（错误码：TASK_FAILED）"
    assert "CUDA" not in friendly
    assert "nvidia.com" not in friendly


def test_plain_chinese_failure_remains_actionable():
    assert TaskManager._friendly_user_error("模型没有返回文案内容") == "模型没有返回文案内容"
