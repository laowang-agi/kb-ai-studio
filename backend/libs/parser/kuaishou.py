"""快手视频解析器（纯 HTTP 协议直连，零浏览器模拟）"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict

from .base import BaseParser
from .kuaishou_protocol import (
    KuaishouProtocolError,
    extract_kuaishou_photo_id,
    extract_kuaishou_with_protocol,
    is_allowed_kuaishou_share_url,
    resolve_kuaishou_share_target,
)


logger = logging.getLogger(__name__)
_TRAILING_SHARE_URL_PUNCTUATION = "'\"<>，。！？；：、）】}>)],.;:!?"
_EMOJI_RE = re.compile(
    "["
    "\U0001F600-\U0001F64F"
    "\U0001F300-\U0001F5FF"
    "\U0001F680-\U0001F6FF"
    "\U0001F700-\U0001F7FF"
    "\U0001F800-\U0001F8FF"
    "\U0001F900-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\U0001F1E0-\U0001F1FF"
    "\U00002600-\U000027BF"
    "\U0000FE00-\U0000FE0F"
    "\U0000200D"
    "]+",
    flags=re.UNICODE,
)


def clean_text(text: str) -> str:
    """去除 emoji 与空白换行，保留完整中英文与标点。"""
    if not text:
        return ""
    cleaned = _EMOJI_RE.sub("", str(text))
    return re.sub(r"\s+", " ", cleaned).strip()


class KuaishouParser(BaseParser):
    """快手视频纯协议直连解析器"""

    def __init__(self) -> None:
        super().__init__()
        self.platform = "快手"

    def parse(self, share_url: str) -> Dict[str, Any]:
        """通过纯 HTTP 协议解析快手分享链接或口令文本。"""
        try:
            url = self.extract_url_from_share_text(str(share_url or ""))
            if not url:
                return {
                    "success": False,
                    "platform": self.platform,
                    "error": "未找到有效的分享链接",
                    "error_code": "unsupported_url",
                }
            url = url.rstrip(_TRAILING_SHARE_URL_PUNCTUATION)
            if not is_allowed_kuaishou_share_url(url):
                return {
                    "success": False,
                    "platform": self.platform,
                    "error": "仅支持有效的快手分享链接",
                    "error_code": "unsupported_url",
                }

            target = resolve_kuaishou_share_target(url)
            video_info = self._get_video_info(
                target.resolved_url,
                photo_id=target.photo_id,
            )
            if video_info and video_info.get("_error"):
                result: Dict[str, Any] = {
                    "success": False,
                    "platform": self.platform,
                    "error": video_info.get("_error"),
                }
                if video_info.get("_error_code"):
                    result["error_code"] = video_info.get("_error_code")
                return result

            if video_info:
                return {
                    "success": True,
                    "platform": self.platform,
                    "title": video_info.get("title", ""),
                    "author": video_info.get("author", ""),
                    "video_url": video_info.get("video_url", ""),
                    "video_url_raw": video_info.get("video_url_raw", ""),
                    "video_url_candidates": video_info.get(
                        "video_url_candidates", []
                    ),
                    "cover_url": video_info.get("cover_url", ""),
                    "desc": video_info.get("desc", ""),
                    "images": video_info.get("images", []),
                    "duration_ms": video_info.get("duration_ms"),
                    "source": video_info.get("source", "protocol_h5"),
                    "video_id": target.photo_id,
                }

            return {
                "success": False,
                "platform": self.platform,
                "error": "快手链接解析失败，请稍后重试",
                "error_code": "kuaishou_parse_failed",
            }
        except KuaishouProtocolError as exc:
            return {
                "success": False,
                "platform": self.platform,
                "error": exc.user_message,
                "error_code": exc.code,
            }
        except Exception:
            logger.warning("[快手解析] 纯协议解析异常", exc_info=True)
            return {
                "success": False,
                "platform": self.platform,
                "error": "快手链接解析失败，请稍后重试",
                "error_code": "kuaishou_parse_failed",
            }

    def _extract_video_id(self, url: str) -> str:
        """兼容内部调用：从快手作品链接提取 photoId。"""
        return extract_kuaishou_photo_id(url)

    def _get_video_info(
        self,
        url: str,
        *,
        photo_id: str = "",
    ) -> Dict[str, Any]:
        resolved_id = str(photo_id or "").strip() or self._extract_video_id(url)
        if not resolved_id:
            return {
                "_error": "无法识别该快手作品，请检查分享链接是否完整",
                "_error_code": "kuaishou_invalid_video_id",
            }
        protocol_result = extract_kuaishou_with_protocol(
            resolved_id,
            resolved_url=url,
        )
        if not protocol_result:
            return {}
        if protocol_result.get("_error"):
            return protocol_result

        protocol_result["title"] = clean_text(
            str(protocol_result.get("title") or "")
        )
        protocol_result["author"] = clean_text(
            str(protocol_result.get("author") or "")
        )
        protocol_result["desc"] = clean_text(
            str(protocol_result.get("desc") or "")
        )
        return protocol_result
