"""
应用设置模块
定义全局配置常量
"""
import json
import math
import os
import sqlite3
from pathlib import Path

from app.content_safety_models import (
    CONFIRMATION_CONTENT_SAFETY_MODEL,
    PRIMARY_CONTENT_SAFETY_MODEL,
)
from app.core.local_db import get_db_path
from app.core.sensitive_crypto import decrypt_sensitive_text


BACKEND_DIR = Path(__file__).resolve().parents[1]
APP_DIR = Path(__file__).resolve().parent
PROMPTS_DIR = APP_DIR / "prompts"
CONFIG_PATH = BACKEND_DIR / "config.json"
DOTENV_PATHS = (
    BACKEND_DIR / ".env",
    BACKEND_DIR.parent / ".env",
)


def _load_prompt_file(filename: str, fallback: str = "") -> str:
    path = PROMPTS_DIR / filename
    if not path.exists():
        return fallback
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return fallback


def _load_dotenv_values() -> dict[str, str]:
    values: dict[str, str] = {}
    for path in DOTENV_PATHS:
        if not path.exists():
            continue
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip("'\"")
    return values


def _load_config_values() -> dict:
    db_path = get_db_path()
    if db_path.exists():
        try:
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT payload_json FROM general_settings_configs WHERE user_id = ?",
                ("default_user",),
            ).fetchone()
            conn.close()
            if row and row["payload_json"]:
                payload = json.loads(decrypt_sensitive_text(row["payload_json"]))
                if isinstance(payload, dict):
                    return payload
        except (OSError, sqlite3.DatabaseError, json.JSONDecodeError):
            pass
    if not CONFIG_PATH.exists():
        return {}
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


DOTENV_VALUES = _load_dotenv_values()
CONFIG_VALUES = _load_config_values()


def _get_setting(*, env_keys: tuple[str, ...], config_keys: tuple[str, ...] = (), default: str) -> str:
    for key in env_keys:
        value = os.getenv(key)
        if value:
            return value
        value = DOTENV_VALUES.get(key)
        if value:
            return value

    for key in config_keys:
        value = CONFIG_VALUES.get(key)
        if value not in (None, ""):
            return str(value)

    return default


def _get_env_setting(*, env_keys: tuple[str, ...], default: str = "") -> str:
    for key in env_keys:
        value = os.getenv(key)
        if value:
            return value
        value = DOTENV_VALUES.get(key)
        if value:
            return value
    return default


def _parse_bool(value: str, default: bool = False) -> bool:
    normalized = str(value or "").strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return default


def _get_bool_setting(*, env_keys: tuple[str, ...], config_keys: tuple[str, ...] = (), default: bool) -> bool:
    return _parse_bool(
        _get_setting(env_keys=env_keys, config_keys=config_keys, default="true" if default else "false"),
        default,
    )


def _get_int_setting(
    *,
    env_keys: tuple[str, ...],
    config_keys: tuple[str, ...] = (),
    default: int,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    raw = _get_setting(env_keys=env_keys, config_keys=config_keys, default=str(default))
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        value = int(default)
    if minimum is not None:
        value = max(value, minimum)
    if maximum is not None:
        value = min(value, maximum)
    return value


def _get_float_setting(
    *,
    env_keys: tuple[str, ...],
    config_keys: tuple[str, ...] = (),
    default: float,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    raw = _get_setting(env_keys=env_keys, config_keys=config_keys, default=str(default))
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        value = float(default)
    if not math.isfinite(value):
        value = float(default)
    if minimum is not None:
        value = max(value, minimum)
    if maximum is not None:
        value = min(value, maximum)
    return value


LEGACY_TEXT_BASE_URLS = {"https://api.siliconflow.cn/v1"}
LEGACY_TEXT_MODELS = {"deepseek-ai/DeepSeek-V3", "qwen3-vl-flash", "GLM-4.6"}
DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEFAULT_DEEPSEEK_MODEL = "deepseek-v4-pro"
DEFAULT_PIP_MATCH_MODEL = "deepseek-v4-flash"


def _normalize_text_base_url(value: str) -> str:
    normalized = str(value or "").strip().rstrip("/")
    return DEFAULT_DEEPSEEK_BASE_URL if normalized in LEGACY_TEXT_BASE_URLS else (normalized or DEFAULT_DEEPSEEK_BASE_URL)


def _normalize_text_model(value: str, default_model: str = DEFAULT_DEEPSEEK_MODEL) -> str:
    normalized = str(value or "").strip()
    return default_model if normalized in LEGACY_TEXT_MODELS else (normalized or default_model)


class Settings:
    """应用设置"""

    SUBTITLE_FALLBACK_FONT_FAMILY: str = _get_setting(
        env_keys=("SUBTITLE_FALLBACK_FONT_FAMILY",),
        config_keys=("subtitle_fallback_font_family",),
        default="Alibaba PuHuiTi 3.0",
    )

    # S3 挂载路径（云存储挂载到本地的路径）
    # 生产环境: /mnt/s3/
    # 开发环境: data/ (本地目录)
    S3_MOUNT_PATH: str = "data"

    # 数字人存储路径
    DIGITAL_HUMAN_BASE_PATH: str = "data/digital_humans"

    # 项目存储路径
    PROJECT_BASE_PATH: str = "data/users"

    PROJECT_CLEANUP_ENABLED: bool = _get_bool_setting(
        env_keys=("PROJECT_CLEANUP_ENABLED",),
        config_keys=("project_cleanup_enabled",),
        default=False,
    )
    PROJECT_CLEANUP_RETENTION_DAYS: int = _get_int_setting(
        env_keys=("PROJECT_CLEANUP_RETENTION_DAYS",),
        config_keys=("project_cleanup_retention_days",),
        default=7,
        minimum=1,
    )
    PROJECT_CLEANUP_MODE: str = _get_setting(
        env_keys=("PROJECT_CLEANUP_MODE",),
        config_keys=("project_cleanup_mode",),
        default="compact",
    ).strip().lower()
    PROJECT_CLEANUP_INTERVAL_HOURS: int = _get_int_setting(
        env_keys=("PROJECT_CLEANUP_INTERVAL_HOURS",),
        config_keys=("project_cleanup_interval_hours",),
        default=24,
        minimum=1,
    )
    PROJECT_CLEANUP_STARTUP_DELAY_SECONDS: int = _get_int_setting(
        env_keys=("PROJECT_CLEANUP_STARTUP_DELAY_SECONDS",),
        config_keys=("project_cleanup_startup_delay_seconds",),
        default=60,
        minimum=0,
    )
    PROJECT_CLEANUP_API_APPLY_ENABLED: bool = _get_bool_setting(
        env_keys=("PROJECT_CLEANUP_API_APPLY_ENABLED",),
        config_keys=("project_cleanup_api_apply_enabled",),
        default=False,
    )

    CONTENT_SAFETY_ENABLED: bool = _get_bool_setting(
        env_keys=("CONTENT_SAFETY_ENABLED",),
        config_keys=("content_safety_enabled",),
        default=False,
    )
    CONTENT_SAFETY_MODEL: str = _get_setting(
        env_keys=("CONTENT_SAFETY_MODEL",),
        config_keys=("content_safety_model",),
        default=PRIMARY_CONTENT_SAFETY_MODEL.model_id,
    )
    CONTENT_SAFETY_MODEL_REVISION: str = _get_setting(
        env_keys=("CONTENT_SAFETY_MODEL_REVISION",),
        config_keys=("content_safety_model_revision",),
        default=PRIMARY_CONTENT_SAFETY_MODEL.revision,
    ).strip()
    CONTENT_SAFETY_DEVICE: str = _get_setting(
        env_keys=("CONTENT_SAFETY_DEVICE",),
        config_keys=("content_safety_device",),
        default="cpu",
    ).strip().lower()
    CONTENT_SAFETY_GPU_IDLE_RELEASE_SECONDS: int = _get_int_setting(
        env_keys=("CONTENT_SAFETY_GPU_IDLE_RELEASE_SECONDS",),
        config_keys=("content_safety_gpu_idle_release_seconds",),
        default=120,
        minimum=0,
        maximum=86400,
    )
    CONTENT_SAFETY_THRESHOLD: float = _get_float_setting(
        env_keys=("CONTENT_SAFETY_THRESHOLD",),
        config_keys=("content_safety_threshold",),
        default=0.024,
        minimum=0.0,
        maximum=1.0,
    )
    CONTENT_SAFETY_CONFIRMATION_MODEL: str = _get_setting(
        env_keys=("CONTENT_SAFETY_CONFIRMATION_MODEL",),
        config_keys=("content_safety_confirmation_model",),
        default=CONFIRMATION_CONTENT_SAFETY_MODEL.model_id,
    )
    CONTENT_SAFETY_CONFIRMATION_REVISION: str = _get_setting(
        env_keys=("CONTENT_SAFETY_CONFIRMATION_REVISION",),
        config_keys=("content_safety_confirmation_revision",),
        default=CONFIRMATION_CONTENT_SAFETY_MODEL.revision,
    ).strip()
    CONTENT_SAFETY_CONFIRMATION_THRESHOLD: float = _get_float_setting(
        env_keys=("CONTENT_SAFETY_CONFIRMATION_THRESHOLD",),
        config_keys=("content_safety_confirmation_threshold",),
        default=0.5,
        minimum=0.0,
        maximum=1.0,
    )
    CONTENT_SAFETY_CONFIRMATION_BATCH_SIZE: int = _get_int_setting(
        env_keys=("CONTENT_SAFETY_CONFIRMATION_BATCH_SIZE",),
        config_keys=("content_safety_confirmation_batch_size",),
        default=8,
        minimum=1,
        maximum=64,
    )
    CONTENT_SAFETY_SHORT_MAX_SECONDS: int = _get_int_setting(
        env_keys=("CONTENT_SAFETY_SHORT_MAX_SECONDS",),
        config_keys=("content_safety_short_max_seconds",),
        default=30,
        minimum=1,
    )
    CONTENT_SAFETY_MEDIUM_MAX_SECONDS: int = _get_int_setting(
        env_keys=("CONTENT_SAFETY_MEDIUM_MAX_SECONDS",),
        config_keys=("content_safety_medium_max_seconds",),
        default=180,
        minimum=1,
    )
    CONTENT_SAFETY_SHORT_FRAMES: int = _get_int_setting(
        env_keys=("CONTENT_SAFETY_SHORT_FRAMES",),
        config_keys=("content_safety_short_frames",),
        default=5,
        minimum=1,
        maximum=64,
    )
    CONTENT_SAFETY_MEDIUM_FRAMES: int = _get_int_setting(
        env_keys=("CONTENT_SAFETY_MEDIUM_FRAMES",),
        config_keys=("content_safety_medium_frames",),
        default=8,
        minimum=1,
        maximum=64,
    )
    CONTENT_SAFETY_LONG_FRAMES: int = _get_int_setting(
        env_keys=("CONTENT_SAFETY_LONG_FRAMES",),
        config_keys=("content_safety_long_frames",),
        default=12,
        minimum=1,
        maximum=96,
    )
    CONTENT_SAFETY_BATCH_SIZE: int = _get_int_setting(
        env_keys=("CONTENT_SAFETY_BATCH_SIZE",),
        config_keys=("content_safety_batch_size",),
        default=8,
        minimum=1,
        maximum=64,
    )

    # 缩略图尺寸
    THUMBNAIL_WIDTH: int = 320
    THUMBNAIL_HEIGHT: int = 180

    # ==================== LLM配置 ====================

    # DeepSeek API配置（用于文案仿写、标题生成等）
    SERVER_DEEPSEEK_API_KEY: str = _get_env_setting(
        env_keys=("DEEPSEEK_API_KEY", "LLM_API_KEY", "SILICONFLOW_API_KEY"),
        default="",
    )
    DEEPSEEK_API_KEY: str = SERVER_DEEPSEEK_API_KEY or _get_setting(
        env_keys=("DEEPSEEK_API_KEY", "LLM_API_KEY", "SILICONFLOW_API_KEY"),
        config_keys=("llm_api_key",),
        default="",
    )
    DEEPSEEK_BASE_URL: str = _normalize_text_base_url(
        _get_setting(
            env_keys=("DEEPSEEK_BASE_URL", "LLM_BASE_URL", "SILICONFLOW_BASE_URL"),
            config_keys=("llm_base_url",),
            default=DEFAULT_DEEPSEEK_BASE_URL,
        )
    )

    # 默认模型
    DEFAULT_TEXT_MODEL: str = _normalize_text_model(
        _get_setting(
            env_keys=("DEFAULT_TEXT_MODEL", "SELECTED_MODEL"),
            config_keys=("selected_model",),
            default=DEFAULT_DEEPSEEK_MODEL,
        )
    )
    FORBIDDEN_WORD_MODEL: str = _normalize_text_model(
        _get_setting(
            env_keys=("FORBIDDEN_WORD_MODEL",),
            config_keys=("forbidden_word_model",),
            default=DEFAULT_TEXT_MODEL,
        )
    )

    # ==================== 素材识别配置 ====================

    # API平台选择: "youyun" (优云智算)
    MATERIAL_PLATFORM: str = _get_setting(
        env_keys=("MATERIAL_PLATFORM", "MATERIAL_API_PLATFORM"),
        config_keys=("material_api_platform",),
        default="youyun",
    ).lower()

    # 优云智算配置
    SERVER_YOUYUN_API_KEY: str = _get_env_setting(
        env_keys=("YOUYUN_API_KEY",),
        default="",
    )
    YOUYUN_API_KEY: str = SERVER_YOUYUN_API_KEY or _get_setting(
        env_keys=("YOUYUN_API_KEY",),
        config_keys=("youyun_api_key",),
        default="",
    )
    YOUYUN_VISION_MODEL: str = _get_setting(
        env_keys=("YOUYUN_VISION_MODEL",),
        default="glm-5.3-flash",
    )
    YOUYUN_VISION_BASE_URL: str = _get_setting(
        env_keys=("YOUYUN_VISION_BASE_URL",),
        config_keys=("youyun_base_url",),
        default="https://api.modelverse.cn/v1/chat/completions",
    )

    # 画中画素材匹配模型
    PIP_MATCH_MODEL: str = _normalize_text_model(
        _get_setting(
            env_keys=("DEEPSEEK_PIP_MATCH_MODEL", "PIP_MATCH_MODEL", "YOUYUN_PIP_MATCH_MODEL"),
            config_keys=("deepseek_pip_match_model", "pip_match_model", "youyun_pip_match_model"),
            default=DEFAULT_PIP_MATCH_MODEL,
        ),
        DEFAULT_PIP_MATCH_MODEL,
    )

    # 素材识别提示词
    MATERIAL_ANALYSIS_PROMPT: str = """# Role
你是一个短视频素材库管理员。你的任务是精准描述上传的视频片段，以便剪辑师可以通过文字快速找到它。

# Task
请观看视频，并提取以下关键信息，以 JSON 格式输出。

# Output Format (JSON)
{
  "visual_description": "客观描述画面内容，包括主体、动作和环境。例如：'空旷的室内篮球场，灯光打在地板上，无人' 或 '特写镜头，一杯冰美式咖啡正在被搅拌'。",
  "keywords": ["核心名词1", "核心名词2", "动作词", "场景词"],
  "duration_sec": 4.5,
  "quality_check": "Pass",
  "text_ocr": "null"
}

# Requirements
1. **关键词至关重要**：如果画面里有猫，必须包含"猫"这个词；如果是篮球场，必须包含"篮球场"。
2. **描述要具体**：不要只写"风景"，要写"夕阳下的海边沙滩"。
3. 不要包含任何 Markdown 格式符号（如 ```），直接输出纯 JSON 字符串。"""

    # ==================== 标题话题生成配置 ====================

    # 标题话题生成默认提示词
    TITLE_TOPIC_PROMPT: str = _get_setting(
        env_keys=("TITLE_TOPIC_PROMPT",),
        config_keys=("title_topic_prompt",),
        default=_load_prompt_file("title_topic_default.txt"),
    )

    # ==================== 违禁词检测配置 ====================

    # 违禁词检测默认提示词（启动时从 backend/app/prompts/forbidden_words_default.txt 读取）
    FORBIDDEN_WORD_PROMPT: str = _get_setting(
        env_keys=("FORBIDDEN_WORD_PROMPT",),
        config_keys=("forbidden_word_prompt",),
        default=_load_prompt_file("forbidden_words_default.txt"),
    )

    # ==================== 翻译配置 ====================

    # V3 配音常用主语言。变量名保留 COSYVOICE3_* 以兼容旧配置和项目数据；
    # 实际方案二推理已切换到 OmniVoice。
    COSYVOICE3_TARGET_LANGUAGES: list[dict] = [
        {"code": "zh", "name": "中文"},
        {"code": "en", "name": "英文"},
        {"code": "ja", "name": "日语"},
        {"code": "ko", "name": "韩语"},
        {"code": "de", "name": "德语"},
        {"code": "es", "name": "西班牙语"},
        {"code": "fr", "name": "法语"},
        {"code": "it", "name": "意大利语"},
        {"code": "ru", "name": "俄语"},
    ]

    # 翻译指令默认提示词
    TRANSLATION_PROMPT: str = _get_setting(
        env_keys=("TRANSLATION_PROMPT",),
        config_keys=("translation_prompt",),
        default="""你是一位资深的多语言文案翻译专家，专门翻译短视频口播文案。

请将用户提供的文案翻译为指定的目标语言，严格遵循以下规则：

1. **语义守恒**：完整保留原文的核心信息、观点与论据，不增不减
2. **情绪守恒**：保留原文的语气、情感色彩、感染力与节奏感
3. **结构守恒**：保留段落划分、标点、句子结构的视觉节奏
4. **口播友好**：使用目标语言中自然、口语化、易于朗读的表达
5. **文化适配**：对原文中的成语 / 谚语 / 文化梗，用目标语言里语义最贴近的等价表达替换
6. **格式纯净**：直接输出翻译后的完整文案，禁止添加任何解释、引言、注释、Markdown 标记或元数据

仅返回翻译后的文案文本，不输出其他任何内容。""",
    )

    # ==================== 文案仿写配置 ====================

    # 文案仿写默认提示词
    REWRITE_PROMPT: str = _get_setting(
        env_keys=("REWRITE_PROMPT",),
        config_keys=("rewrite_prompt",),
        default=_load_prompt_file("rewrite_default.txt"),
    )


settings = Settings()
