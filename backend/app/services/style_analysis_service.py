from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Optional

from app.config import AppConfig
from app.core.llm_client import LLMClient
from app.core.local_db import get_data_dir
from app.core.prompt_loader import load_prompt
from app.services.extract_service import ExtractService
from app.settings import settings


logger = logging.getLogger("uvicorn.error")

STYLE_ANALYSIS_PROMPT = """你是一名资深短视频文案风格分析师。你的任务是从一段原始文案中提炼出完整的写作风格画像，输出一份结构化的"风格描述卡"。

这份风格描述卡会在后续被附加到文案生成请求中，让另一个模型参考着写出风格一致的新文案。所以你的输出必须清晰、具体、可直接作为风格参考使用。

请从以下维度逐一提炼（如果某个维度在原文中不明显，可以简要说明或跳过）：

【开头方式】
先抛结论、先抛冲突、先问问题、先制造反差、直接陈述，还是其他方式？描述具体手法。

【语气与人设】
理性、犀利、强势、劝导、口语化、陪伴感、压迫感、幽默调侃、冷静分析——属于哪种？用几个关键词概括，并举出原文中的语气特征（不要照搬原句）。

【节奏结构】
短句密集、层层递进、先打痛点再给方法、分点展开、一气呵成——结构是怎样的？段落长短、总体篇幅节奏如何？

【论证方式】
对比、反问、举例、拆解、重复强调、金句化表达——常用哪些手法？

【文案颗粒度】
句子偏长还是短？信息密度高还是低？口播感强不强？是否有明显的停顿/换气节奏？

【情绪驱动】
制造焦虑、期待、认同、紧迫感，还是偏冷静客观？情绪的强度和变化曲线如何？

【结尾动作】
总结收束、号召行动、提醒关注收藏、留悬念、金句结尾——用的是哪种？

请严格遵守以下要求：
1. 不要照搬原文中的具体事实、人物、品牌、案例、数字、时间、事件。
2. 不要输出对原文内容的总结或概括。
3. 每个维度用【】标记，保持结构清晰。
4. 描述要具体、可操作，避免"风格独特""比较生动"这类空泛表述。
5. 只输出风格描述卡正文，不要加标题、前言、总结或额外解释。
"""


class StyleAnalysisService:
    """Analyze a short-video link into a reusable writing style prompt."""

    def __init__(
        self,
        extract_service: Optional[ExtractService] = None,
        llm_client: Optional[LLMClient] = None,
        config: Optional[AppConfig] = None,
    ) -> None:
        self._extract_service = extract_service or ExtractService()
        self._llm = llm_client
        self._config = config

    def analyze_link(
        self,
        source_link: str,
        user_id: str = "default_user",
        progress_callback: Optional[Callable[[float, str], None]] = None,
    ) -> dict:
        clean_link = source_link.strip()
        if not clean_link:
            raise ValueError("sourceLink cannot be empty")

        save_dir = Path(get_data_dir()) / "media" / "temp" / "style-template-downloads"
        result = {}
        video_path = None
        try:
            logger.info("[风格解析] 开始处理分享链接")
            if progress_callback:
                progress_callback(0.08, "正在准备解析参考视频")

            def extract_progress(progress: float, message: str) -> None:
                if progress_callback:
                    progress_callback(0.08 + 0.52 * float(progress), message)

            result = self._extract_service.extract_from_link(
                clean_link,
                save_dir=str(save_dir),
                enhance_audio=True,
                user_id=user_id,
                progress_callback=extract_progress,
            )
            video_path = str(result.get("video_path", "") or "").strip()

            source_text = str(result.get("text", "") or "").strip()
            if not source_text:
                raise ValueError("No copy could be extracted from the video")

            logger.info(
                "[风格解析] 文案提取完成，平台=%s，文案长度=%s字",
                str(result.get("platform", "") or "").strip() or "未知",
                len(source_text),
            )
            if progress_callback:
                progress_callback(0.68, "参考文案已提取，正在分析表达风格")

            llm_client = self._get_llm_client(user_id)
            model = self._get_model_name(user_id)
            logger.info("[风格解析] 开始调用大模型生成风格提示词，模型=%s", model)
            prompt = llm_client.chat(
                messages=[
                    {"role": "system", "content": load_prompt("style_analysis", STYLE_ANALYSIS_PROMPT)},
                    {"role": "user", "content": source_text},
                ],
                model=model,
                stream=False,
                temperature=0.3,
                max_tokens=1024,
            )

            prompt_text = str(prompt or "").strip()
            if progress_callback:
                progress_callback(0.94, "风格分析完成，正在整理结果")
            logger.info("[风格解析] 风格提示词生成完成，结果长度=%s字", len(prompt_text))

            return {
                "prompt": prompt_text,
                "sourceText": source_text,
                "platform": str(result.get("platform", "") or "").strip(),
                "model": model,
            }
        except Exception:
            logger.exception("[风格解析] 处理失败")
            raise
        finally:
            if video_path:
                try:
                    path = Path(video_path)
                    if path.exists():
                        path.unlink()
                        logger.info("[风格解析] 已清理临时视频: %s", path.name)
                except Exception:
                    pass

    def _get_config(self, user_id: str = "default_user") -> AppConfig:
        if self._config is not None:
            self._config.load()
            return self._config
        return AppConfig(user_id=user_id)

    def _get_llm_client(self, user_id: str = "default_user") -> LLMClient:
        if self._llm is not None:
            return self._llm
        config = self._get_config(user_id)
        api_key = str(config.get_llm_api_key() or "").strip()
        base_url = str(config.get("llm_base_url", "") or "").strip() or None
        return LLMClient(api_key=api_key, base_url=base_url)

    def _get_model_name(self, user_id: str = "default_user") -> str:
        selected_model = str(self._get_config(user_id).get_selected_model() or "").strip()
        legacy_models = {"deepseek-ai/DeepSeek-V3", "qwen3-vl-flash", "GLM-4.6"}
        if selected_model and selected_model not in legacy_models:
            return selected_model
        return settings.DEFAULT_TEXT_MODEL
