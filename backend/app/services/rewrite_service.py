"""
Rewrite service backed by SQLite templates.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Generator, Optional

from app.core.local_db import get_connection, get_data_dir, init_local_db
from app.core.llm_client import LLMClient, LLMClientError, get_llm_client, get_selected_text_model
from app.settings import settings

SYSTEM_TEMPLATE_NAME = "系统默认模板"
DEFAULT_USER_ID = "default_user"
SENTINEL_START = "<<<原文>>>"
SENTINEL_END = "<<<原文完>>>"
MAX_REWRITE_REPAIR_ROUNDS = 4
DEDUP_MAX_RUN = 12
DEDUP_MAX_TRIGRAM = 0.35


@dataclass(frozen=True)
class RewriteLengthGuard:
    original_chars: int
    min_chars: int
    max_chars: int


@dataclass(frozen=True)
class RewritePromptRequest:
    messages: list[dict[str, str]]
    guard: RewriteLengthGuard | None


@dataclass(frozen=True)
class RewriteCandidate:
    output: str
    chars: int
    length_ok: bool
    dedup_ok: bool
    dev: int
    run_len: int
    trigram_overlap: float


class RewriteService:
    """AI rewrite service with per-user template storage."""

    def __init__(self, llm_client: LLMClient | None = None, templates_dir: Optional[Path] = None):
        self._llm = llm_client
        self._legacy_templates_file = Path(templates_dir or "data/templates") / "rewrite_templates.json"
        init_local_db()
        self._migrate_legacy_templates_if_needed()
        self._ensure_system_template(DEFAULT_USER_ID)

    def rewrite_text(self, text: str, template: str = None, model: str = None, user_id: str = DEFAULT_USER_ID) -> str:
        prompt_request = self._build_prompt_request(text, template, user_id)
        max_tokens = self._max_tokens_for_text(text) if prompt_request.guard else 4096
        print(f"[文案生成] 开始，输入字数={len(str(text or ''))}", flush=True)
        try:
            result = self._llm_for_user(user_id).chat(
                messages=prompt_request.messages,
                model=model or get_selected_text_model(user_id),
                stream=False,
                temperature=0.5 if prompt_request.guard else 0.7,
                max_tokens=max_tokens,
            )
            output = self._normalize_rewrite_result(result)
            first_chars = self._count_non_whitespace(output)
            repair_rounds = 0
            candidates: list[RewriteCandidate] = []
            if prompt_request.guard:
                candidates.append(self._build_candidate(text, output, prompt_request.guard))
                while (
                    repair_rounds < MAX_REWRITE_REPAIR_ROUNDS
                    and not self._has_ideal_candidate(candidates)
                ):
                    repair_rounds += 1
                    repair_base = self._pick_repair_base_candidate(candidates)
                    repaired = self._llm_for_user(user_id).chat(
                        messages=self._build_repair_messages(
                            prompt_request.messages,
                            repair_base.output,
                            prompt_request.guard,
                            text,
                        ),
                        model=model or get_selected_text_model(user_id),
                        stream=False,
                        temperature=0.4,
                        max_tokens=max_tokens,
                    )
                    output = self._normalize_rewrite_result(repaired)
                    candidates.append(self._build_candidate(text, output, prompt_request.guard))
                selected_candidate = self._pick_best_candidate(candidates)
                output = selected_candidate.output
            else:
                selected_candidate = None
        except Exception:
            print("[文案生成] 失败：模型调用异常", flush=True)
            raise

        if prompt_request.guard:
            final_chars = selected_candidate.chars if selected_candidate else self._count_non_whitespace(output)
            final_run = selected_candidate.run_len if selected_candidate else self._longest_common_run(text, output)
            final_trigram = selected_candidate.trigram_overlap if selected_candidate else self._trigram_overlap(text, output)
            final_dedup_ok = selected_candidate.dedup_ok if selected_candidate else self._dedup_ok(text, output)
            print(
                "[文案生成] 字数守卫: "
                f"原文{prompt_request.guard.original_chars}字 "
                f"目标[{prompt_request.guard.min_chars},{prompt_request.guard.max_chars}] "
                f"首稿{first_chars}字 "
                f"终稿{final_chars}字 修复{repair_rounds}轮 "
                f"最长相同{final_run}字 trigram{final_trigram:.0%} 去重{final_dedup_ok}",
                flush=True,
            )
        print(f"[文案生成] 完成，输出字数={len(output)}", flush=True)
        return output

    def rewrite_text_stream(
        self,
        text: str,
        template: str = None,
        model: str = None,
        user_id: str = DEFAULT_USER_ID,
    ) -> Generator[str, None, None]:
        prompt_request = self._build_prompt_request(text, template, user_id)
        return self._llm_for_user(user_id).chat(
            messages=prompt_request.messages,
            model=model or get_selected_text_model(user_id),
            stream=True,
            temperature=0.5 if prompt_request.guard else 0.7,
            max_tokens=self._max_tokens_for_text(text) if prompt_request.guard else 4096,
        )

    def _llm_for_user(self, user_id: str = DEFAULT_USER_ID) -> LLMClient:
        return self._llm or get_llm_client(user_id)

    @staticmethod
    def _normalize_rewrite_result(result: object) -> str:
        text = str(result or "").strip()
        if not text:
            print("[文案生成] 失败：模型返回空内容", flush=True)
            raise LLMClientError("模型没有返回文案内容，请检查模型设置或稍后重试。")
        return text

    def _build_messages(self, text: str, template: str = None, user_id: str = DEFAULT_USER_ID) -> list:
        return self._build_prompt_request(text, template, user_id).messages

    def _build_prompt_request(
        self,
        text: str,
        template: str = None,
        user_id: str = DEFAULT_USER_ID,
    ) -> RewritePromptRequest:
        system_prompt = self._resolve_system_prompt(template, user_id)
        guard = self._build_length_guard(text) if self._should_enable_length_guard(system_prompt) else None
        user_message = self._build_guarded_user_message(text, guard) if guard else str(text or "")
        return RewritePromptRequest(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message},
            ],
            guard=guard,
        )

    def _resolve_system_prompt(self, template: str = None, user_id: str = DEFAULT_USER_ID) -> str:
        return str(template or self.load_template(SYSTEM_TEMPLATE_NAME, user_id) or settings.REWRITE_PROMPT)

    @staticmethod
    def _should_enable_length_guard(system_prompt: str) -> bool:
        return SENTINEL_START in str(system_prompt or "")

    @staticmethod
    def _build_length_guard(text: str) -> RewriteLengthGuard:
        original_chars = RewriteService._count_non_whitespace(text)
        delta = max(math.ceil(original_chars * 0.03), 10)
        return RewriteLengthGuard(
            original_chars=original_chars,
            min_chars=max(0, original_chars - delta),
            max_chars=original_chars + delta,
        )

    @staticmethod
    def _build_guarded_user_message(text: str, guard: RewriteLengthGuard) -> str:
        return (
            f"{SENTINEL_START}\n"
            f"{str(text or '')}\n"
            f"{SENTINEL_END}\n\n"
            f"改写稿字数必须控制在 {guard.min_chars} 到 {guard.max_chars} 字之间，"
            f"建议尽量接近 {guard.original_chars} 字（按非空白字符计），不要贴着上下限写。"
        )

    @staticmethod
    def _build_repair_messages(
        original_messages: list[dict[str, str]],
        draft: str,
        guard: RewriteLengthGuard,
        original_text: str,
    ) -> list[dict[str, str]]:
        draft_chars = RewriteService._count_non_whitespace(draft)
        target_min, target_max = RewriteService._repair_target_range(guard)
        if draft_chars > guard.max_chars:
            distance = draft_chars - guard.original_chars
            action_text = (
                f"当前比目标多约 {max(distance, draft_chars - guard.max_chars)} 字。"
                f"请压缩到 {target_min} 到 {target_max} 字之间，低于 {guard.min_chars} 字不合格；"
                "宁可保留一两个短连接，也不要删到下限外。优先删掉冗余修饰、重复解释和可有可无的语气词，保留数字、顺序和核心论点。"
            )
        elif draft_chars < guard.min_chars:
            distance = guard.original_chars - draft_chars
            action_text = (
                f"当前比目标少约 {max(distance, guard.min_chars - draft_chars)} 字。"
                f"请扩充到 {target_min} 到 {target_max} 字之间，高于 {guard.max_chars} 字不合格；"
                "只能补回原文已有的条件、转折、论据或口语连接，不要新增事实，也不要恢复原文连续5字以上的说法。"
            )
        else:
            action_text = (
                f"字数已经在 {guard.min_chars} 到 {guard.max_chars} 字范围内，本轮重点修去重。"
                f"请尽量保持在 {target_min} 到 {target_max} 字之间，不要大幅增删内容。"
            )
        dedup_feedback = RewriteService._build_dedup_feedback(original_text, draft)
        system_prompt = original_messages[0]["content"] if original_messages else ""
        return [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": (
                    "下面先给你【原文】，再给你【上一版改写稿】。请在【上一版改写稿】的基础上做修正，"
                    "参照【原文】确保论点、数据、条件、顺序都不丢失、不新增事实，"
                    "但绝对不要把句子改回和原文一样的说法。\n\n"
                    f"{SENTINEL_START}\n{str(original_text or '')}\n{SENTINEL_END}\n\n"
                    f"<<<上一稿>>>\n{str(draft or '')}\n<<<上一稿完>>>\n\n"
                    f"刚才的改写稿为 {draft_chars} 字，目标区间是 {guard.min_chars} 到 {guard.max_chars} 字。"
                    f"{action_text}"
                    f"{dedup_feedback}"
                    "只输出修正后的文案正文，不要输出说明、标题、字数统计或 Markdown。"
                ),
            },
        ]

    @staticmethod
    def _repair_target_range(guard: RewriteLengthGuard) -> tuple[int, int]:
        inner_delta = max(math.ceil(guard.original_chars * 0.015), 5)
        return (
            max(guard.min_chars, guard.original_chars - inner_delta),
            min(guard.max_chars, guard.original_chars + inner_delta),
        )

    @staticmethod
    def _count_non_whitespace(text: str) -> int:
        return len(re.sub(r"\s+", "", str(text or "")))

    @staticmethod
    def _max_tokens_for_text(text: str) -> int:
        return min(8192, max(2048, len(str(text or "")) * 2))

    @staticmethod
    def _build_candidate(original_text: str, output: str, guard: RewriteLengthGuard) -> RewriteCandidate:
        chars = RewriteService._count_non_whitespace(output)
        run_fragment = RewriteService._longest_common_fragment(original_text, output)
        run_len = len(run_fragment)
        trigram_overlap = RewriteService._trigram_overlap(original_text, output)
        return RewriteCandidate(
            output=output,
            chars=chars,
            length_ok=guard.min_chars <= chars <= guard.max_chars,
            dedup_ok=run_len <= DEDUP_MAX_RUN,
            dev=abs(chars - guard.original_chars),
            run_len=run_len,
            trigram_overlap=trigram_overlap,
        )

    @staticmethod
    def _has_ideal_candidate(candidates: list[RewriteCandidate]) -> bool:
        return any(RewriteService._is_ideal_candidate(candidate) for candidate in candidates)

    @staticmethod
    def _is_ideal_candidate(candidate: RewriteCandidate) -> bool:
        return (
            candidate.length_ok
            and candidate.dedup_ok
            and candidate.trigram_overlap <= DEDUP_MAX_TRIGRAM
        )

    @staticmethod
    def _pick_best_candidate(candidates: list[RewriteCandidate]) -> RewriteCandidate:
        ideal = [candidate for candidate in candidates if RewriteService._is_ideal_candidate(candidate)]
        if ideal:
            return min(ideal, key=lambda candidate: (candidate.dev, candidate.run_len, candidate.trigram_overlap))

        length_and_dedup = [candidate for candidate in candidates if candidate.length_ok and candidate.dedup_ok]
        if length_and_dedup:
            return min(length_and_dedup, key=lambda candidate: (candidate.dev, candidate.trigram_overlap, candidate.run_len))

        dedup_ok = [candidate for candidate in candidates if candidate.dedup_ok]
        if dedup_ok:
            return min(dedup_ok, key=lambda candidate: (candidate.dev, candidate.trigram_overlap, candidate.run_len))

        selected = min(candidates, key=lambda candidate: (candidate.run_len, candidate.dev, candidate.trigram_overlap))
        print(
            f"[文案生成] 去重护栏未达标，返回最优近似稿 run={selected.run_len}",
            flush=True,
        )
        return selected

    @staticmethod
    def _pick_repair_base_candidate(candidates: list[RewriteCandidate]) -> RewriteCandidate:
        length_and_dedup = [candidate for candidate in candidates if candidate.length_ok and candidate.dedup_ok]
        if length_and_dedup:
            return min(length_and_dedup, key=lambda candidate: (candidate.trigram_overlap, candidate.dev, candidate.run_len))

        length_ok = [candidate for candidate in candidates if candidate.length_ok]
        if length_ok:
            return min(length_ok, key=lambda candidate: (candidate.run_len, candidate.trigram_overlap, candidate.dev))

        dedup_ok = [candidate for candidate in candidates if candidate.dedup_ok]
        if dedup_ok:
            return min(dedup_ok, key=lambda candidate: (candidate.dev, candidate.trigram_overlap, candidate.run_len))
        return min(candidates, key=lambda candidate: (candidate.run_len, candidate.dev, candidate.trigram_overlap))

    @staticmethod
    def _build_dedup_feedback(original_text: str, draft: str) -> str:
        fragment = RewriteService._longest_common_fragment(original_text, draft)
        if len(fragment) <= DEDUP_MAX_RUN:
            trigram = RewriteService._trigram_overlap(original_text, draft)
            if trigram > DEDUP_MAX_TRIGRAM:
                return (
                    f"另外，这稿最长连续相同片段为 {len(fragment)} 字，3-gram 重合率偏高（约 {trigram:.0%}）。"
                    f"修字数时必须继续保持最长连续相同片段不超过 {DEDUP_MAX_RUN} 字，并尽量替换相似表达，"
                    "但人名、品牌名、专有名词和数字可以保留。"
                )
            return (
                f"另外，这稿最长连续相同片段为 {len(fragment)} 字，去重已经达标；"
                f"修字数时必须继续保持最长连续相同片段不超过 {DEDUP_MAX_RUN} 字，不要为了省字照搬原文。"
            )
        return (
            f"另外，你这稿里「{fragment}」这段和原文几乎一样，必须彻底换一种说法，"
            f"其余与原文连续相同超过{DEDUP_MAX_RUN}字的片段也要一并改写。"
            "但人名、品牌名、专有名词、固定政策术语和数字可以保留。"
        )

    @classmethod
    def _dedup_ok(cls, original_text: str, rewrite: str) -> bool:
        return cls._longest_common_run(original_text, rewrite) <= DEDUP_MAX_RUN

    @staticmethod
    def _longest_common_run(a: str, b: str) -> int:
        return len(RewriteService._longest_common_fragment(a, b))

    @staticmethod
    def _longest_common_fragment(a: str, b: str) -> str:
        left = RewriteService._clean_for_dedup(a)
        right = RewriteService._clean_for_dedup(b)
        if not left or not right:
            return ""

        previous = [0] * (len(right) + 1)
        best_len = 0
        best_end = 0
        for i, left_char in enumerate(left, start=1):
            current = [0] * (len(right) + 1)
            for j, right_char in enumerate(right, start=1):
                if left_char == right_char:
                    current[j] = previous[j - 1] + 1
                    if current[j] > best_len:
                        best_len = current[j]
                        best_end = i
            previous = current
        return left[best_end - best_len:best_end]

    @staticmethod
    def _trigram_overlap(a: str, b: str) -> float:
        left = RewriteService._clean_for_dedup(a)
        right = RewriteService._clean_for_dedup(b)
        if len(right) < 3:
            return 0.0
        original_grams = {left[index:index + 3] for index in range(len(left) - 2)}
        if not original_grams:
            return 0.0
        rewrite_grams = [right[index:index + 3] for index in range(len(right) - 2)]
        return sum(1 for gram in rewrite_grams if gram in original_grams) / len(rewrite_grams)

    @staticmethod
    def _clean_for_dedup(text: str) -> str:
        return re.sub(r"\s+", "", str(text or ""))

    def list_templates(self, user_id: str = DEFAULT_USER_ID) -> list[str]:
        resolved_user_id = self._resolve_user_id(user_id)
        self._ensure_system_template(resolved_user_id)
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT name
                FROM rewrite_templates
                WHERE user_id = ?
                ORDER BY is_system DESC, datetime(updated_at) DESC, name ASC
                """,
                (resolved_user_id,),
            ).fetchall()
        deduped: list[str] = []
        seen: set[str] = set()
        for row in rows:
            display_name = self._display_name(str(row["name"]))
            if display_name in seen:
                continue
            seen.add(display_name)
            deduped.append(display_name)
        return deduped

    def load_template(self, name: str, user_id: str = DEFAULT_USER_ID) -> str:
        target = str(name or "").strip()
        if not target:
            return ""

        resolved_user_id = self._resolve_user_id(user_id)
        self._ensure_system_template(resolved_user_id)
        storage_name = self._storage_name(resolved_user_id, target)
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT content
                FROM rewrite_templates
                WHERE name = ? AND user_id = ?
                """,
                (storage_name, resolved_user_id),
            ).fetchone()
            if row is None:
                row = conn.execute(
                    """
                    SELECT content
                    FROM rewrite_templates
                    WHERE name = ? AND user_id = ?
                    """,
                    (target, resolved_user_id),
                ).fetchone()
        return str(row["content"]) if row else ""

    def save_template(self, name: str, content: str, user_id: str = DEFAULT_USER_ID) -> tuple[bool, str]:
        template_name = str(name or "").strip()
        template_content = str(content or "").strip()
        resolved_user_id = self._resolve_user_id(user_id)
        if not template_name:
            return False, "模板名称不能为空"
        if not template_content:
            return False, "模板内容不能为空"

        storage_name = self._storage_name(resolved_user_id, template_name)
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        with get_connection() as conn:
            existing = conn.execute(
                "SELECT created_at, is_system FROM rewrite_templates WHERE name = ? AND user_id = ?",
                (storage_name, resolved_user_id),
            ).fetchone()
            created_at = existing["created_at"] if existing else now_str
            is_system = int(existing["is_system"]) if existing else int(template_name == SYSTEM_TEMPLATE_NAME)
            conn.execute(
                """
                INSERT INTO rewrite_templates (name, user_id, content, is_system, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, name) DO UPDATE SET
                    content = excluded.content,
                    is_system = excluded.is_system,
                    updated_at = excluded.updated_at
                """,
                (storage_name, resolved_user_id, template_content, is_system, created_at, now_str),
            )
        return True, "ok"

    def delete_template(self, name: str, user_id: str = DEFAULT_USER_ID) -> tuple[bool, str]:
        target = str(name or "").strip()
        resolved_user_id = self._resolve_user_id(user_id)
        if not target:
            return False, "模板名称不能为空"
        if target == SYSTEM_TEMPLATE_NAME:
            return False, "不能删除系统默认模板"

        with get_connection() as conn:
            deleted = conn.execute(
                "DELETE FROM rewrite_templates WHERE name = ? AND user_id = ?",
                (self._storage_name(resolved_user_id, target), resolved_user_id),
            ).rowcount
        if deleted == 0:
            return False, "模板不存在"
        return True, "ok"

    def reset_system_template(self, user_id: str = DEFAULT_USER_ID) -> str:
        """Overwrite the user's system template with the bundled factory default."""
        resolved_user_id = self._resolve_user_id(user_id)
        storage_name = self._storage_name(resolved_user_id, SYSTEM_TEMPLATE_NAME)
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        with get_connection() as conn:
            existing = conn.execute(
                "SELECT created_at FROM rewrite_templates WHERE name = ? AND user_id = ?",
                (storage_name, resolved_user_id),
            ).fetchone()
            created_at = existing["created_at"] if existing else now_str
            conn.execute(
                """
                INSERT INTO rewrite_templates (name, user_id, content, is_system, created_at, updated_at)
                VALUES (?, ?, ?, 1, ?, ?)
                ON CONFLICT(user_id, name) DO UPDATE SET
                    content = excluded.content,
                    is_system = 1,
                    updated_at = excluded.updated_at
                """,
                (storage_name, resolved_user_id, settings.REWRITE_PROMPT, created_at, now_str),
            )
        return settings.REWRITE_PROMPT

    def _ensure_system_template(self, user_id: str) -> None:
        resolved_user_id = self._resolve_user_id(user_id)
        storage_name = self._storage_name(resolved_user_id, SYSTEM_TEMPLATE_NAME)
        with get_connection() as conn:
            row = conn.execute(
                "SELECT name FROM rewrite_templates WHERE name = ? AND user_id = ?",
                (storage_name, resolved_user_id),
            ).fetchone()
            if row is None:
                row = conn.execute(
                    "SELECT name FROM rewrite_templates WHERE name = ? AND user_id = ?",
                    (SYSTEM_TEMPLATE_NAME, resolved_user_id),
                ).fetchone()
            if row:
                return
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
            conn.execute(
                """
                INSERT INTO rewrite_templates (name, user_id, content, is_system, created_at, updated_at)
                VALUES (?, ?, ?, 1, ?, ?)
                """,
                (storage_name, resolved_user_id, settings.REWRITE_PROMPT, now_str, now_str),
            )

    def _migrate_legacy_templates_if_needed(self) -> None:
        if not self._legacy_templates_file.exists():
            return

        try:
            payload = json.loads(self._legacy_templates_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return

        if not isinstance(payload, dict) or not payload:
            return

        with get_connection() as conn:
            existing_count = conn.execute("SELECT COUNT(1) AS count FROM rewrite_templates").fetchone()
            if existing_count and int(existing_count["count"]) > 0:
                return

            now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
            for raw_name, raw_content in payload.items():
                name = str(raw_name or "").strip()
                content = str(raw_content or "").strip()
                if not name or not content:
                    continue
                conn.execute(
                    """
                    INSERT INTO rewrite_templates (name, user_id, content, is_system, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self._storage_name(DEFAULT_USER_ID, name),
                        DEFAULT_USER_ID,
                        content,
                        int(name == SYSTEM_TEMPLATE_NAME),
                        now_str,
                        now_str,
                    ),
                )

    @staticmethod
    def _resolve_user_id(user_id: str) -> str:
        return str(user_id or DEFAULT_USER_ID).strip() or DEFAULT_USER_ID

    @staticmethod
    def _storage_name(user_id: str, display_name: str) -> str:
        return f"{RewriteService._resolve_user_id(user_id)}::{str(display_name or '').strip()}"

    @staticmethod
    def _display_name(storage_name: str) -> str:
        text = str(storage_name or "")
        if "::" in text:
            return text.split("::", 1)[1]
        return text
