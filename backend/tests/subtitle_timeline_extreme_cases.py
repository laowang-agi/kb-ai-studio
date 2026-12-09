"""Extreme subtitle timeline cases.

Run directly:

    python backend/tests/subtitle_timeline_extreme_cases.py

The cases intentionally use Chinese copy because the failures we care about
are Chinese sentence splitting, semantic boundaries, and display cue wrapping.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(BACKEND_DIR / "libs"))

from app.services.subtitle_timeline_service import SubtitleTimelineService


@dataclass(frozen=True)
class ExtremeCase:
    case_id: str
    title: str
    text: str
    words: list[dict[str, Any]]
    expect_terms: tuple[str, ...] = ()
    note: str = ""
    display_max_chars: int = 18
    display_max_duration: float = 4.0


def timed_words(parts: list[str], total_duration: float) -> list[dict[str, Any]]:
    weights = [max(SubtitleTimelineService._clean_len(part), 1) for part in parts]
    total = max(sum(weights), 1)
    current = 0.0
    result: list[dict[str, Any]] = []
    used = 0
    for index, (part, weight) in enumerate(zip(parts, weights)):
        used += weight
        end = total_duration if index == len(parts) - 1 else total_duration * used / total
        result.append({"text": part, "start": round(current, 3), "end": round(end, 3)})
        current = end
    return result


CASES: list[ExtremeCase] = [
    ExtremeCase(
        case_id="C01",
        title="截图复现：ASR 把“进步巨大”拆成单字",
        text=(
            "以前没钱用京东方，现在是没钱用京东方啊，这句话虽然有点夸张啊，"
            "但是也反映了国产手机屏幕这两年进步巨大。今天我们就聊聊国产手机屏幕的现状，以及未来。"
        ),
        words=[
            {"text": "以前没钱用京东方", "start": 0.0, "end": 1.4},
            {"text": "现在是没钱用京东方啊", "start": 1.4, "end": 3.1},
            {"text": "这句话虽然有点夸张啊", "start": 3.1, "end": 4.9},
            {"text": "但是也反映了国产手机屏幕这两年进步巨", "start": 4.9, "end": 7.7},
            {"text": "大", "start": 7.7, "end": 8.0},
            {"text": "今天我们就聊聊国产手机屏幕的现状", "start": 8.0, "end": 11.3},
            {"text": "以及未来", "start": 11.3, "end": 12.3},
        ],
        expect_terms=("京东方", "国产手机屏幕", "进步巨大"),
        note="必须避免单字“大”独立成句，且不能拆坏进步巨大。",
    ),
    ExtremeCase(
        case_id="C02",
        title="无标点超长口播",
        text=(
            "今天我们聊一个很多人都忽略的问题如果你的视频前五秒没有把重点说清楚"
            "用户就会直接划走所以开头一定要先给结论再补原因最后给一个行动建议"
        ),
        words=timed_words(
            [
                "今天我们聊一个很多人都忽略的问题",
                "如果你的视频前五秒没有把重点说清楚",
                "用户就会直接划走",
                "所以开头一定要先给结论",
                "再补原因最后给一个行动建议",
            ],
            13.0,
        ),
        expect_terms=("前五秒", "说清楚", "直接划走", "先给结论", "一个", "行动建议"),
        note="没有标点时也要按长度和自然边界兜底切开。",
    ),
    ExtremeCase(
        case_id="C03",
        title="口头禅密集",
        text="这个东西啊，其实吧，你别看它现在很普通啊，但是呢，真正用起来以后，你会发现它确实挺省时间的。",
        words=timed_words(
            [
                "这个东西啊",
                "其实吧",
                "你别看它现在很普通啊",
                "但是呢",
                "真正用起来以后",
                "你会发现它确实挺省时间的",
            ],
            9.2,
        ),
        expect_terms=("省时间",),
        note="避免把“啊/吧/呢/的”这类语气词拆成独立字幕。",
    ),
    ExtremeCase(
        case_id="C04",
        title="中英数字混排和型号",
        text=(
            "如果你用的是 RTX 4090 或者 3090，CUDA 12.8 加 PyTorch 2.9.1 的组合，"
            "IndexTTS2 和 DeepSeek API 都要分别检查，别只看前端提示成功。"
        ),
        words=timed_words(
            [
                "如果你用的是 RTX 4090 或者 3090",
                "CUDA 12.8 加 PyTorch 2.9.1 的组合",
                "IndexTTS2 和 DeepSeek API 都要分别检查",
                "别只看前端提示成功",
            ],
            11.0,
        ),
        expect_terms=("RTX 4090", "CUDA 12.8", "PyTorch 2.9.1", "IndexTTS2", "DeepSeek API"),
        note="英文数字型号不能被切得难以阅读。",
    ),
    ExtremeCase(
        case_id="C05",
        title="异常标点和省略号",
        text="真的能用吗？？？能用！！！但是……你要先确认 API Key、网络、模型路径，这三个地方任意一个错了都会失败。",
        words=timed_words(
            [
                "真的能用吗",
                "能用",
                "但是",
                "你要先确认 API Key 网络 模型路径",
                "这三个地方任意一个错了都会失败",
            ],
            8.4,
        ),
        expect_terms=("API Key", "模型路径"),
        note="连续标点不能产生空段或极短无意义段。",
    ),
    ExtremeCase(
        case_id="C06",
        title="大量短句",
        text="好。对。行。可以。先这样。我们继续下一步。",
        words=timed_words(["好", "对", "行", "可以", "先这样", "我们继续下一步"], 5.0),
        expect_terms=("可以", "下一步"),
        note="短句可以合并，不能满屏单字字幕。",
    ),
    ExtremeCase(
        case_id="C07",
        title="电商口播强节奏",
        text=(
            "别急着下单！先看这三个点：第一，看材质；第二，看售后；第三，看真实评价。"
            "如果这三点都没问题，再考虑价格。"
        ),
        words=timed_words(
            ["别急着下单", "先看这三个点", "第一看材质", "第二看售后", "第三看真实评价", "如果这三点都没问题", "再考虑价格"],
            10.0,
        ),
        expect_terms=("真实评价", "考虑价格"),
        note="冒号、分号、序号要形成可读语义段。",
    ),
    ExtremeCase(
        case_id="C08",
        title="括号、引号和路径式内容",
        text=(
            "这里的“画中画素材库（B 卷）”不是随便选的，系统会先匹配文案，再匹配素材标签，"
            "最后才进入手动精调。"
        ),
        words=timed_words(
            ["这里的画中画素材库 B 卷不是随便选的", "系统会先匹配文案", "再匹配素材标签", "最后才进入手动精调"],
            8.6,
        ),
        expect_terms=("画中画素材库", "手动精调"),
        note="括号引号不应打乱主体语义。",
    ),
    ExtremeCase(
        case_id="C09",
        title="无参考文案，只用 ASR 片段",
        text="",
        words=timed_words(
            [
                "今天我们测试没有精准文案时的字幕切分",
                "这时候应该以 ASR 结果为准",
                "但依然不能出现单字和空字幕",
            ],
            7.5,
        ),
        expect_terms=("ASR", "空字幕"),
        note="reference_text 为空时也要稳定。",
    ),
    ExtremeCase(
        case_id="C10",
        title="标点缺失且 ASR 词被拆散",
        text="服务端版本不能自动发布因为大家都用服务器环境发布会出问题所以只能在桌面版执行自动发布",
        words=[
            {"text": "服务端版本不能自动发", "start": 0.0, "end": 2.0},
            {"text": "布", "start": 2.0, "end": 2.2},
            {"text": "因为大家都用服务器环境发布会出问题", "start": 2.2, "end": 6.3},
            {"text": "所以只能在桌面版执行自动发", "start": 6.3, "end": 9.2},
            {"text": "布", "start": 9.2, "end": 9.4},
        ],
        expect_terms=("服务端版本", "自动发布", "桌面版"),
        note="ASR 单字尾巴应并回前文。",
    ),
]


def validate_case(case: ExtremeCase) -> tuple[dict[str, Any], list[str]]:
    source_text = case.text or "".join(word["text"] for word in case.words)
    clean_source = SubtitleTimelineService._clean_text(source_text).lower()
    total_end = max(float(word["end"]) for word in case.words) if case.words else 1.0
    timeline = SubtitleTimelineService.build(
        segments=[{"text": source_text, "start": 0.0, "end": total_end}],
        words=case.words,
        reference_text=case.text or None,
        display_max_chars=case.display_max_chars,
        display_max_duration=case.display_max_duration,
    )

    issues: list[str] = []
    semantic = timeline["semantic_segments"]
    display = timeline["display_cues"]
    if not semantic:
        issues.append("semantic_empty")
    if not display:
        issues.append("display_empty")

    for track_name, segments in (("semantic", semantic), ("display", display)):
        previous_end = -1.0
        for index, segment in enumerate(segments, start=1):
            text = str(segment.get("text") or "").strip()
            start = float(segment.get("start") or 0)
            end = float(segment.get("end") or 0)
            clean_len = SubtitleTimelineService._clean_len(text)
            if not text:
                issues.append(f"{track_name}_{index}_empty_text")
            if end <= start:
                issues.append(f"{track_name}_{index}_bad_time")
            if start + 0.02 < previous_end:
                issues.append(f"{track_name}_{index}_time_overlap")
            previous_end = max(previous_end, end)
            if clean_len <= 1 and len(segments) > 1:
                issues.append(f"{track_name}_{index}_single_char:{text}")
            if index > 1 and text.startswith(SubtitleTimelineService.DEPENDENT_PREFIXES):
                issues.append(f"{track_name}_{index}_dependent_prefix:{text[:4]}")

    for term in case.expect_terms:
        clean_term = SubtitleTimelineService._clean_text(term).lower()
        if not clean_term or clean_term not in clean_source:
            continue
        if SubtitleTimelineService._clean_len(term) <= case.display_max_chars:
            for left, right in zip(display, display[1:]):
                left_clean = SubtitleTimelineService._clean_text(left["text"]).lower()
                right_clean = SubtitleTimelineService._clean_text(right["text"]).lower()
                combined_clean = f"{left_clean}{right_clean}"
                if clean_term in combined_clean and clean_term not in left_clean and clean_term not in right_clean:
                    issues.append(f"display_split_expected_term:{term}")

    return timeline, issues


def format_segments(segments: list[dict[str, Any]], *, max_items: int = 12) -> str:
    items: list[str] = []
    for segment in segments[:max_items]:
        items.append(f"{segment['start']:.2f}-{segment['end']:.2f} {segment['text']}")
    if len(segments) > max_items:
        items.append(f"... +{len(segments) - max_items}")
    return " / ".join(items)


def run_all_cases() -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for case in CASES:
        timeline, issues = validate_case(case)
        results.append({
            "case": case,
            "timeline": timeline,
            "issues": issues,
        })
    return results


def main() -> int:
    results = run_all_cases()
    failed = 0
    for item in results:
        case: ExtremeCase = item["case"]
        timeline = item["timeline"]
        issues = item["issues"]
        status = "PASS" if not issues else "CHECK"
        if issues:
            failed += 1
        print(f"\n[{status}] {case.case_id} {case.title}")
        print(f"note: {case.note}")
        print(f"semantic({len(timeline['semantic_segments'])}): {format_segments(timeline['semantic_segments'])}")
        print(f"display({len(timeline['display_cues'])}): {format_segments(timeline['display_cues'])}")
        if issues:
            print("issues:", ", ".join(issues))
    print(f"\nsummary: {len(results) - failed}/{len(results)} passed, {failed} need review")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
