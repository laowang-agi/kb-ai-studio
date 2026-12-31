"""
抖音视频解析器
"""

import json
import logging
import re
from typing import Any, Dict
from urllib.parse import parse_qs, urlencode, urljoin, urlparse, urlunparse

import httpx

from .base import BaseParser
from .douyin_browser import (
    CONTENT_UNAVAILABLE_MESSAGE,
    DouyinBrowserError,
    extract_douyin_with_browser,
    is_allowed_douyin_media_url,
    is_allowed_douyin_page_url,
    is_explicit_content_unavailable,
    is_public_dns_hostname,
)
from .douyin_protocol import extract_douyin_with_protocol


logger = logging.getLogger(__name__)
_TRAILING_SHARE_URL_PUNCTUATION = "'\"<>，。！？；：、）】}>)],.;:!?"


def clean_text(text: str) -> str:
    """
    清理文本，去除表情符号和特殊字符
    
    Args:
        text: 原始文本
        
    Returns:
        清理后的纯文本
    """
    if not text:
        return ""
    
    # 去除表情符号（emoji）
    # 匹配所有表情符号的Unicode范围
    emoji_pattern = re.compile(
        "["
        "\U0001F600-\U0001F64F"  # 表情符号
        "\U0001F300-\U0001F5FF"  # 符号和象形文字
        "\U0001F680-\U0001F6FF"  # 交通和地图符号
        "\U0001F1E0-\U0001F1FF"  # 旗帜
        "\U00002500-\U00002BEF"  # 中文标点、装饰符号
        "\U0001F900-\U0001F9FF"  # 补充符号和象形文字
        "\U0001FA00-\U0001FA6F"  # 扩展A
        "\U0001FA70-\U0001FAFF"  # 扩展B
        "]+",
        flags=re.UNICODE
    )
    
    # 去除表情符号
    text = emoji_pattern.sub('', text)
    
    # 去除多余的空格
    text = re.sub(r'\s+', ' ', text).strip()
    
    return text


class DouyinParser(BaseParser):
    """抖音视频解析器"""
    
    def __init__(self):
        super().__init__()
        self.platform = "抖音"
        
    def parse(self, share_url: str) -> Dict[str, Any]:
        """解析抖音分享链接"""
        try:
            # 从分享文本中提取URL
            url = self.extract_url_from_share_text(share_url)
            if not url:
                return {
                    'success': False,
                    'platform': self.platform,
                    'error': '未找到有效的分享链接'
                }
            url = url.rstrip(_TRAILING_SHARE_URL_PUNCTUATION)
            if not is_allowed_douyin_page_url(url):
                return {
                    'success': False,
                    'platform': self.platform,
                    'error': '仅支持 HTTPS 抖音分享链接',
                    'error_code': 'unsupported_url',
                }

            # 逐跳解析短链；每一跳都限制在抖音 HTTPS 域名内。一旦拿到
            # 作品 ID 就停止，不再额外下载可能触发 WAF 的完整作品页。
            real_url = self._resolve_share_url(url)
            
            # 从URL中提取视频ID
            video_id = self._extract_video_id(real_url)
            if not video_id:
                return {
                    'success': False,
                    'platform': self.platform,
                    'error': '无法提取视频ID'
                }
            
            # 获取视频信息
            video_info = self._get_video_info(real_url)
            
            if video_info and video_info.get('_error'):
                result = {
                    'success': False,
                    'platform': self.platform,
                    'error': video_info.get('_error'),
                }
                if video_info.get('_error_code'):
                    result['error_code'] = video_info.get('_error_code')
                return result

            if video_info:
                return {
                    'success': True,
                    'platform': self.platform,
                    'title': video_info.get('title', ''),
                    'author': video_info.get('author', ''),
                    'video_url': video_info.get('video_url', ''),
                    'video_url_raw': video_info.get('video_url_raw', ''),
                    'video_url_candidates': video_info.get('video_url_candidates', []),
                    'cover_url': video_info.get('cover_url', ''),
                    'desc': video_info.get('desc', ''),
                    'images': video_info.get('images', []),
                    'duration_ms': video_info.get('duration_ms'),
                    'source': video_info.get('source', 'legacy_router_data'),
                    'video_id': video_id,
                }
            else:
                return {
                    'success': False,
                    'platform': self.platform,
                    'error': '解析视频信息失败'
                }
                
        except DouyinBrowserError as exc:
            return {
                'success': False,
                'platform': self.platform,
                'error': exc.user_message,
                'error_code': exc.code,
            }
        except Exception:
            logger.warning("[抖音解析] 解析失败", exc_info=True)
            return {
                'success': False,
                'platform': self.platform,
                'error': '抖音链接解析失败，请稍后重试',
                'error_code': 'douyin_parse_failed',
            }

    def _resolve_share_url(self, url: str) -> str:
        """Resolve a Douyin short URL without following an unsafe redirect."""

        current_url = str(url or "").strip()
        headers = self.get_headers()
        dns_cache: dict[str, bool] = {}
        with httpx.Client(follow_redirects=False, timeout=self.timeout) as client:
            for _redirect_index in range(6):
                if not is_allowed_douyin_page_url(current_url):
                    raise DouyinBrowserError(
                        "unsafe_redirect", "抖音链接跳转到了不受支持的页面"
                    )
                current_host = urlparse(current_url).hostname or ""
                if not is_public_dns_hostname(current_host, dns_cache):
                    raise DouyinBrowserError(
                        "unsafe_redirect", "抖音链接跳转到了不受支持的页面"
                    )
                if self._extract_video_id(current_url):
                    return current_url

                response = client.get(current_url, headers=headers)
                if response.status_code not in {301, 302, 303, 307, 308}:
                    response.raise_for_status()
                    return str(response.url)
                location = str(response.headers.get("location") or "").strip()
                if not location:
                    raise DouyinBrowserError(
                        "redirect_missing", "抖音短链接未返回有效的作品地址"
                    )
                current_url = urljoin(current_url, location)

        raise DouyinBrowserError("redirect_loop", "抖音短链接跳转次数过多")
    
    def _extract_video_id(self, url: str) -> str:
        """从URL中提取视频ID"""
        # 抖音视频ID通常在URL中，格式如: /video/1234567890
        pattern = r'/video/(\d{15,22})(?:[/?#]|$)'
        match = re.search(pattern, url)
        if match:
            return match.group(1)
        
        # 尝试其他格式
        pattern = r'/(\d{15,22})(?:[/?#]|$)'
        match = re.search(pattern, url)
        if match:
            return match.group(1)
            
        return ""
    
    def _get_video_info(self, url: str) -> Dict[str, Any]:
        """Use the bounded public protocol first, then the browser fallback."""

        video_id = self._extract_video_id(url)
        if not video_id:
            return {"_error": "无法提取视频ID", "_error_code": "invalid_video_id"}
        protocol_result = extract_douyin_with_protocol(video_id)
        if protocol_result:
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

        logger.info("[抖音解析] HTTP 协议解析未命中，启用浏览器兼容解析")
        try:
            browser_result = extract_douyin_with_browser(video_id)
        except DouyinBrowserError as exc:
            return {"_error": exc.user_message, "_error_code": exc.code}

        browser_result["title"] = clean_text(str(browser_result.get("title") or ""))
        browser_result["author"] = clean_text(str(browser_result.get("author") or ""))
        browser_result["desc"] = clean_text(str(browser_result.get("desc") or ""))
        return browser_result

    def _get_video_info_from_router(self, url: str) -> Dict[str, Any]:
        """Read the historical ``window._ROUTER_DATA`` payload when present."""
        try:
            # 使用iesdouyin.com域名，这是原项目成功的关键
            video_id = self._extract_video_id(url)
            request_url = f"https://www.iesdouyin.com/share/video/{video_id}/"
            
            headers = self.get_headers()

            dns_cache: dict[str, bool] = {}
            with httpx.Client(follow_redirects=False, timeout=self.timeout) as client:
                current_url = request_url
                response = None
                for redirect_index in range(6):
                    if not is_allowed_douyin_page_url(current_url):
                        raise DouyinBrowserError(
                            "unsafe_redirect",
                            "抖音链接跳转到了不受支持的页面",
                        )
                    current_host = urlparse(current_url).hostname or ""
                    if not is_public_dns_hostname(current_host, dns_cache):
                        raise DouyinBrowserError(
                            "unsafe_redirect",
                            "抖音链接跳转到了不受支持的页面",
                        )
                    response = client.get(current_url, headers=headers)
                    if response.status_code not in {301, 302, 303, 307, 308}:
                        response.raise_for_status()
                        break
                    if redirect_index >= 5:
                        raise DouyinBrowserError(
                            "redirect_loop", "抖音页面跳转次数过多"
                        )
                    location = str(
                        response.headers.get("location") or ""
                    ).strip()
                    if not location:
                        raise DouyinBrowserError(
                            "redirect_missing",
                            "抖音页面未返回有效的作品地址",
                        )
                    current_url = urljoin(current_url, location)
                if response is None:
                    return {}
                
                # 使用正则表达式提取window._ROUTER_DATA（原项目的成功方法）
                pattern = re.compile(
                    pattern=r"window\._ROUTER_DATA\s*=\s*(.*?)</script>",
                    flags=re.DOTALL,
                )
                find_res = pattern.search(response.text)
                
                if not find_res or not find_res.group(1):
                    logger.info("[抖音解析] 旧版页面未返回 ROUTER_DATA")
                    return {}
                
                json_data = json.loads(find_res.group(1).strip())
                
                # 获取视频信息（支持视频和图集）
                VIDEO_ID_PAGE_KEY = "video_(id)/page"
                NOTE_ID_PAGE_KEY = "note_(id)/page"
                
                original_video_info = None
                if VIDEO_ID_PAGE_KEY in json_data.get("loaderData", {}):
                    original_video_info = json_data["loaderData"][VIDEO_ID_PAGE_KEY].get("videoInfoRes")
                elif NOTE_ID_PAGE_KEY in json_data.get("loaderData", {}):
                    original_video_info = json_data["loaderData"][NOTE_ID_PAGE_KEY].get("videoInfoRes")
                
                if not original_video_info:
                    logger.info("[抖音解析] 旧版页面未返回 videoInfoRes")
                    return {}
                
                if len(original_video_info.get("item_list", [])) == 0:
                    if is_explicit_content_unavailable(original_video_info):
                        return {
                            "_error": CONTENT_UNAVAILABLE_MESSAGE,
                            "_error_code": "content_unavailable",
                        }

                    # An empty list without a platform notice is ambiguous and
                    # now commonly means that the legacy SSR contract changed.
                    # Let the public browser path make the authoritative call.
                    return {}
                
                data = original_video_info["item_list"][0]
                
                # 获取图集图片
                images = []
                if "images" in data and isinstance(data["images"], list):
                    for img in data["images"]:
                        if ("url_list" in img and 
                            isinstance(img["url_list"], list) and 
                            len(img["url_list"]) > 0):
                            images.append(img["url_list"][0])
                
                # 获取视频播放地址并升级质量
                video_url = ""
                video_url_raw = ""
                if data.get("video", {}).get("play_addr", {}).get("url_list"):
                    original_url = data["video"]["play_addr"]["url_list"][0]

                    # 构造有/无水印两个候选，并升级分辨率
                    watermark_url = self._upgrade_video_quality(original_url, keep_watermark=True)
                    no_watermark_url = self._upgrade_video_quality(original_url, keep_watermark=False)

                    video_url_raw = no_watermark_url

                    # 如果是图集，视频URL置空
                    if len(images) > 0:
                        video_url = ""
                    else:
                        # 依次尝试候选URL获取可用直链（含 line 参数降级）
                        video_url = self._get_best_video_url([no_watermark_url, watermark_url])
                
                # 提取并清理文本
                raw_title = data.get('desc', '')
                raw_author = data.get('author', {}).get('nickname', '')
                
                return {
                    'title': clean_text(raw_title),
                    'author': clean_text(raw_author),
                    'video_url': video_url,
                    'video_url_raw': video_url_raw,
                    'video_url_candidates': [video_url] if video_url else [],
                    'cover_url': data.get('video', {}).get('cover', {}).get('url_list', [''])[0],
                    'desc': clean_text(raw_title),
                    'images': images,
                    'duration_ms': data.get('duration') or data.get('video', {}).get('duration'),
                    'source': 'legacy_router_data',
                }

        except Exception:
            logger.info("[抖音解析] 旧版页面解析失败，将尝试兼容路径", exc_info=True)
            return {}

    def _upgrade_video_quality(self, original_url: str, keep_watermark: bool = False) -> str:
        """智能升级视频质量，支持保留/去除水印"""
        if not original_url:
            return ""
        
        video_url = original_url

        # 是否保留水印
        if keep_watermark:
            if "playwm" not in video_url and "play" in video_url:
                video_url = video_url.replace("play", "playwm", 1)
        else:
            video_url = video_url.replace("playwm", "play")
        
        # 定义质量升级映射
        quality_upgrades = {
            "ratio=360p": "ratio=1080p",
            "ratio=480p": "ratio=1080p",
            "ratio=540p": "ratio=1080p",
            "ratio=720p": "ratio=1080p"
        }
        
        # 尝试升级现有的质量参数
        for old_quality, new_quality in quality_upgrades.items():
            if old_quality in video_url:
                video_url = video_url.replace(old_quality, new_quality)
                break
        else:
            # 如果没有ratio参数，尝试添加1080p
            if "ratio=" not in video_url:
                separator = "&" if "?" in video_url else "?"
                video_url = f"{video_url}{separator}ratio=1080p"
        
        return video_url
    
    def _get_video_redirect_url(self, video_url: str) -> str:
        """Resolve one safe Douyin media redirect without following it."""

        candidate = str(video_url or "").strip()
        if not is_allowed_douyin_media_url(candidate):
            return ""
        dns_cache: dict[str, bool] = {}
        candidate_host = urlparse(candidate).hostname or ""
        if not is_public_dns_hostname(candidate_host, dns_cache):
            return ""
        try:
            with httpx.Client(follow_redirects=False, timeout=self.timeout) as client:
                with client.stream(
                    "GET", candidate, headers=self.get_headers()
                ) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location = str(response.headers.get("location") or "").strip()
                        if not location:
                            return ""
                        resolved = urljoin(candidate, location)
                        if not is_allowed_douyin_media_url(resolved):
                            return ""
                        resolved_host = urlparse(resolved).hostname or ""
                        if not is_public_dns_hostname(resolved_host, dns_cache):
                            return ""
                        return resolved
                    response.raise_for_status()
                    return candidate
        except Exception:
            return ""

    def _get_best_video_url(self, candidates: list[str]) -> str:
        """依次尝试候选URL，必要时切换line参数获取可用直链（仅针对抖音）"""
        for candidate in candidates:
            if not candidate:
                continue

            parsed = urlparse(candidate)
            parsed_line = parse_qs(parsed.query).get("line", [None])[0]

            # line 尝试序列：优先 1 -> 0 -> 2 -> 原始（去重）
            line_values = []
            for val in [1, 0, 2, parsed_line]:
                try:
                    intval = int(val) if val is not None else None
                except (TypeError, ValueError):
                    continue
                if intval not in line_values:
                    line_values.append(intval)

            def _with_line(url_str: str, line_val: int | None) -> str:
                if line_val is None:
                    return url_str
                q = parse_qs(urlparse(url_str).query)
                q["line"] = [str(line_val)]
                return urlunparse(urlparse(url_str)._replace(query=urlencode(q, doseq=True)))

            for line_val in line_values or [None]:
                url_to_try = _with_line(candidate, line_val)
                try:
                    final_url = self._get_video_redirect_url(url_to_try)
                    if final_url:
                        print(f"[尝试] 直链获取成功 (line={line_val})")
                        return final_url
                except Exception as exc:
                    print(f"[抖音] 直链获取失败 (line={line_val}): {exc}")
                    continue
        return ""
