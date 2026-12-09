"""
画中画处理模块
"""
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Optional, List, Dict, Any
import requests

from libs.voicevloning.multi_camera.video_utils import get_ffmpeg_path, get_ffprobe_path


PIP_DEFAULT_FPS = 25.0
PIP_SEAM_BRIDGE_SECONDS = 0.25
PIP_CONSECUTIVE_MAX_GAP_SECONDS = 0.8
PIP_SEMANTIC_GAP_EPSILON_SECONDS = 0.05
PIP_SUBTITLE_DEFAULT_MAX_CHARS = 16
PIP_SUBTITLE_DEFAULT_MAX_DURATION = 5.0


def _env_int(name: str, fallback: int) -> int:
    try:
        return int(str(os.getenv(name) or "").strip() or fallback)
    except (TypeError, ValueError):
        return fallback


def _env_float(name: str, fallback: float) -> float:
    try:
        return float(str(os.getenv(name) or "").strip() or fallback)
    except (TypeError, ValueError):
        return fallback


def _parse_frame_rate(value: Optional[str], default: float = PIP_DEFAULT_FPS) -> float:
    try:
        if not value:
            return default
        if "/" in value:
            numerator, denominator = value.split("/", 1)
            denominator_value = float(denominator)
            if denominator_value == 0:
                return default
            fps = float(numerator) / denominator_value
        else:
            fps = float(value)
        if 1 <= fps <= 120:
            return fps
    except Exception:
        pass
    return default


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _optional_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _segment_order(value: Any) -> Optional[int]:
    raw = str(value or "").strip()
    match = re.search(r"^seg[_-]?(\d+)(?:\D|$)", raw)
    if not match:
        match = re.search(r"(\d+)$", raw)
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


def _normalize_pip_position(value: Any) -> str:
    raw = str(value or "").strip().lower()
    if raw in {"top", "upper", "上", "上方"}:
        return "top"
    if raw in {"bottom", "lower", "下", "下方"}:
        return "bottom"
    return "center"


def _pip_overlay_y_expr(position: Any) -> str:
    normalized = _normalize_pip_position(position)
    if normalized == "top":
        return "0"
    if normalized == "bottom":
        return "H-h"
    return "(H-h)/2"


def _parse_srt_timestamp(value: str) -> Optional[float]:
    match = re.match(r"^\s*(\d+):(\d+):(\d+)[,.](\d+)\s*$", str(value or ""))
    if not match:
        return None
    hours, minutes, seconds, millis = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + int(seconds) + int(millis[:3].ljust(3, "0")) / 1000


def _parse_srt_segment_index(srt_content: str) -> List[Dict[str, float]]:
    segments: List[Dict[str, float]] = []
    pattern = re.compile(
        r"(?m)^\s*(\d+)\s*\n\s*"
        r"(\d+:\d+:\d+[,.]\d+)\s*-->\s*(\d+:\d+:\d+[,.]\d+)"
    )
    for match in pattern.finditer(srt_content or ""):
        start = _parse_srt_timestamp(match.group(2))
        end = _parse_srt_timestamp(match.group(3))
        if start is None or end is None or end < start:
            continue
        segments.append({"index": int(match.group(1)), "start": start, "end": end})
    return segments


def _resolve_srt_segment_id(start: float, segments: List[Dict[str, float]]) -> str:
    if not segments:
        return ""
    for segment in segments:
        if segment["start"] - 0.001 <= start <= segment["end"] + 0.001:
            return f"seg_{int(segment['index'])}"
    nearest = min(segments, key=lambda item: abs(float(item["start"]) - start))
    return f"seg_{int(nearest['index'])}"


def _srt_gap_after_by_id(segments: List[Dict[str, float]]) -> Dict[str, float]:
    gaps: Dict[str, float] = {}
    for index, segment in enumerate(segments):
        if index + 1 >= len(segments):
            continue
        gap_after = max(float(segments[index + 1]["start"]) - float(segment["end"]), 0.0)
        gaps[f"seg_{int(segment['index'])}"] = gap_after
    return gaps


def _prepare_pip_segments(valid_matches: List[Dict], frame_interval: float) -> List[Dict]:
    prepared = []
    for item in valid_matches:
        match = item.get("match") or {}
        start = max(0.0, _to_float(match.get("start"), 0.0))
        end = _to_float(match.get("end"), start)
        if end <= start:
            continue
        prepared.append({
            **item,
            "_pip_start": start,
            "_pip_end": end,
            "_pip_has_prev": False,
            "_pip_has_next": False,
        })

    prepared.sort(key=lambda item: (item["_pip_start"], item["_pip_end"]))

    # FFmpeg overlay inputs can land a frame later than the segment boundary when
    # ASR timestamps are not aligned to the output frame grid. Keep the previous
    # PIP visible for a few frames so adjacent segments do not flash back
    # to the base video between two long-enough materials.
    seam_pad = min(max(frame_interval * 3.0, 0.08), 0.18)
    for index in range(len(prepared) - 1):
        current = prepared[index]
        next_item = prepared[index + 1]
        gap = next_item["_pip_start"] - current["_pip_end"]
        current_match = current.get("match") or {}
        next_match = next_item.get("match") or {}
        current_semantic_gap = _optional_float(current_match.get("gap_after"))
        has_real_semantic_gap = (
            current_semantic_gap is not None
            and current_semantic_gap > PIP_SEMANTIC_GAP_EPSILON_SECONDS
            and gap > PIP_SEAM_BRIDGE_SECONDS
        )
        current_order = _segment_order(current_match.get("segment_id"))
        next_order = _segment_order(next_match.get("segment_id"))
        is_consecutive_segment_pair = (
            current_order is not None
            and next_order is not None
            and next_order == current_order + 1
        )
        bridge_gap = (
            not has_real_semantic_gap
            and -PIP_SEAM_BRIDGE_SECONDS <= gap <= PIP_SEAM_BRIDGE_SECONDS
        )
        consecutive_short_gap = (
            is_consecutive_segment_pair
            and not has_real_semantic_gap
            and -PIP_SEAM_BRIDGE_SECONDS <= gap <= PIP_CONSECUTIVE_MAX_GAP_SECONDS
        )
        if consecutive_short_gap or bridge_gap:
            current["_pip_has_next"] = True
            next_item["_pip_has_prev"] = True
            current["_pip_end"] = max(current["_pip_end"], next_item["_pip_start"] + seam_pad)

    return prepared


def _get_video_duration_seconds(video_path: str) -> float:
    probe_cmd = [
        get_ffprobe_path(),
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        video_path,
    ]
    try:
        result = subprocess.run(probe_cmd, capture_output=True, timeout=30)
        return float((result.stdout or b"").decode("utf-8", errors="ignore").strip())
    except Exception:
        return 0.0


def generate_srt_and_segments_for_video(
    video_path: str,
    output_dir: Path,
    transcriber,
    progress_callback: Optional[callable] = None
) -> Dict[str, Any]:
    """
    对视频进行ASR识别，生成SRT字幕文件

    Args:
        video_path: 视频文件路径
        output_dir: 输出目录
        transcriber: FasterWhisper转录器实例
        progress_callback: 进度回调

    Returns:
        包含 SRT 路径和真实分段信息的字典
    """
    from libs.kb_utils.subtitle_generator import SubtitleGenerator, extract_audio_from_video

    try:
        video_path_obj = Path(video_path)
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        # 提取音频
        print("[画中画] 正在提取音频进行ASR识别...")
        if progress_callback:
            progress_callback(0.1, "提取音频...")

        temp_audio_dir = Path("temp_audio")
        temp_audio_dir.mkdir(parents=True, exist_ok=True)
        audio_path = temp_audio_dir / f"{video_path_obj.stem}_for_pip.wav"
        audio_path = extract_audio_from_video(str(video_path), str(audio_path))

        # ASR识别
        print("[画中画] 正在进行语音识别...")
        if progress_callback:
            progress_callback(0.3, "语音识别中...")

        result = transcriber.transcribe_with_timestamps(
            str(audio_path),
            language="zh",
            initial_prompt="以下是普通话的句子。"
        )

        segment_entries = result.get("segments", []) if result else []
        if not segment_entries:
            print("[画中画] ASR识别失败，无法生成SRT")
            return {"srt_path": None, "segments": []}

        # 生成SRT
        print(f"[画中画] 识别到 {len(segment_entries)} 个片段，生成SRT...")
        if progress_callback:
            progress_callback(0.5, "生成SRT文件...")

        srt_path = output_dir / f"{video_path_obj.stem}.srt"
        generator = SubtitleGenerator()
        srt_file = generator.generate_srt_file(
            segment_entries,
            str(srt_path),
            max_chars=max(8, _env_int("SUBTITLE_DISPLAY_MAX_CHARS", PIP_SUBTITLE_DEFAULT_MAX_CHARS)),
            max_duration=max(1.0, _env_float("SUBTITLE_DISPLAY_MAX_DURATION", PIP_SUBTITLE_DEFAULT_MAX_DURATION)),
            remove_punctuation=True
        )

        # 清理临时音频
        try:
            Path(audio_path).unlink()
        except:
            pass

        print(f"[画中画] SRT文件生成完成: {srt_file}")
        return {"srt_path": srt_file, "segments": segment_entries}

    except Exception as e:
        print(f"[画中画] 生成SRT失败: {e}")
        import traceback
        traceback.print_exc()
        return {"srt_path": None, "segments": []}


def generate_srt_for_video(
    video_path: str,
    output_dir: Path,
    transcriber,
    progress_callback: Optional[callable] = None
) -> Optional[str]:
    result = generate_srt_and_segments_for_video(video_path, output_dir, transcriber, progress_callback)
    return result.get("srt_path")


def match_materials_with_llm(
    srt_path: str,
    materials_info: List[Dict],
    api_key: str,
    model: str = "deepseek-v4-flash",
    deep_match: bool = False,
    platform: str = "deepseek"
) -> List[Dict]:
    """
    使用大模型匹配素材和字幕时间点

    Args:
        srt_path: SRT字幕文件路径
        materials_info: 素材信息列表
        api_key: API密钥
        model: 模型名称
        deep_match: 是否启用深度匹配（thinking模式）
        platform: API平台 (deepseek)

    Returns:
        匹配结果列表: [{"start": 1.0, "end": 4.0, "material_id": "mat_xxx"}, ...]
    """
    # 读取SRT文件
    srt_content = Path(srt_path).read_text(encoding="utf-8")
    srt_segments = _parse_srt_segment_index(srt_content)
    srt_gap_after_by_id = _srt_gap_after_by_id(srt_segments)

    if not materials_info:
        print("[画中画] 没有已识别的素材")
        return []

    # 内置提示词
    default_prompt = """# Role
你是一位具有极高逻辑素养的专业视频剪辑导演。你的核心能力是理解文案的情绪流向、叙事逻辑以及声画同步率。

# Goal
阅读主视频字幕（Script_SRT）和素材库（Asset_Library），输出一份精确的剪辑清单（Edit Decision List）。

# 执行流程与状态管理
在生成最终JSON之前，你必须在内部执行以下步骤：
1. 按时间顺序遍历所有SRT条目。
2. 维护一个名为 "timeline_state" 的内部变量，它记录当前可用于插入素材的最早时间点。初始值为 "00:00:00,000"。
3. 每当一个素材被决定插入时：
   a. 确定理论插入时间 `proposed_start_time`：该时间点必须是 目标关键词所在SRT条目的 `Start Time`，这是"名词即现原则"的最高指令，不可受句子内部语流影响。
   b. 确定其实际插入时间 `actual_start_time`，该时间必须等于 `max(proposed_start_time, timeline_state)`。
   c. 更新 `timeline_state` 为 `actual_start_time + 素材时长`。这个新的 `timeline_state` 将是下一个决策的最早可用时间。
4. 严格遵循Output Format：`reasoning` 字段必须严格按照 `情绪判断:`、`冲突检查:`、`匹配逻辑:` 的三段式模板生成，缺少任何一段都视为无效输出。

# Universal Logic Rules (通用逻辑规则 - 必须严格执行)

1. 情感与时态对齐 - [最高优先级]
痛点回避原则：当文案在描述负面现状、过去的错误、遇到的麻烦或反面教材时（例如："以前总是出错"、"很多产品都不行"、"虽然看着好看但不好用"），严禁插入展示"完美状态"、"产品特写"或"成功结果"的素材。
归因陷阱:
警惕原因分析：当文案在解释"为什么会出问题"时（例如："是因为颗粒形状太怪"、"是因为材质不透气"），这依然属于负面描述。
禁忌：千万不要因为文案里提到了"颗粒"或"材质"，就插入本产品完美的"颗粒特写"或"材质特写"。必须等到文案明确提出"改进方案"或"新产品"后才能插入。
解决方案匹配：高光素材必须匹配正面转折、解决方案提出或当前优势的时间段。
负面语境标识词库：除上述例子外，"但"、"然而"、"可惜"、"要是还不行"、"结果却"、"问题出在" 等词汇引导的句子，均视为未解决的负面语境，必须回避所有积极画面。

2. 对齐精度与冲突熔断 - [关键逻辑]
名词即现原则：如果素材是用来展示文案中提到的具体物体，插入时间点必须是该物体名称所在的句子开始时间。拒绝滞后。
冲突熔断：情绪优先锁:
核心指令："情绪对齐"优先级永远高于"名词对齐"。
执行步骤：
首先，判断当前句子的 情绪 Polarity (正面/负面)。
若为负面，立即触发熔断。任何以"名词即现"为理由的插入请求均被无条件否决。
若为正面，再启动"名词即现"逻辑。
逻辑锁（案例强化）：文案出现"这款粮的颗粒让小型犬咀嚼困难"（负面） -> 即使素材有"颗粒"特写 -> 禁止插入。文案出现"换了小颗粒配方，第二天就正常进食了"（正面转折） -> 此时可以插入"小颗粒"特写。

3. 强关联与属性排他
属性排他原则：
当文案明确限定了具体细分品类（如"小型犬"、"博美"），严禁插入特征明显冲突的素材（如"哈士奇"、"大型犬"）。
Action: 如果素材库里没有符合该细分品类的画面，请直接放弃插入（输出空），不要为了凑数而强行插入品种不符的画面。

4. 完整播放与节奏
完整播放：一旦决定使用，默认播放其完整时长。
节奏控制：素材间尽量保留 3-5 秒留白。
连招特例：如果文案密集介绍且两个素材的理论间隔 < 2秒，忽略留白规则，执行无缝衔接。

# Inputs
1. [Script_SRT]:
{srt_content}

2. [Asset_Library]:
{materials_info}

# Output Format
请仅输出一个 JSON 列表。不需要输出结束时间（因为默认按素材全长播放）。如果没有合适的匹配，输出空列表 []。

[
  {
    "asset_id": "素材ID",
    "insert_start_time": "HH:MM:SS,mmm",
    "asset_duration": 5.5,
    "reasoning": "情绪判断: ... 冲突检查: ... 匹配逻辑: ..."
  }
]"""

    # 替换占位符
    prompt = default_prompt.replace("{srt_content}", srt_content).replace(
        "{materials_info}", json.dumps(materials_info, ensure_ascii=False, indent=2)
    )

    # 画中画素材匹配统一走 DeepSeek 官方。
    platform = "deepseek"
    url = "https://api.deepseek.com/chat/completions"

    print(f"[画中画] 使用平台: DeepSeek 官方, 模型: {model}")

    try:
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json"
        }
        max_tokens = 32768
        data = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "temperature": 1,
            "top_p": 0.95
        }
        if deep_match:
            data["thinking"] = {"type": "enabled"}

        print(f"[画中画] 调用大模型进行匹配分析...")
        print(f"[画中画] 深度匹配: {deep_match}")
        print(f"[画中画] 素材数量: {len(materials_info)}")
        print(f"[画中画] SRT内容长度: {len(srt_content)} 字符")

        response = requests.post(url, headers=headers, json=data, timeout=180)

        if response.status_code != 200:
            print(f"[画中画] API调用失败: {response.status_code} - {response.text}")
            return []

        result = response.json()
        content = result.get("choices", [{}])[0].get("message", {}).get("content", "")

        print(f"[画中画] 大模型返回内容:")
        print(content[:500] if len(content) > 500 else content)

        # 解析JSON
        json_match = re.search(r'\[[\s\S]*\]', content)
        if json_match:
            raw_matches = json.loads(json_match.group())
            print(f"[画中画] 解析到 {len(raw_matches)} 个匹配点:")

            # 转换新格式到旧格式
            matches = []
            for i, m in enumerate(raw_matches):
                # 获取素材ID
                material_id = m.get('asset_id') or m.get('material_id')

                # 获取开始时间
                if 'insert_start_time' in m:
                    time_str = m['insert_start_time']
                    try:
                        time_str = time_str.replace(',', '.')
                        parts = time_str.split(':')
                        if len(parts) == 3:
                            h, mi, s = parts
                            start = int(h) * 3600 + int(mi) * 60 + float(s)
                        elif len(parts) == 2:
                            mi, s = parts
                            start = int(mi) * 60 + float(s)
                        else:
                            start = float(time_str)
                    except:
                        start = 0
                else:
                    start = m.get('start', 0)

                # 获取结束时间
                if 'asset_duration' in m:
                    duration = float(m.get('asset_duration', 0))
                    end = start + duration
                else:
                    end = m.get('end', start + 5)

                segment_id = _resolve_srt_segment_id(start, srt_segments)
                converted = {
                    'segment_id': segment_id,
                    'material_id': material_id,
                    'start': start,
                    'end': end
                }
                if segment_id in srt_gap_after_by_id:
                    converted['gap_after'] = srt_gap_after_by_id[segment_id]
                matches.append(converted)

                reasoning = m.get('reasoning', '')
                print(f"  [{i+1}] start={start:.2f}s, end={end:.2f}s, material_id={material_id}")
                if reasoning:
                    print(f"       理由: {reasoning[:100]}...")

            return matches
        else:
            print(f"[画中画] 无法解析大模型返回")
            return []

    except requests.exceptions.Timeout:
        print(f"[画中画] 大模型连接超时")
        return []
    except Exception as e:
        print(f"[画中画] 大模型匹配失败: {e}")
        import traceback
        traceback.print_exc()
        return []


def apply_pip_to_video(
    video_path: str,
    matches: List[Dict],
    materials_dir: Path,
    output_path: str,
    progress_callback: Optional[callable] = None
) -> Optional[str]:
    """
    使用FFmpeg将画中画素材叠加到视频

    Args:
        video_path: 主视频路径
        matches: 匹配结果列表
        materials_dir: 素材目录
        output_path: 输出视频路径
        progress_callback: 进度回调

    Returns:
        输出视频路径，失败返回None
    """
    if not matches:
        print("[画中画] 没有匹配结果，跳过画中画处理")
        return None

    # 获取主视频信息
    probe_cmd = [
        get_ffprobe_path(), "-v", "quiet", "-print_format", "json",
        "-show_streams", video_path
    ]

    try:
        probe_result = subprocess.run(probe_cmd, capture_output=True, timeout=30)
        video_info = json.loads(probe_result.stdout.decode('utf-8', errors='ignore'))
        video_stream = next((s for s in video_info["streams"] if s["codec_type"] == "video"), None)
        if not video_stream:
            print("[画中画] 无法获取视频信息")
            return None
        main_width = int(video_stream["width"])
        main_height = int(video_stream["height"])
        main_fps = _parse_frame_rate(video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate"))
        print(f"[画中画] 主视频尺寸: {main_width}x{main_height}")
    except Exception as e:
        print(f"[画中画] 获取视频信息失败: {e}")
        return None

    # 验证素材并收集有效匹配
    valid_matches = []
    for match in matches:
        material_id = str(match.get("material_id") or "").strip()
        material_path_value = str(match.get("material_path") or "").strip()
        if material_path_value:
            material_path = Path(material_path_value)
        elif material_id:
            material_path = materials_dir / material_id / "video.mp4"
        else:
            print(f"[画中画] 跳过缺少素材ID的匹配: {match}")
            continue

        if not material_path.exists():
            print(f"[画中画] 素材文件不存在: {material_path}")
            continue

        valid_matches.append({
            "match": match,
            "path": str(material_path),
            "duration": _get_video_duration_seconds(str(material_path)),
        })

    if not valid_matches:
        print("[画中画] 没有有效的素材匹配")
        return None

    print(f"[画中画] 开始合成，共 {len(valid_matches)} 个画中画片段...")
    if progress_callback:
        progress_callback(0.6, "准备合成画中画...")

    frame_interval = 1.0 / main_fps if main_fps > 0 else 1.0 / PIP_DEFAULT_FPS
    valid_matches = _prepare_pip_segments(valid_matches, frame_interval)
    if not valid_matches:
        print("[画中画] 没有有效的素材匹配")
        return None

    # 分批处理，避免单个FFmpeg命令过于复杂
    BATCH_SIZE = 3
    current_video = video_path
    temp_dir = Path(output_path).parent / "temp_pip"
    temp_dir.mkdir(exist_ok=True)

    try:
        # 分批处理
        for batch_idx in range(0, len(valid_matches), BATCH_SIZE):
            batch = valid_matches[batch_idx:batch_idx + BATCH_SIZE]
            is_last_batch = (batch_idx + BATCH_SIZE) >= len(valid_matches)

            batch_output = str(output_path) if is_last_batch else str(temp_dir / f"batch_{batch_idx}.mp4")

            # 构建这批的FFmpeg命令
            inputs = ["-i", current_video]
            filter_parts = []
            overlay_chain = "[0:v]"
            prepared_batch = []

            # 添加这批的素材输入
            for item in batch:
                start = item["_pip_start"]
                requested_end = item["_pip_end"]
                requested_duration = requested_end - start
                material_duration = float(item.get("duration") or 0)
                duration = requested_duration
                if material_duration > 0:
                    duration = min(requested_duration, material_duration)
                if duration <= 0:
                    continue
                end = start + duration
                prepared_batch.append({
                    "path": item["path"],
                    "start": start,
                    "end": end,
                    "duration": duration,
                    "pip_position": _normalize_pip_position((item.get("match") or {}).get("pip_position") or (item.get("match") or {}).get("position")),
                    "fade_in": not item.get("_pip_has_prev"),
                    "fade_out": not item.get("_pip_has_next"),
                })

            if not prepared_batch:
                continue

            for i, item in enumerate(prepared_batch):
                start = item["start"]
                end = item["end"]
                duration = item["duration"]
                inputs.extend(["-i", item["path"]])

                # 淡入淡出时长
                fade_duration = min(0.1, duration * 0.1)
                fade_in_duration = fade_duration if item["fade_in"] else 0.0
                fade_out_duration = fade_duration if item["fade_out"] else 0.0

                # 按主视频宽度缩放，保持原比例，垂直居中叠加
                scale_filter = (
                    f"[{i+1}:v]"
                    f"fps={main_fps},"
                    f"trim=start=0:end={duration},"
                    f"setpts=PTS-STARTPTS+{start}/TB,"
                    f"scale={main_width}:-1,"
                    f"setsar=1,"
                    f"format=yuva420p"
                )
                if fade_in_duration > 0:
                    scale_filter += f",fade=t=in:st={start}:d={fade_in_duration}:alpha=1"
                if fade_out_duration > 0:
                    fade_out_start = max(duration - fade_out_duration, 0)
                    scale_filter += f",fade=t=out:st={start + fade_out_start}:d={fade_out_duration}:alpha=1"
                scale_filter += f"[pip{i}]"
                filter_parts.append(scale_filter)

                overlay_y = _pip_overlay_y_expr(item.get("pip_position"))
                overlay_filter = (
                    f"{overlay_chain}[pip{i}]overlay=0:{overlay_y}:"
                    f"enable='between(t,{start},{end})':eof_action=pass:repeatlast=0[out{i}]"
                )
                filter_parts.append(overlay_filter)
                overlay_chain = f"[out{i}]"

            # 构建命令
            filter_complex = ";".join(filter_parts)
            cmd = [
                get_ffmpeg_path(), "-y",
                "-threads", "0",
            ] + inputs + [
                "-filter_complex", filter_complex,
                "-map", overlay_chain,
                "-map", "0:a?",
                "-c:v", "libx264",
                "-preset", "ultrafast",
                "-pix_fmt", "yuv420p",
                "-tune", "zerolatency",
                "-crf", "15",
                "-c:a", "aac",
                "-b:a", "160k",
                "-movflags", "+faststart",
                batch_output
            ]

            print(f"[画中画] 处理第 {batch_idx//BATCH_SIZE + 1} 批，共 {len(batch)} 个片段")

            # 执行命令
            result = subprocess.run(cmd, capture_output=True, timeout=180)
            if result.returncode != 0:
                stderr = result.stderr.decode('utf-8', errors='ignore')
                print(f"[画中画] FFmpeg错误（批次 {batch_idx//BATCH_SIZE + 1}）: {stderr[-800:]}")
                if batch_idx > 0:
                    return current_video
                else:
                    return None

            # 更新当前视频路径
            current_video = batch_output

            # 更新进度
            if progress_callback:
                progress_val = 0.6 + (0.4 * (batch_idx + BATCH_SIZE) / len(valid_matches))
                progress_callback(progress_val, f"合成画中画...({batch_idx//BATCH_SIZE + 1}/{(len(valid_matches)-1)//BATCH_SIZE + 1})")

            # 清理临时文件
            if not is_last_batch and batch_idx > 0:
                try:
                    Path(temp_dir / f"batch_{batch_idx-BATCH_SIZE}.mp4").unlink(missing_ok=True)
                except:
                    pass

        # 清理临时目录
        try:
            import shutil
            shutil.rmtree(temp_dir, ignore_errors=True)
        except:
            pass

        print(f"[画中画] 合成完成: {output_path}")
        return output_path

    except subprocess.TimeoutExpired:
        print(f"[画中画] 处理超时")
        try:
            import shutil
            shutil.rmtree(temp_dir, ignore_errors=True)
        except:
            pass
        if current_video != video_path and Path(current_video).exists():
            import shutil
            shutil.copy2(current_video, output_path)
            return output_path
        return None

    except Exception as e:
        print(f"[画中画] 合成失败: {e}")
        import traceback
        traceback.print_exc()
        try:
            import shutil
            shutil.rmtree(temp_dir, ignore_errors=True)
        except:
            pass
        return None
