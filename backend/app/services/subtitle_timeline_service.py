"""Subtitle timeline construction.

The product uses subtitle timing for two different purposes:

* semantic sentence timing for picture-in-picture matching
* compact display cues for burned-in subtitles

Keeping those as separate timelines avoids using display line breaks as
semantic sentence boundaries.
"""

from __future__ import annotations

import bisect
import difflib
import json
import logging
import math
import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence

logger = logging.getLogger(__name__)


@dataclass
class TimelineSegment:
    text: str
    start: float
    end: float
    word_start_index: int | None = None
    word_end_index: int | None = None
    gap_after: float | None = None

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"text": self.text, "start": self.start, "end": self.end}
        if self.word_start_index is not None:
            payload["word_start_index"] = self.word_start_index
        if self.word_end_index is not None:
            payload["word_end_index"] = self.word_end_index
        if self.gap_after is not None:
            payload["gap_after"] = self.gap_after
        return payload


class SubtitleTimelineService:
    """Build semantic and display subtitle timelines from ASR output."""

    MAX_SEMANTIC_MERGE_GAP_SECONDS = 0.8

    SENTENCE_END = set("。！？!?；;")
    SOFT_END = set("，,、")
    ALL_PUNCT = set("，,。！？!?；;：:、")
    TRAILING_PUNCT_RE = re.compile(r"[\s，,。！？!?；;：:、]+$")
    CLEAN_RE = re.compile(r"[\s\W_]+", re.UNICODE)
    DEPENDENT_PREFIXES = (
        "的",
        "了",
        "啊",
        "呀",
        "吧",
        "吗",
        "呢",
        "嘛",
        "么",
        "啦",
        "以及",
        "还有",
    )
    SPLIT_BEFORE_CONJUNCTIONS = (
        "但是",
        "所以",
        "而且",
        "并且",
        "不过",
        "或者",
        "然而",
        "因此",
        "其实",
        "另外",
    )
    FORWARD_MERGE_PREFIXES = (
        "第一",
        "第二",
        "第三",
        "首先",
        "其次",
        "然后",
        "最后",
        "接下来",
        "总之",
    )
    PROTECTED_WORDS = (
        "京东方",
        "国产手机",
        "国产手机屏幕",
        "手机屏幕",
        "进步巨大",
        "人工智能",
        "数字人",
        "画中画",
        "前五秒",
        "说清楚",
        "直接划走",
        "先给结论",
        "所以",
        "一个",
        "行动建议",
        "自动发布",
        "服务器环境",
        "服务端版本",
        "桌面版",
        "API Key",
        "DeepSeek API",
        "DeepSeek",
        "IndexTTS2",
        "PyTorch 2.9.1",
        "PyTorch",
        "CUDA 12.8",
        "RTX 4090",
        "RTX4090",
        "3090",
    )
    DISPLAY_DEFAULT_MAX_CHARS = 16
    DISPLAY_DEFAULT_MAX_DURATION = 5.0
    DANGLING_SUFFIXES = set("的地得")
    DEPENDENT_LEADING_CHARS = set("的了啊呀吧吗呢嘛么啦")
    GAP_THRESHOLD = 0.45
    ALIGN_MISMATCH_THRESHOLD = 0.60
    ALIGN_LOW_CONFIDENCE_THRESHOLD = 0.85

    @classmethod
    def build(
        cls,
        *,
        segments: Sequence[Dict[str, Any]],
        words: Sequence[Dict[str, Any]] | None = None,
        reference_text: str | None = None,
        display_max_chars: int | None = None,
        display_max_duration: float | None = None,
    ) -> Dict[str, Any]:
        display_max_chars = int(display_max_chars or cls.default_display_max_chars())
        display_max_duration = float(display_max_duration or cls.default_display_max_duration())
        normalized_segments = cls._normalize_segments_input(segments)
        normalized_words = cls._normalize_words_input(words or [], normalized_segments)
        if not normalized_segments:
            return {
                "asr_words": [],
                "semantic_segments": [],
                "display_cues": [],
                "timing_source": "empty",
                "reference_asr_similarity": 0.0,
            }

        similarity = cls._reference_asr_similarity(reference_text, normalized_segments)
        use_reference_text = bool(str(reference_text or "").strip()) and similarity >= cls.ALIGN_MISMATCH_THRESHOLD
        if str(reference_text or "").strip() and not use_reference_text:
            logger.warning(
                "reference/ASR similarity %.3f below %.2f; falling back to ASR text (typos may appear)",
                similarity,
                cls.ALIGN_MISMATCH_THRESHOLD,
            )
        elif use_reference_text and similarity < cls.ALIGN_LOW_CONFIDENCE_THRESHOLD:
            logger.info(
                "reference/ASR similarity %.3f below %.2f; anchor timing may drift",
                similarity,
                cls.ALIGN_LOW_CONFIDENCE_THRESHOLD,
            )
        semantic_texts = cls._semantic_texts(reference_text, normalized_segments) if use_reference_text else []
        if semantic_texts:
            semantic_segments = cls._align_texts_to_timeline(
                semantic_texts,
                normalized_segments,
                normalized_words,
            )
        else:
            semantic_segments = cls._semantic_segments_from_asr(normalized_segments, normalized_words)

        semantic_segments = cls._normalize_semantic_segments(semantic_segments)
        display_cues = cls._build_display_cues(
            semantic_segments,
            words=normalized_words,
            max_chars=display_max_chars,
            max_duration=display_max_duration,
        )
        return {
            "asr_words": [word.to_dict() for word in normalized_words],
            "semantic_segments": [segment.to_dict() for segment in semantic_segments],
            "display_cues": [cue.to_dict() for cue in display_cues],
            "timing_source": "asr_anchor" if use_reference_text and normalized_words else "asr_text",
            "reference_asr_similarity": similarity,
        }

    @classmethod
    def default_display_max_chars(cls) -> int:
        return max(8, cls._env_int("SUBTITLE_DISPLAY_MAX_CHARS", cls.DISPLAY_DEFAULT_MAX_CHARS))

    @classmethod
    def default_display_max_duration(cls) -> float:
        return max(1.0, cls._env_float("SUBTITLE_DISPLAY_MAX_DURATION", cls.DISPLAY_DEFAULT_MAX_DURATION))

    @classmethod
    def write_json(cls, timeline: Dict[str, Any], output_path: Path) -> None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def _normalize_segments_input(cls, segments: Sequence[Dict[str, Any]]) -> List[TimelineSegment]:
        normalized: List[TimelineSegment] = []
        for segment in segments:
            text = cls._strip_boundary_punctuation(str(segment.get("text") or "").strip())
            if not text:
                continue
            start = cls._safe_float(segment.get("start"), 0.0)
            end = cls._safe_float(segment.get("end"), start)
            normalized.append(
                TimelineSegment(
                    text=text,
                    start=max(start, 0.0),
                    end=max(end, start),
                    word_start_index=cls._safe_optional_int(segment.get("word_start_index")),
                    word_end_index=cls._safe_optional_int(segment.get("word_end_index")),
                    gap_after=cls._safe_optional_float(segment.get("gap_after")),
                )
            )
        return normalized

    @classmethod
    def _normalize_words_input(
        cls,
        words: Sequence[Dict[str, Any]],
        fallback_segments: Sequence[TimelineSegment],
    ) -> List[TimelineSegment]:
        normalized: List[TimelineSegment] = []
        for word in words:
            text = cls._strip_boundary_punctuation(str(word.get("text") or word.get("word") or "").strip())
            if not text:
                continue
            start = cls._safe_float(word.get("start"), 0.0)
            end = cls._safe_float(word.get("end"), start)
            compact_index = len(normalized)
            normalized.append(
                TimelineSegment(
                    text=text,
                    start=max(start, 0.0),
                    end=max(end, start),
                    word_start_index=compact_index,
                    word_end_index=compact_index,
                )
            )
            normalized[-1].gap_after = cls._safe_optional_float(word.get("gap_after"))

        if normalized:
            return normalized

        return [
            TimelineSegment(
                text=segment.text,
                start=segment.start,
                end=segment.end,
                word_start_index=segment.word_start_index,
                word_end_index=segment.word_end_index,
                gap_after=segment.gap_after,
            )
            for segment in fallback_segments
        ]

    @classmethod
    def _semantic_segments_from_asr(
        cls,
        segments: Sequence[TimelineSegment],
        words: Sequence[TimelineSegment],
    ) -> List[TimelineSegment]:
        segments_with_gaps = cls._with_computed_gap_after(segments)
        if not segments_with_gaps:
            return []

        semantic_segments: List[TimelineSegment] = []
        for segment in segments_with_gaps:
            texts = cls.split_semantic_text(segment.text)
            if len(texts) <= 1:
                semantic_segments.append(segment)
                continue

            segment_words = [
                word
                for word in words
                if word.end > segment.start - 1e-3 and word.start < segment.end + 1e-3
            ]
            split_segments = cls._align_texts_to_timeline(texts, [segment], segment_words)
            if split_segments:
                split_segments[-1].gap_after = segment.gap_after
            semantic_segments.extend(split_segments or [segment])

        return cls._with_computed_gap_after(semantic_segments)

    @classmethod
    def _segments_from_words_by_gap(cls, words: Sequence[TimelineSegment]) -> List[TimelineSegment]:
        if not words:
            return []

        grouped: List[TimelineSegment] = []
        group_start = 0
        for index, word in enumerate(words):
            next_word = words[index + 1] if index + 1 < len(words) else None
            gap_after = cls._gap_after_word(words, index)
            should_close = next_word is None or gap_after > cls.MAX_SEMANTIC_MERGE_GAP_SECONDS
            if not should_close:
                continue

            group_words = words[group_start : index + 1]
            text = ""
            for item in group_words:
                text = cls._join_text(text, item.text)
            grouped.append(
                TimelineSegment(
                    text=text,
                    start=group_words[0].start,
                    end=group_words[-1].end,
                    word_start_index=group_words[0].word_start_index if group_words[0].word_start_index is not None else group_start,
                    word_end_index=group_words[-1].word_end_index if group_words[-1].word_end_index is not None else index,
                    gap_after=gap_after if next_word is not None else group_words[-1].gap_after,
                )
            )
            group_start = index + 1
        return grouped

    @classmethod
    def _with_computed_gap_after(cls, segments: Sequence[TimelineSegment]) -> List[TimelineSegment]:
        enriched: List[TimelineSegment] = []
        for index, segment in enumerate(segments):
            next_segment = segments[index + 1] if index + 1 < len(segments) else None
            gap_after = segment.gap_after
            if gap_after is None and next_segment is not None:
                gap_after = max(next_segment.start - segment.end, 0.0)
            enriched.append(
                TimelineSegment(
                    text=segment.text,
                    start=segment.start,
                    end=segment.end,
                    word_start_index=segment.word_start_index,
                    word_end_index=segment.word_end_index,
                    gap_after=gap_after,
                )
            )
        return enriched

    @classmethod
    def _gap_after_word(cls, words: Sequence[TimelineSegment], index: int) -> float:
        word = words[index]
        if word.gap_after is not None:
            return max(word.gap_after, 0.0)
        if index + 1 >= len(words):
            return 0.0
        return max(words[index + 1].start - word.end, 0.0)

    @classmethod
    def _has_split_worthy_word_gaps(cls, words: Sequence[TimelineSegment]) -> bool:
        return any(
            cls._gap_after_word(words, index) > cls.MAX_SEMANTIC_MERGE_GAP_SECONDS
            for index in range(len(words) - 1)
        )

    @classmethod
    def _semantic_texts(
        cls,
        reference_text: str | None,
        segments: Sequence[TimelineSegment],
    ) -> List[str]:
        source = str(reference_text or "").strip()
        if not source:
            source = "".join(segment.text for segment in segments)
        return cls.split_semantic_text(source)

    @classmethod
    def _reference_asr_similarity(cls, reference_text: str | None, segments: Sequence[TimelineSegment]) -> float:
        reference = cls._normalize_for_similarity(reference_text or "")
        if not reference:
            return 1.0
        asr_text = cls._normalize_for_similarity("".join(segment.text for segment in segments))
        if not asr_text:
            return 0.0
        return difflib.SequenceMatcher(None, reference, asr_text, autojunk=False).ratio()

    @classmethod
    def split_semantic_text(cls, text: str, max_chars: int = 42) -> List[str]:
        text = cls._normalize_text(text)
        if not text:
            return []

        pieces: List[str] = []
        current = ""
        for index, char in enumerate(text):
            current += char
            clean_len = cls._clean_len(current)
            next_char = text[index + 1] if index + 1 < len(text) else ""
            current_without_mark = current[:-1].rstrip()
            is_end = char in cls.SENTENCE_END
            is_soft = char in cls.SOFT_END and (
                clean_len >= 7 or current_without_mark.endswith(("啊", "呀", "吧", "呢", "了"))
            )
            is_too_long = clean_len >= max_chars and cls._is_reasonable_boundary(current, next_char)
            split_before_conjunction = (
                clean_len >= 4
                and any(text.startswith(prefix, index + 1) for prefix in cls.SPLIT_BEFORE_CONJUNCTIONS)
            )
            if is_end or is_soft or is_too_long or split_before_conjunction:
                pieces.append(current)
                current = ""

        if current:
            pieces.append(current)

        refined: List[str] = []
        for piece in pieces:
            piece = cls._strip_boundary_punctuation(piece.strip())
            if not piece:
                continue
            refined.extend(cls._split_overlong_semantic(piece, max_chars=max_chars))

        return cls._merge_dependent_texts(refined)

    @classmethod
    def _split_overlong_semantic(cls, text: str, max_chars: int) -> List[str]:
        if cls._clean_len(text) <= max_chars:
            return [text]

        result: List[str] = []
        remaining = text
        while cls._clean_len(remaining) > max_chars:
            cut = cls._find_text_cut(remaining, max_chars, min_chars=max(10, max_chars // 2))
            if cut <= 0 or cut >= len(remaining):
                break
            result.append(cls._strip_boundary_punctuation(remaining[:cut].strip()))
            remaining = remaining[cut:].strip()
        if remaining:
            result.append(cls._strip_boundary_punctuation(remaining))
        return [item for item in result if item]

    @classmethod
    def _merge_dependent_texts(cls, texts: Iterable[str]) -> List[str]:
        merged: List[str] = []
        pending: List[str] = [text for text in texts if text and text.strip()]
        index = 0
        while index < len(pending):
            text = pending[index]
            if (
                cls._should_merge_forward_text(text)
                and index + 1 < len(pending)
            ):
                text = cls._join_text(text, pending[index + 1])
                index += 1
            clean_len = cls._clean_len(text)
            should_merge_previous = (
                clean_len <= 1
                or (clean_len < 4 and index > 0)
                or text.startswith(cls.DEPENDENT_PREFIXES)
            )
            if should_merge_previous and merged:
                merged[-1] = cls._join_text(merged[-1], text)
            else:
                merged.append(text)
            index += 1
        if len(merged) > 1 and cls._clean_len(merged[0]) <= 3:
            merged[1] = cls._join_text(merged[0], merged[1])
            merged = merged[1:]
        return merged

    @classmethod
    def _align_texts_to_timeline(
        cls,
        texts: Sequence[str],
        segments: Sequence[TimelineSegment],
        words: Sequence[TimelineSegment],
    ) -> List[TimelineSegment]:
        if not texts:
            return []

        total_start = min(segment.start for segment in segments)
        total_end = max(segment.end for segment in segments)
        total_duration = max(total_end - total_start, 0.1)
        text_token_lengths = [max(len(cls._alignment_tokens(text)), 1) for text in texts]
        total_text_len = max(sum(text_token_lengths), 1)

        anchor_map = cls._build_anchor_map(texts, words, total_start=total_start, total_end=total_end)
        sorted_anchors = sorted(anchor_map.items())
        if not sorted_anchors:
            return cls._align_texts_by_ratio(texts, segments, words)

        aligned: List[TimelineSegment] = []
        prev_end = total_start
        cumulative_text = 0
        previous_word_end_index: int | None = None
        for index, (text, length) in enumerate(zip(texts, text_token_lengths)):
            segment_token_start = cumulative_text
            cumulative_text += length
            segment_token_end = max(segment_token_start, cumulative_text - 1)
            if index == len(texts) - 1:
                end = total_end
            else:
                word_index = cls._anchor_word_for_boundary(
                    sorted_anchors,
                    boundary_token_index=segment_token_end,
                    total_tokens=total_text_len,
                    total_start=total_start,
                    total_end=total_end,
                    search_radius=5,
                )
                end = words[word_index].end if word_index is not None else cls._interpolate_anchor_time(
                    sorted_anchors,
                    boundary_token_index=segment_token_end,
                    total_tokens=total_text_len,
                    total_start=total_start,
                    total_end=total_end,
                    words=words,
                    use_end=True,
                )

            first_word_index = cls._anchor_word_for_boundary(
                sorted_anchors,
                boundary_token_index=segment_token_start,
                total_tokens=total_text_len,
                total_start=total_start,
                total_end=total_end,
                search_radius=5,
                prefer_forward=True,
            )
            start_word_index = first_word_index
            if (
                previous_word_end_index is not None
                and start_word_index is not None
                and start_word_index != previous_word_end_index + 1
                and previous_word_end_index + 1 < len(words)
            ):
                start_word_index = previous_word_end_index + 1
            elif (
                start_word_index is None
                and previous_word_end_index is not None
                and previous_word_end_index + 1 < len(words)
            ):
                start_word_index = previous_word_end_index + 1
            start = prev_end
            if index > 0:
                start_candidate = None
                if start_word_index is not None:
                    # Un-anchored leading speech (digits/English read in Chinese) must
                    # belong to this segment: start from the word right after the
                    # previous segment instead of snapping to the forward anchor.
                    start_candidate = words[start_word_index].start
                elif first_word_index is not None and (
                    previous_word_end_index is None or first_word_index > previous_word_end_index
                ):
                    start_candidate = words[first_word_index].start
                elif sorted_anchors:
                    start_candidate = cls._interpolate_anchor_time(
                        sorted_anchors,
                        boundary_token_index=segment_token_start,
                        total_tokens=total_text_len,
                        total_start=total_start,
                        total_end=total_end,
                        words=words,
                        use_end=False,
                    )
                if start_candidate is not None:
                    gap = start_candidate - prev_end
                else:
                    gap = 0.0
                if gap > cls.GAP_THRESHOLD:
                    start = max(prev_end, start_candidate - min(0.15, gap / 2))
            end = max(end, start + 0.05)
            word_end_index = cls._anchor_word_for_boundary(
                sorted_anchors,
                boundary_token_index=segment_token_end,
                total_tokens=total_text_len,
                total_start=total_start,
                total_end=total_end,
                search_radius=5,
            )
            if word_end_index is None and index == len(texts) - 1 and words:
                word_end_index = len(words) - 1
            if word_end_index is None:
                word_end_index = previous_word_end_index
            gap_after = None
            if word_end_index is not None and word_end_index + 1 < len(words):
                gap_after = max(words[word_end_index + 1].start - words[word_end_index].end, 0.0)
            end = max(end, prev_end + 0.05)
            aligned.append(
                TimelineSegment(
                    text=cls._strip_boundary_punctuation(text),
                    start=start,
                    end=end,
                    word_start_index=cls._global_word_index(words, start_word_index),
                    word_end_index=cls._global_word_index(words, word_end_index, use_end=True),
                    gap_after=gap_after,
                )
            )
            prev_end = end
            previous_word_end_index = word_end_index

        if aligned:
            aligned[-1].end = max(aligned[-1].end, total_end)
        return aligned

    @classmethod
    def _align_texts_by_ratio(
        cls,
        texts: Sequence[str],
        segments: Sequence[TimelineSegment],
        words: Sequence[TimelineSegment],
    ) -> List[TimelineSegment]:
        total_start = min(segment.start for segment in segments)
        total_end = max(segment.end for segment in segments)
        total_duration = max(total_end - total_start, 0.1)
        text_lengths = [max(cls._clean_len(text), 1) for text in texts]
        total_text_len = max(sum(text_lengths), 1)

        word_cumulative: List[int] = []
        word_total = 0
        for word in words:
            word_total += max(cls._clean_len(word.text), 1)
            word_cumulative.append(word_total)

        aligned: List[TimelineSegment] = []
        prev_end = total_start
        cumulative_text = 0
        previous_word_index: int | None = None
        for index, (text, length) in enumerate(zip(texts, text_lengths)):
            cumulative_text += length
            word_index: int | None = None
            if index == len(texts) - 1:
                end = total_end
                word_index = len(words) - 1 if words else None
            elif words and word_cumulative and word_total > 0:
                target = max(1, round(word_total * cumulative_text / total_text_len))
                word_index = min(bisect.bisect_left(word_cumulative, target), len(words) - 1)
                end = words[word_index].end
            else:
                end = total_start + total_duration * cumulative_text / total_text_len

            end = max(end, prev_end + 0.05)
            word_start_index = previous_word_index + 1 if previous_word_index is not None else (0 if words else None)
            aligned.append(
                TimelineSegment(
                    text=cls._strip_boundary_punctuation(text),
                    start=prev_end,
                    end=end,
                    word_end_index=cls._global_word_index(words, word_index, use_end=True),
                    word_start_index=cls._global_word_index(words, word_start_index),
                )
            )
            prev_end = end
            previous_word_index = word_index

        if aligned:
            aligned[-1].end = max(aligned[-1].end, total_end)
        return aligned

    @classmethod
    def _global_word_index(
        cls,
        words: Sequence[TimelineSegment],
        local_index: int | None,
        *,
        use_end: bool = False,
    ) -> int | None:
        if local_index is None or local_index < 0 or local_index >= len(words):
            return None
        word = words[local_index]
        indexed = word.word_end_index if use_end else word.word_start_index
        return indexed if indexed is not None else local_index

    @classmethod
    def _has_long_gap_after(cls, segment: TimelineSegment) -> bool:
        return (
            segment.gap_after is not None
            and segment.gap_after > cls.MAX_SEMANTIC_MERGE_GAP_SECONDS
        )

    @classmethod
    def _normalize_semantic_segments(cls, segments: Sequence[TimelineSegment]) -> List[TimelineSegment]:
        normalized: List[TimelineSegment] = []
        pending = [segment for segment in segments if cls._strip_boundary_punctuation(segment.text)]
        index = 0
        while index < len(pending):
            segment = pending[index]
            text = cls._strip_boundary_punctuation(segment.text)
            if not text:
                index += 1
                continue
            if (
                cls._should_merge_forward_text(text)
                and index + 1 < len(pending)
                and not cls._has_long_gap_after(segment)
            ):
                next_segment = pending[index + 1]
                segment = TimelineSegment(
                    text=cls._join_text(text, cls._strip_boundary_punctuation(next_segment.text)),
                    start=segment.start,
                    end=max(segment.end, next_segment.end),
                    word_start_index=segment.word_start_index,
                    word_end_index=next_segment.word_end_index,
                    gap_after=next_segment.gap_after,
                )
                text = cls._strip_boundary_punctuation(segment.text)
                index += 1
            clean_len = cls._clean_len(text)
            duration = max(segment.end - segment.start, 0.0)
            should_merge_previous = (
                clean_len <= 1
                or text.startswith(cls.DEPENDENT_PREFIXES)
                or (duration < 0.8 and clean_len < 5)
            )
            if should_merge_previous and normalized and not cls._has_long_gap_after(normalized[-1]):
                previous = normalized[-1]
                previous.text = cls._join_text(previous.text, text)
                previous.end = max(previous.end, segment.end)
                previous.word_end_index = segment.word_end_index if segment.word_end_index is not None else previous.word_end_index
                previous.gap_after = segment.gap_after
            else:
                normalized.append(
                    TimelineSegment(
                        text=text,
                        start=segment.start,
                        end=segment.end,
                        word_start_index=segment.word_start_index,
                        word_end_index=segment.word_end_index,
                        gap_after=segment.gap_after,
                    )
                )
            index += 1

        if len(normalized) <= 1:
            return normalized
        if (
            cls._should_merge_first_segment_forward(normalized, clean_len_limit=1, duration_limit=0.6)
            and not cls._has_long_gap_after(normalized[0])
        ):
            normalized[1].text = cls._join_text(normalized[0].text, normalized[1].text)
            normalized[1].start = normalized[0].start
            normalized[1].word_start_index = normalized[0].word_start_index
            normalized = normalized[1:]

        merged: List[TimelineSegment] = []
        for segment in normalized:
            duration = max(segment.end - segment.start, 0.0)
            clean_len = cls._clean_len(segment.text)
            if (duration < 0.6 or clean_len <= 1) and merged and not cls._has_long_gap_after(merged[-1]):
                merged[-1].text = cls._join_text(merged[-1].text, segment.text)
                merged[-1].end = max(merged[-1].end, segment.end)
                merged[-1].word_end_index = segment.word_end_index if segment.word_end_index is not None else merged[-1].word_end_index
                merged[-1].gap_after = segment.gap_after
            else:
                merged.append(segment)
        return merged

    @classmethod
    def _build_display_cues(
        cls,
        semantic_segments: Sequence[TimelineSegment],
        *,
        words: Sequence[TimelineSegment],
        max_chars: int,
        max_duration: float,
    ) -> List[TimelineSegment]:
        cues: List[TimelineSegment] = []
        for segment in semantic_segments:
            chunks = cls._split_display_text(segment.text, max_chars=max_chars)
            if not chunks:
                continue
            word_start = segment.word_start_index
            word_end = segment.word_end_index
            if (
                word_start is not None
                and word_end is not None
                and 0 <= word_start <= word_end < len(words)
                and len(chunks) > 1
                and (word_end - word_start + 1) >= len(chunks)
                and cls._word_span_matches_segment(words, word_start, word_end, segment)
            ):
                cues.extend(
                    cls._align_texts_to_timeline(
                        chunks,
                        [TimelineSegment(text=segment.text, start=segment.start, end=segment.end)],
                        words[word_start : word_end + 1],
                    )
                )
                continue

            duration = max(segment.end - segment.start, 0.05)
            lengths = [max(len(cls._alignment_tokens(chunk)), 1) for chunk in chunks]
            total_len = max(sum(lengths), 1)
            current = segment.start
            used = 0
            for index, (chunk, length) in enumerate(zip(chunks, lengths)):
                used += length
                end = segment.end if index == len(chunks) - 1 else segment.start + duration * used / total_len
                cues.append(TimelineSegment(text=chunk, start=current, end=max(end, current + 0.05)))
                current = end

        return cls._normalize_display_cues(cues, max_duration=max_duration, max_chars=max_chars)

    @classmethod
    def _word_span_matches_segment(
        cls,
        words: Sequence[TimelineSegment],
        word_start: int,
        word_end: int,
        segment: TimelineSegment,
    ) -> bool:
        if word_start < 0 or word_end >= len(words) or word_start > word_end:
            return False
        span_start = words[word_start].start
        span_end = words[word_end].end
        tolerance = max(0.5, min(1.5, max(segment.end - segment.start, 0.0) * 0.25))
        return span_end >= segment.start - tolerance and span_start <= segment.end + tolerance

    @classmethod
    def _split_display_text(cls, text: str, max_chars: int) -> List[str]:
        text = cls._strip_boundary_punctuation(text)
        if cls._clean_len(text) <= max_chars:
            return [text] if text else []

        chunks: List[str] = []
        for piece in cls._split_by_punctuation(text):
            if cls._clean_len(piece) <= max_chars:
                chunks.append(piece)
                continue
            chunks.extend(cls._balanced_split_text(piece, max_chars=max_chars))
        chunks = cls._merge_dependent_texts(chunks)
        for _ in range(3):
            changed = False
            adjusted: List[str] = []
            index = 0
            while index < len(chunks):
                chunk = cls._strip_boundary_punctuation(chunks[index])
                if not chunk:
                    index += 1
                    continue
                clean_len = cls._clean_len(chunk)
                if clean_len <= 3 and index + 1 < len(chunks):
                    adjusted.append(cls._join_text(chunk, chunks[index + 1]))
                    changed = True
                    index += 2
                    continue
                if clean_len > max_chars:
                    cut = cls._find_text_cut(chunk, max_chars, min_chars=max(2, max_chars // 2))
                    if 0 < cut < len(chunk):
                        left = cls._strip_boundary_punctuation(chunk[:cut].strip())
                        right = cls._strip_boundary_punctuation(chunk[cut:].strip())
                        if left:
                            adjusted.append(left)
                        if right:
                            adjusted.append(right)
                        changed = True
                        index += 1
                        continue
                adjusted.append(chunk)
                index += 1
            chunks = cls._merge_dependent_texts(adjusted)
            if not changed:
                break
        return cls._finalize_display_chunks(chunks, max_chars=max_chars)

    @classmethod
    def _force_split_by_clean_len(cls, text: str, *, max_chars: int) -> List[str]:
        result: List[str] = []
        current = ""
        current_len = 0
        for char in text:
            char_len = cls._clean_len(char)
            if current and current_len + char_len > max_chars:
                result.append(cls._strip_boundary_punctuation(current.strip()))
                current = char
                current_len = char_len
            else:
                current += char
                current_len += char_len
        if current:
            result.append(cls._strip_boundary_punctuation(current.strip()))
        return [chunk for chunk in result if chunk]

    @classmethod
    def _finalize_display_chunks(cls, chunks: Sequence[str], *, max_chars: int) -> List[str]:
        bounded: List[str] = []
        for raw_chunk in chunks:
            chunk = cls._strip_boundary_punctuation(raw_chunk)
            if not chunk:
                continue
            if cls._clean_len(chunk) <= max_chars:
                bounded.append(chunk)
            else:
                for part in cls._balanced_split_text(chunk, max_chars=max_chars):
                    if cls._clean_len(part) <= max_chars:
                        bounded.append(part)
                    else:
                        bounded.extend(cls._force_split_by_clean_len(part, max_chars=max_chars))

        if len(bounded) > 1 and cls._clean_len(bounded[-1]) <= 2:
            tail = bounded.pop()
            previous = bounded.pop()
            combined = cls._join_text(previous, tail)
            if cls._clean_len(combined) <= max_chars:
                bounded.append(combined)
            else:
                for part in cls._balanced_split_text(combined, max_chars=max_chars):
                    if cls._clean_len(part) <= max_chars:
                        bounded.append(part)
                    else:
                        bounded.extend(cls._force_split_by_clean_len(part, max_chars=max_chars))

        return [chunk for chunk in bounded if chunk]

    @classmethod
    def _balanced_split_text(cls, text: str, *, max_chars: int) -> List[str]:
        text = cls._strip_boundary_punctuation(text)
        clean_len = cls._clean_len(text)
        if not text or clean_len <= max_chars:
            return [text] if text else []

        part_count = max(2, math.ceil(clean_len / max_chars))
        result: List[str] = []
        remaining = text
        remaining_parts = part_count
        while remaining_parts > 1 and cls._clean_len(remaining) > max_chars:
            remaining_clean = cls._clean_len(remaining)
            target = max(4, round(remaining_clean / remaining_parts))
            cut = cls._find_text_cut(remaining, target, min_chars=max(4, target - 3))
            if cut <= 0 or cut >= len(remaining):
                cut = cls._find_nearest_safe_boundary(remaining, target, min_chars=max(4, target - 3))
            if cut <= 0 or cut >= len(remaining):
                break
            result.append(cls._strip_boundary_punctuation(remaining[:cut].strip()))
            remaining = remaining[cut:].strip()
            remaining_parts -= 1
        if remaining:
            result.append(cls._strip_boundary_punctuation(remaining))
        return [item for item in result if item]

    @classmethod
    def _normalize_display_cues(
        cls,
        cues: Sequence[TimelineSegment],
        *,
        max_duration: float,
        max_chars: int,
    ) -> List[TimelineSegment]:
        normalized: List[TimelineSegment] = []
        pending = [cue for cue in cues if cls._strip_boundary_punctuation(cue.text)]
        index = 0
        while index < len(pending):
            cue = pending[index]
            text = cls._strip_boundary_punctuation(cue.text)
            if not text:
                index += 1
                continue
            if cls._should_merge_forward_text(text) and index + 1 < len(pending):
                next_cue = pending[index + 1]
                cue = TimelineSegment(
                    text=cls._join_text(text, cls._strip_boundary_punctuation(next_cue.text)),
                    start=cue.start,
                    end=max(cue.end, next_cue.end),
                )
                text = cls._strip_boundary_punctuation(cue.text)
                index += 1
            if normalized and cls._clean_len(text) <= 1:
                normalized[-1].text = cls._join_text(normalized[-1].text, text)
                normalized[-1].end = max(normalized[-1].end, cue.end)
            else:
                normalized.append(TimelineSegment(text=text, start=cue.start, end=cue.end))
            index += 1
        if cls._should_merge_first_segment_forward(normalized, clean_len_limit=1, duration_limit=0.6):
            normalized[1].text = cls._join_text(normalized[0].text, normalized[1].text)
            normalized[1].start = normalized[0].start
            normalized = normalized[1:]

        # If a display cue is still too long in time, split it in half by text.
        final: List[TimelineSegment] = []
        for cue in normalized:
            duration = cue.end - cue.start
            clean_len = cls._clean_len(cue.text)
            if duration <= max_duration:
                final.append(cue)
                continue
            if clean_len <= 8:
                final.append(TimelineSegment(text=cue.text, start=cue.start, end=cue.start + max_duration))
                continue
            chunks = cls._split_display_text(cue.text, max_chars=max(8, cls._clean_len(cue.text) // 2))
            if len(chunks) <= 1:
                final.append(TimelineSegment(text=cue.text, start=cue.start, end=cue.start + max_duration))
                continue
            current = cue.start
            total = sum(max(cls._clean_len(chunk), 1) for chunk in chunks)
            used = 0
            for index, chunk in enumerate(chunks):
                used += max(cls._clean_len(chunk), 1)
                end = cue.end if index == len(chunks) - 1 else cue.start + duration * used / total
                final.append(TimelineSegment(text=chunk, start=current, end=end))
                current = end
        return cls._enforce_display_cue_text_limit(final, max_chars=max_chars)

    @classmethod
    def _enforce_display_cue_text_limit(
        cls,
        cues: Sequence[TimelineSegment],
        *,
        max_chars: int,
    ) -> List[TimelineSegment]:
        final: List[TimelineSegment] = []
        for cue in cues:
            if cls._clean_len(cue.text) <= max_chars:
                final.append(cue)
                continue

            chunks = cls._split_display_text(cue.text, max_chars=max_chars)
            if len(chunks) <= 1:
                final.append(cue)
                continue

            duration = max(cue.end - cue.start, 0.05)
            total = sum(max(cls._clean_len(chunk), 1) for chunk in chunks)
            used = 0
            current = cue.start
            for index, chunk in enumerate(chunks):
                used += max(cls._clean_len(chunk), 1)
                end = cue.end if index == len(chunks) - 1 else cue.start + duration * used / total
                final.append(TimelineSegment(text=chunk, start=current, end=max(end, current + 0.05)))
                current = end
        return final

    @classmethod
    def _split_by_punctuation(cls, text: str) -> List[str]:
        pieces: List[str] = []
        current = ""
        for char in text:
            current += char
            if char in cls.ALL_PUNCT:
                pieces.append(cls._strip_boundary_punctuation(current.strip()))
                current = ""
        if current:
            pieces.append(cls._strip_boundary_punctuation(current.strip()))
        return [piece for piece in pieces if piece]

    @classmethod
    def _is_allowed_cut_position(cls, text: str, boundary: int, min_chars: int = 1) -> bool:
        if boundary <= 0 or boundary >= len(text):
            return True
        left = text[:boundary]
        right = text[boundary:]
        if cls._clean_len(left) < min_chars:
            return False

        left_chars = [char for char in left if cls._clean_len(char) > 0]
        right_chars = [char for char in right if cls._clean_len(char) > 0]
        if left_chars and left_chars[-1] in cls.DANGLING_SUFFIXES:
            return False
        if right_chars and right_chars[0] in cls.DEPENDENT_LEADING_CHARS:
            return False
        return True

    @classmethod
    def _find_text_cut(cls, text: str, max_chars: int, min_chars: int) -> int:
        safe_boundaries = cls._safe_boundaries(text)
        clean_seen = 0
        candidate_positions: List[tuple[int, int, int]] = []
        target_clean = max(min_chars, max_chars)
        for index, char in enumerate(text):
            if cls._clean_len(char) > 0:
                clean_seen += 1
            if clean_seen < min_chars:
                continue
            if clean_seen > max_chars:
                break
            next_char = text[index + 1] if index + 1 < len(text) else ""
            next_starts_conjunction = any(
                text.startswith(prefix, index + 1) for prefix in cls.SPLIT_BEFORE_CONJUNCTIONS
            )
            boundary_index = index + 1
            if boundary_index not in safe_boundaries and not (char in cls.ALL_PUNCT or next_starts_conjunction):
                continue
            if not cls._is_allowed_cut_position(text, boundary_index, min_chars=min_chars):
                continue
            if char in cls.SENTENCE_END:
                priority = 40
            elif char in cls.ALL_PUNCT:
                priority = 30
            elif next_starts_conjunction:
                priority = 25
            elif cls._is_reasonable_boundary(text[: index + 1], next_char):
                priority = 20
            elif boundary_index in safe_boundaries:
                priority = 10
            else:
                continue
            distance = abs(clean_seen - target_clean)
            candidate_positions.append((priority, -distance, boundary_index))

        if candidate_positions:
            candidate_positions.sort()
            return cls._avoid_protected_cut(text, candidate_positions[-1][2], min_chars=min_chars)

        clean_seen = 0
        for index, char in enumerate(text):
            if cls._clean_len(char) > 0:
                clean_seen += 1
            if clean_seen >= max_chars:
                cut = cls._find_nearest_safe_boundary(text, max_chars, min_chars=min_chars)
                remainder = cls._clean_len(text[cut:])
                if remainder <= 2 and cut > min_chars:
                    cut = max(min_chars, cut - (3 - remainder))
                return cls._avoid_protected_cut(text, cut, min_chars=min_chars)
        return len(text)

    @classmethod
    def _find_nearest_safe_boundary(cls, text: str, target_clean_len: int, min_chars: int) -> int:
        boundaries = sorted(cls._safe_boundaries(text))
        if not boundaries:
            return cls._avoid_protected_cut(text, cls._index_after_clean_chars(text, target_clean_len), min_chars=min_chars)
        candidates: List[tuple[int, int]] = []
        for boundary in boundaries:
            clean_left = cls._clean_len(text[:boundary])
            if clean_left < min_chars:
                continue
            if not cls._is_allowed_cut_position(text, boundary, min_chars=min_chars):
                continue
            if clean_left > max(target_clean_len + 5, min_chars + 5):
                break
            candidates.append((abs(clean_left - target_clean_len), boundary))
        if candidates:
            candidates.sort()
            return cls._avoid_protected_cut(text, candidates[0][1], min_chars=min_chars)
        return cls._avoid_protected_cut(
            text,
            cls._index_after_clean_chars(text, max(min_chars, target_clean_len)),
            min_chars=min_chars,
        )

    @classmethod
    def _safe_boundaries(cls, text: str) -> set[int]:
        boundaries = {0, len(text)}
        for index, char in enumerate(text):
            if char in cls.ALL_PUNCT or char.isspace():
                boundaries.add(index + 1)
            if index + 1 < len(text):
                current_is_ascii = bool(re.match(r"[A-Za-z0-9.%+\-]", char))
                next_is_ascii = bool(re.match(r"[A-Za-z0-9.%+\-]", text[index + 1]))
                if current_is_ascii != next_is_ascii:
                    boundaries.add(index + 1)

        for word in cls.PROTECTED_WORDS:
            start = text.find(word)
            while start >= 0:
                boundaries.add(start)
                boundaries.add(start + len(word))
                start = text.find(word, start + 1)

        try:
            import jieba  # type: ignore

            offset = 0
            for token in jieba.cut(text, HMM=False):
                if not token:
                    continue
                found = text.find(token, offset)
                if found < 0:
                    offset += len(token)
                    continue
                boundaries.add(found)
                boundaries.add(found + len(token))
                offset = found + len(token)
        except Exception:
            pass

        return {boundary for boundary in boundaries if 0 <= boundary <= len(text)}

    @classmethod
    def _build_anchor_map(
        cls,
        texts: Sequence[str],
        words: Sequence[TimelineSegment],
        *,
        total_start: float,
        total_end: float,
    ) -> Dict[int, int]:
        ref_tokens: List[str] = []
        for text in texts:
            ref_tokens.extend(cls._alignment_tokens(text))
        asr_tokens: List[str] = []
        asr_token_word_indexes: List[int] = []
        for word_index, word in enumerate(words):
            tokens = cls._alignment_tokens(word.text)
            for token in tokens:
                asr_tokens.append(token)
                asr_token_word_indexes.append(word_index)
        if not ref_tokens or not asr_tokens:
            return {}

        matcher = difflib.SequenceMatcher(None, ref_tokens, asr_tokens, autojunk=False)
        total_duration = max(total_end - total_start, 0.1)
        jump_threshold = max(3.0, total_duration * 0.10)
        anchors: Dict[int, int] = {}
        for block in matcher.get_matching_blocks():
            if block.size <= 0:
                continue
            for offset in range(block.size):
                ref_index = block.a + offset
                asr_index = block.b + offset
                if asr_index >= len(asr_token_word_indexes):
                    continue
                word_index = asr_token_word_indexes[asr_index]
                predicted = total_start + total_duration * ((ref_index + 1) / max(len(ref_tokens), 1))
                if abs(words[word_index].end - predicted) > jump_threshold:
                    continue
                anchors[ref_index] = word_index
        return anchors

    @classmethod
    def _anchor_word_for_boundary(
        cls,
        sorted_anchors: Sequence[tuple[int, int]],
        *,
        boundary_token_index: int,
        total_tokens: int,
        total_start: float,
        total_end: float,
        search_radius: int,
        prefer_forward: bool = False,
    ) -> int | None:
        if not sorted_anchors:
            return None
        anchor_tokens = [item[0] for item in sorted_anchors]
        pos = bisect.bisect_left(anchor_tokens, boundary_token_index)
        candidates: List[tuple[int, int, int]] = []
        for check_pos in range(max(0, pos - search_radius), min(len(sorted_anchors), pos + search_radius + 1)):
            token_index, word_index = sorted_anchors[check_pos]
            distance = abs(token_index - boundary_token_index)
            if distance <= search_radius:
                direction_penalty = 0 if (token_index >= boundary_token_index if prefer_forward else token_index <= boundary_token_index) else 1
                candidates.append((direction_penalty, distance, word_index))
        if not candidates:
            return None
        candidates.sort()
        return candidates[0][2]

    @classmethod
    def _interpolate_anchor_time(
        cls,
        sorted_anchors: Sequence[tuple[int, int]],
        *,
        boundary_token_index: int,
        total_tokens: int,
        total_start: float,
        total_end: float,
        words: Sequence[TimelineSegment] | None = None,
        use_end: bool,
    ) -> float:
        if not sorted_anchors:
            ratio = (boundary_token_index + 1) / max(total_tokens, 1)
            return total_start + (total_end - total_start) * ratio
        anchor_tokens = [item[0] for item in sorted_anchors]
        pos = bisect.bisect_left(anchor_tokens, boundary_token_index)
        if words:
            if pos <= 0:
                first_token, first_word = sorted_anchors[0]
                if 0 <= first_word < len(words):
                    ratio = boundary_token_index / max(first_token, 1)
                    anchor_time = words[first_word].start
                    return total_start + (anchor_time - total_start) * max(0.0, min(1.0, ratio))
            if pos >= len(sorted_anchors):
                last_token, last_word = sorted_anchors[-1]
                if 0 <= last_word < len(words):
                    ratio = (boundary_token_index - last_token) / max(total_tokens - last_token, 1)
                    anchor_time = words[last_word].end
                    return anchor_time + (total_end - anchor_time) * max(0.0, min(1.0, ratio))
        if pos <= 0 or pos >= len(sorted_anchors):
            ratio = (boundary_token_index + 1) / max(total_tokens, 1)
            return total_start + (total_end - total_start) * ratio
        left_token, left_word = sorted_anchors[pos - 1]
        right_token, right_word = sorted_anchors[pos]
        if right_token <= left_token:
            ratio = (boundary_token_index + 1) / max(total_tokens, 1)
        else:
            ratio = (boundary_token_index - left_token) / (right_token - left_token)
        if words and 0 <= left_word < len(words) and 0 <= right_word < len(words):
            left_time = words[left_word].end
            right_time = words[right_word].start
            if right_time >= left_time:
                return left_time + (right_time - left_time) * max(0.0, min(1.0, ratio))
        return total_start + (total_end - total_start) * max(0.0, min(1.0, ratio))

    @classmethod
    def _alignment_tokens(cls, text: str) -> List[str]:
        normalized = unicodedata.normalize("NFKC", str(text or "")).lower()
        tokens: List[str] = []
        index = 0
        while index < len(normalized):
            char = normalized[index]
            if char.isspace() or cls._clean_len(char) <= 0:
                index += 1
                continue
            if re.match(r"[a-z0-9]+", char):
                start = index
                while index < len(normalized) and re.match(r"[a-z0-9.%+\-]", normalized[index]):
                    index += 1
                tokens.append(normalized[start:index])
                continue
            tokens.append(char)
            index += 1
        return tokens

    @classmethod
    def _avoid_protected_cut(cls, text: str, cut: int, min_chars: int = 2) -> int:
        for word in cls.PROTECTED_WORDS:
            start = text.find(word)
            while start >= 0:
                end = start + len(word)
                if start < cut < end:
                    candidate = start if cls._clean_len(text[:start]) >= min_chars else end
                    if cls._clean_len(text[:candidate]) >= min_chars:
                        return candidate
                    return cls._index_after_clean_chars(text, min_chars)
                start = text.find(word, start + 1)
        if cls._clean_len(text[:cut]) < min_chars:
            return cls._index_after_clean_chars(text, min_chars)
        return max(2, cut)

    @classmethod
    def _is_reasonable_boundary(cls, left_text: str, next_char: str) -> bool:
        if not left_text:
            return False
        last = left_text[-1]
        if last in "的地得":
            return False
        if next_char and next_char in "的了啊呀吧吗呢嘛么啦":
            return False
        if last in cls.ALL_PUNCT:
            return True
        return last in "了啊呀吧吗呢嘛么啦"

    @classmethod
    def _should_merge_forward_text(cls, text: str) -> bool:
        stripped = cls._strip_boundary_punctuation(text)
        return cls._clean_len(stripped) <= 4 and stripped.startswith(cls.FORWARD_MERGE_PREFIXES)

    @classmethod
    def _should_merge_first_segment_forward(
        cls,
        segments: Sequence[TimelineSegment],
        *,
        clean_len_limit: int,
        duration_limit: float,
    ) -> bool:
        if len(segments) <= 1:
            return False
        first = segments[0]
        clean_len = cls._clean_len(first.text)
        duration = max(first.end - first.start, 0.0)
        return clean_len <= clean_len_limit or duration < duration_limit

    @classmethod
    def _index_after_clean_chars(cls, text: str, min_chars: int) -> int:
        clean_seen = 0
        for index, char in enumerate(text):
            if cls._clean_len(char) > 0:
                clean_seen += 1
            if clean_seen >= min_chars:
                return index + 1
        return min(len(text), max(2, len(text)))

    @classmethod
    def _normalize_text(cls, text: str) -> str:
        text = str(text or "").replace("\r", "\n")
        text = re.sub(r"\s+", " ", text)
        return text.strip()

    @classmethod
    def _normalize_for_similarity(cls, text: str) -> str:
        normalized = unicodedata.normalize("NFKC", str(text or "")).lower()
        # Use CJK characters as the stable signal. This avoids false negatives
        # when numbers or English model names are spoken with different spellings.
        cjk = "".join(char for char in normalized if "\u4e00" <= char <= "\u9fff")
        if cjk:
            return cjk
        return "".join(char for char in normalized if char.isalnum())

    @classmethod
    def _strip_boundary_punctuation(cls, text: str) -> str:
        return cls.TRAILING_PUNCT_RE.sub("", str(text or "").strip())

    @classmethod
    def _clean_text(cls, text: str) -> str:
        # Python regex \w handling can vary for CJK across environments; keep
        # all alphanumeric characters explicitly so Chinese subtitle text
        # remains measurable while punctuation/spacing is ignored.
        return "".join(char for char in str(text or "") if char.isalnum())

    @classmethod
    def _clean_len(cls, text: str) -> int:
        return len(cls._clean_text(text))

    @staticmethod
    def _safe_float(value: Any, fallback: float) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return fallback

    @staticmethod
    def _safe_optional_float(value: Any) -> float | None:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _safe_optional_int(value: Any) -> int | None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _env_int(name: str, fallback: int) -> int:
        try:
            return int(str(os.getenv(name) or "").strip() or fallback)
        except (TypeError, ValueError):
            return fallback

    @staticmethod
    def _env_float(name: str, fallback: float) -> float:
        try:
            return float(str(os.getenv(name) or "").strip() or fallback)
        except (TypeError, ValueError):
            return fallback

    @staticmethod
    def _join_text(left: str, right: str) -> str:
        if not left:
            return right
        if not right:
            return left
        if re.search(r"[A-Za-z0-9]$", left) and re.search(r"^[A-Za-z0-9]", right):
            return f"{left} {right}"
        return f"{left}{right}"
