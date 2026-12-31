
"""
短视频下载工具
支持抖音、快手、小红书等平台
"""

import ipaddress
import os
import re
import socket
import unicodedata
import uuid
from typing import Dict, Optional, Tuple
from pathlib import Path
import httpx
from urllib.parse import urljoin, urlparse, parse_qs, urlencode, urlunparse

# 导入解析器
import sys
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from parser import DouyinParser, KuaishouParser, RedbookParser


_VIDEO_EXTENSION = ".mp4"
_LEGACY_AWEME_HOST_SUFFIXES = (
    "aweme.snssdk.com",
    "douyin.com",
    "iesdouyin.com",
)
_DOUYIN_MEDIA_HOST_SUFFIXES = (
    "douyin.com",
    "douyinvod.com",
    "aweme.snssdk.com",
    "bytecdn.cn",
)
_KUAISHOU_MEDIA_HOST_SUFFIXES = (
    "kwimgs.com",
    "kwaicdn.com",
    "yximgs.com",
    "kuaishou.com",
    "chenzhongtech.com",
    "gifshow.com",
)
_REDBOOK_MEDIA_HOST_SUFFIXES = (
    "xhscdn.com",
    "xiaohongshu.com",
)
_HTTP_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
_MAX_DOUYIN_MEDIA_REDIRECTS = 5
_WINDOWS_PROXY_FAKE_IPV4_NETWORK = ipaddress.ip_network("198.18.0.0/15")
_WINDOWS_PROXY_FAKE_IPV6_NETWORK = ipaddress.ip_network("fdfe:dcba:9876::/48")
# Keep the final component below common 255-byte filesystem limits.  The spare
# bytes also leave room for the temporary ``.part`` suffix used while writing.
_MAX_OUTPUT_FILENAME_BYTES = 240
_MAX_OUTPUT_FILENAME_CHARS = 104
_WINDOWS_RESERVED_FILENAME_STEMS = {
    "CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
    *(f"COM{number}" for number in "¹²³"),
    *(f"LPT{number}" for number in "¹²³"),
}


def _is_legacy_aweme_play_url(url: str) -> bool:
    """Return whether *url* is an old Aweme play endpoint with ``line`` fallbacks."""

    try:
        parsed = urlparse(str(url or ""))
    except Exception:
        return False
    host = str(parsed.hostname or "").lower().rstrip(".")
    if not any(
        host == suffix or host.endswith(f".{suffix}")
        for suffix in _LEGACY_AWEME_HOST_SUFFIXES
    ):
        return False
    return str(parsed.path or "").lower().startswith("/aweme/v1/play")


def _host_matches(host: str, suffixes: tuple[str, ...]) -> bool:
    normalized = str(host or "").strip().lower().rstrip(".")
    return any(
        normalized == suffix or normalized.endswith(f".{suffix}")
        for suffix in suffixes
    )


def _is_douyin_media_url(url: str) -> bool:
    try:
        parsed = urlparse(str(url or ""))
    except Exception:
        return False
    return parsed.scheme.lower() == "https" and _host_matches(
        parsed.hostname or "", _DOUYIN_MEDIA_HOST_SUFFIXES
    )


def _is_kuaishou_media_url(url: str) -> bool:
    try:
        parsed = urlparse(str(url or ""))
    except Exception:
        return False
    return parsed.scheme.lower() == "https" and _host_matches(
        parsed.hostname or "", _KUAISHOU_MEDIA_HOST_SUFFIXES
    )


def _is_redbook_media_url(url: str) -> bool:
    try:
        parsed = urlparse(str(url or ""))
    except Exception:
        return False
    return parsed.scheme.lower() == "https" and _host_matches(
        parsed.hostname or "", _REDBOOK_MEDIA_HOST_SUFFIXES
    )


def _require_safe_media_url(
    url: str,
    *,
    allowed_suffixes: tuple[str, ...],
    label: str,
) -> None:
    """Reject unsafe media requests before any HTTP connection is opened."""

    try:
        parsed = urlparse(str(url or ""))
        host = str(parsed.hostname or "").lower().rstrip(".")
        port = parsed.port or 443
    except Exception as exc:
        raise ValueError(f"invalid {label} media URL") from exc
    if (
        parsed.scheme.lower() != "https"
        or not host
        or port != 443
        or parsed.username is not None
        or parsed.password is not None
        or not _host_matches(host, allowed_suffixes)
    ):
        raise ValueError(f"unsafe {label} media URL")

    try:
        address_records = socket.getaddrinfo(
            host,
            port,
            type=socket.SOCK_STREAM,
        )
    except OSError as exc:
        raise ValueError(f"{label} media host resolution failed") from exc
    if not address_records:
        raise ValueError(f"{label} media host did not resolve")

    for record in address_records:
        try:
            address = ipaddress.ip_address(str(record[4][0]).split("%", 1)[0])
        except (IndexError, TypeError, ValueError) as exc:
            raise ValueError(f"invalid {label} media address") from exc
        is_windows_proxy_fake_ip = sys.platform == "win32" and (
            address in _WINDOWS_PROXY_FAKE_IPV4_NETWORK
            or address in _WINDOWS_PROXY_FAKE_IPV6_NETWORK
        )
        is_public_unicast = address.is_global and not any(
            (
                address.is_multicast,
                address.is_unspecified,
                address.is_reserved,
                address.is_loopback,
                address.is_link_local,
                address.is_private,
            )
        )
        if not (is_public_unicast or is_windows_proxy_fake_ip):
            raise ValueError(f"unsafe {label} media address")


def _require_safe_douyin_media_url(url: str) -> None:
    _require_safe_media_url(
        url,
        allowed_suffixes=_DOUYIN_MEDIA_HOST_SUFFIXES,
        label="Douyin",
    )


def _require_safe_kuaishou_media_url(url: str) -> None:
    _require_safe_media_url(
        url,
        allowed_suffixes=_KUAISHOU_MEDIA_HOST_SUFFIXES,
        label="Kuaishou",
    )


def _require_safe_redbook_media_url(url: str) -> None:
    _require_safe_media_url(
        url,
        allowed_suffixes=_REDBOOK_MEDIA_HOST_SUFFIXES,
        label="Redbook",
    )


class VideoDownloader:
    """短视频下载器"""
    
    def __init__(self):
        self.parsers = {
            'douyin': DouyinParser(),
            'kuaishou': KuaishouParser(),
            'redbook': RedbookParser()
        }
        
        # 平台识别关键词
        self.platform_keywords = {
            'douyin': ['douyin.com', 'iesdouyin.com', 'v.douyin.com'],
            'kuaishou': ['kuaishou.com', 'chenzhongtech.com', 'ksurl.cn', 'gifshow.com'],
            'redbook': ['xiaohongshu.com', 'xhslink.com']
        }
    
    def detect_platform(self, share_text: str) -> Optional[str]:
        """
        检测分享链接所属平台
        
        Args:
            share_text: 分享文本或链接
            
        Returns:
            平台标识 ('douyin', 'kuaishou', 'redbook') 或 None
        """
        share_text_lower = share_text.lower()
        
        for platform, keywords in self.platform_keywords.items():
            for keyword in keywords:
                if keyword in share_text_lower:
                    return platform
        
        return None
    
    def parse_video(self, share_text: str) -> Dict[str, any]:
        """
        解析视频信息
        
        Args:
            share_text: 分享文本或链接
            
        Returns:
            视频信息字典
        """
        # 检测平台
        platform = self.detect_platform(share_text)
        
        if not platform:
            return {
                'success': False,
                'error': '无法识别视频平台，请确保链接来自抖音、快手或小红书'
            }
        
        # 使用对应的解析器
        parser = self.parsers.get(platform)
        if not parser:
            return {
                'success': False,
                'error': f'不支持的平台: {platform}'
            }
        
        # 解析视频
        return parser.parse(share_text)
    
    def download_video(self, share_text: str, save_dir: str = "downloads", 
                      filename: Optional[str] = None) -> Tuple[bool, str, Dict]:
        """
        下载视频
        
        Args:
            share_text: 分享文本或链接
            save_dir: 保存目录
            filename: 文件名（可选，不指定则自动生成）
            
        Returns:
            (是否成功, 保存路径, 视频信息)
        """
        platform = self.detect_platform(share_text)
        # 解析视频信息
        video_info = self.parse_video(share_text)
        # Browser-discovered CDN URLs are short-lived signed credentials.  Keep
        # the list local to this download attempt instead of persisting it in a
        # task result through the returned ``video_info`` object.
        raw_candidates = video_info.pop('video_url_candidates', None)
        
        if not video_info.get('success'):
            return False, '', video_info
        
        video_url = str(video_info.get('video_url') or '').strip()
        raw_video_url = str(video_info.get('video_url_raw') or '').strip()
        download_candidates: list[str] = []
        if platform in ('douyin', 'kuaishou', 'redbook'):
            if isinstance(raw_candidates, (list, tuple)):
                for value in raw_candidates:
                    candidate = str(value or '').strip()
                    if not candidate or candidate in download_candidates:
                        continue
                    if platform == 'redbook' and not _is_redbook_media_url(candidate):
                        continue
                    if platform == 'kuaishou' and not _is_kuaishou_media_url(candidate):
                        continue
                    download_candidates.append(candidate)
        if video_url and video_url not in download_candidates:
            download_candidates.append(video_url)

        if not download_candidates:
            if platform == 'redbook' and video_info.get('images'):
                video_info['error'] = '该小红书链接为图文笔记，暂不支持提取口播视频，请粘贴视频笔记链接'
                video_info['error_code'] = 'redbook_image_note_unsupported'
            else:
                video_info['error'] = '未获取到视频下载地址，请自行验证地址是否正确'
            video_info['success'] = False
            return False, '', video_info
        
        # 创建保存目录
        save_path = Path(save_dir)
        save_path.mkdir(parents=True, exist_ok=True)
        
        # 所有文件名（包括 API 传入的自定义名称）都经过同一套跨平台
        # 规范化，避免路径穿越以及 Linux/macOS 的 UTF-8 文件名超限。
        raw_filename = filename or video_info.get('title', 'video')
        unique_suffix = "" if filename else f"_{uuid.uuid4().hex[:12]}"
        filename = self._build_output_filename(str(raw_filename), suffix=unique_suffix)
        
        full_path = save_path / filename
        
        # 下载视频
        try:
            platform_label = {
                'douyin': '抖音',
                'kuaishou': '快手',
                'redbook': '小红书',
            }.get(platform or '', '')
            for candidate_index, candidate_url in enumerate(download_candidates, start=1):
                if platform_label and len(download_candidates) > 1:
                    print(
                        f"[{platform_label}] 尝试视频候选 "
                        f"{candidate_index}/{len(download_candidates)}"
                    )
                if self._download_file(
                    candidate_url,
                    str(full_path),
                    enforce_douyin_media_safety=platform == 'douyin',
                    enforce_kuaishou_media_safety=platform == 'kuaishou',
                    enforce_redbook_media_safety=platform == 'redbook',
                ):
                    video_info['video_url'] = candidate_url
                    return True, str(full_path), video_info

            else:
                # 抖音专用：首次失败后尝试切换 line 参数重新获取直链
                if (
                    platform == 'douyin'
                    and _is_legacy_aweme_play_url(raw_video_url)
                ):
                    print("注意：dy 强行限制，自动更换解析通道")
                    def _update_line_param(target_url: str, line_value: int) -> str:
                        parsed = urlparse(target_url)
                        query = parse_qs(parsed.query)
                        query["line"] = [str(line_value)]
                        return urlunparse(parsed._replace(query=urlencode(query, doseq=True)))

                    # 线路尝试顺序：优先切换到未用过的线路（若初始为0，则先试1、2，再回到0）
                    parsed_line = parse_qs(urlparse(raw_video_url).query).get("line", [None])[0]
                    base_order = [1, 0, 2]
                    line_candidates = []
                    for candidate in base_order + [parsed_line]:
                        try:
                            intval = int(candidate) if candidate is not None else None
                        except (TypeError, ValueError):
                            continue
                        if intval not in line_candidates:
                            line_candidates.append(intval)
                    if not line_candidates:
                        line_candidates = [0, 1, 2]
                    for line_val in line_candidates:
                        try:
                            alt_raw = _update_line_param(raw_video_url, line_val)
                            alt_direct = self.parsers['douyin']._get_video_redirect_url(alt_raw)
                            if not alt_direct:
                                print(f"[抖音] line={line_val} 获取直链为空，跳过")
                                continue
                            print(f"[尝试] 直链获取成功 (line={line_val})")
                            if self._download_file(
                                alt_direct,
                                str(full_path),
                                timeout=20,
                                enforce_douyin_media_safety=True,
                            ):
                                video_info['video_url'] = alt_direct
                                return True, str(full_path), video_info
                        except Exception as exc:
                            print(
                                f"[抖音] line={line_val} 切换失败: "
                                f"{type(exc).__name__}"
                            )
                            continue
                    print("[抖音] 所有备用线路尝试失败")

                video_info['error'] = '下载视频失败'
                video_info['success'] = False
                return False, '', video_info
                
        except Exception as exc:
            # Upstream exceptions can embed a full signed CDN URL.  Keep the
            # user/task-visible failure stable and log only the exception type.
            print(f"视频下载流程失败: {type(exc).__name__}")
            video_info['error'] = '下载视频失败，请稍后重试'
            video_info['success'] = False
            return False, '', video_info
    
    def _build_output_filename(self, filename: str, *, suffix: str = "") -> str:
        """Build a safe MP4 basename for Windows, Linux, and macOS."""
        value = str(filename or "")
        if value.lower().endswith(_VIDEO_EXTENSION):
            value = value[:-len(_VIDEO_EXTENSION)]

        safe_suffix = re.sub(r"[^A-Za-z0-9_-]", "", str(suffix or ""))
        max_stem_chars = _MAX_OUTPUT_FILENAME_CHARS - len(_VIDEO_EXTENSION) - len(safe_suffix)
        max_stem_bytes = (
            _MAX_OUTPUT_FILENAME_BYTES
            - len(_VIDEO_EXTENSION.encode('utf-8'))
            - len(safe_suffix.encode('utf-8'))
        )
        stem = self._sanitize_filename(
            value,
            max_chars=max_stem_chars,
            max_utf8_bytes=max_stem_bytes,
        )
        return f"{stem}{safe_suffix}{_VIDEO_EXTENSION}"

    def _sanitize_filename(
        self,
        filename: str,
        *,
        max_chars: int | None = None,
        max_utf8_bytes: int | None = None,
    ) -> str:
        """
        清理文件名，移除控制字符、路径分隔符和平台非法字符。
        
        Args:
            filename: 原始文件名
            
        Returns:
            清理后的文件名
        """
        # 保留日文、韩文、重音拉丁字符和 emoji 等合法 Unicode；只移除
        # 控制/格式字符并规范化组合字符，避免不同平台产生等价异名。
        filename = unicodedata.normalize('NFC', str(filename or ''))
        filename = ''.join(
            char for char in filename
            if not unicodedata.category(char).startswith('C')
        )
        
        # 移除路径分隔符、控制字符和 Windows 文件名非法字符。
        # 路径分隔符必须在这里处理，因为此下载器也会被 API 直接调用。
        illegal_chars = r'[\x00-\x1f<>:"/\\|?*]'
        filename = re.sub(illegal_chars, '', filename)

        # Windows 不允许文件名以空格或句点结尾；同时这会把 "../"
        # 一类输入在移除分隔符后收敛成普通 basename。
        filename = filename.strip().strip(' .')

        # Windows reserves device names even when another extension follows.
        first_stem = filename.split('.', 1)[0].upper()
        if first_stem in _WINDOWS_RESERVED_FILENAME_STEMS:
            filename = f"_{filename}"

        # 先限制字符数，再按 UTF-8 字节安全截断。仅按字符数截断时，
        # 长中文标题在 Windows 可写，但在 Linux/ext4 会超过 255 字节。
        resolved_max_chars = (
            max_chars if max_chars is not None
            else _MAX_OUTPUT_FILENAME_CHARS - len(_VIDEO_EXTENSION)
        )
        resolved_max_bytes = (
            max_utf8_bytes if max_utf8_bytes is not None
            else _MAX_OUTPUT_FILENAME_BYTES - len(_VIDEO_EXTENSION.encode('utf-8'))
        )
        filename = filename[:resolved_max_chars]
        encoded = filename.encode('utf-8')
        if len(encoded) > resolved_max_bytes:
            filename = encoded[:resolved_max_bytes].decode('utf-8', errors='ignore')
        filename = filename.rstrip(' .')

        # 如果文件名为空，使用默认名称
        if not filename.strip():
            filename = 'video'
        
        return filename.strip()
    
    def _download_file(
        self,
        url: str,
        save_path: str,
        timeout: int = 20,
        retry_times: int = 1,
        *,
        enforce_douyin_media_safety: bool | None = None,
        enforce_kuaishou_media_safety: bool | None = None,
        enforce_redbook_media_safety: bool | None = None,
    ) -> bool:
        """
        下载文件，失败直接切换 line 线路（不在同一线路重复尝试）

        Args:
            url: 文件URL
            save_path: 保存路径
            timeout: 超时时间（秒）
            retry_times: 保留参数，兼容调用方（当前每条线路只尝试一次）

        Returns:
            是否下载成功
        """
        import random

        if enforce_douyin_media_safety is None:
            enforce_douyin_media_safety = (
                _is_douyin_media_url(url) or _is_legacy_aweme_play_url(url)
            )
        if enforce_kuaishou_media_safety is None:
            enforce_kuaishou_media_safety = (
                not enforce_douyin_media_safety and _is_kuaishou_media_url(url)
            )
        if enforce_redbook_media_safety is None:
            enforce_redbook_media_safety = (
                not enforce_douyin_media_safety
                and not enforce_kuaishou_media_safety
                and _is_redbook_media_url(url)
            )

        safe_media_validator = None
        safe_media_label = "media"
        if enforce_douyin_media_safety:
            safe_media_validator = _require_safe_douyin_media_url
            safe_media_label = "Douyin media"
        elif enforce_kuaishou_media_safety:
            safe_media_validator = _require_safe_kuaishou_media_url
            safe_media_label = "Kuaishou media"
        elif enforce_redbook_media_safety:
            safe_media_validator = _require_safe_redbook_media_url
            safe_media_label = "Redbook media"
        enforce_media_safety = safe_media_validator is not None

        def _safe_probe(client, start_url: str, request_headers: dict[str, str]):
            current_url = start_url
            for redirect_count in range(_MAX_DOUYIN_MEDIA_REDIRECTS + 1):
                safe_media_validator(current_url)
                next_url = ""
                # A normal ``client.get`` buffers the whole response.  Some
                # CDNs ignore Range and return the complete video, so probe via
                # a stream and consume at most the first non-empty chunk.
                with client.stream(
                    'GET', current_url, headers=request_headers
                ) as response:
                    if response.status_code in _HTTP_REDIRECT_STATUSES:
                        if redirect_count >= _MAX_DOUYIN_MEDIA_REDIRECTS:
                            raise ValueError(f"too many {safe_media_label} redirects")
                        location = str(
                            response.headers.get("location") or ""
                        ).strip()
                        if not location:
                            raise ValueError(
                                f"{safe_media_label} redirect is missing location"
                            )
                        next_url = urljoin(current_url, location)
                    else:
                        response.raise_for_status()
                        for chunk in response.iter_bytes(chunk_size=4096):
                            if chunk:
                                break
                        return
                current_url = next_url
            raise ValueError(f"too many {safe_media_label} redirects")

        def _safe_stream_to_file(
            client,
            start_url: str,
            request_headers: dict[str, str],
            destination: str,
        ) -> None:
            current_url = start_url
            for redirect_count in range(_MAX_DOUYIN_MEDIA_REDIRECTS + 1):
                safe_media_validator(current_url)
                next_url = ""
                with client.stream(
                    'GET', current_url, headers=request_headers
                ) as response:
                    if response.status_code in _HTTP_REDIRECT_STATUSES:
                        if redirect_count >= _MAX_DOUYIN_MEDIA_REDIRECTS:
                            raise ValueError(f"too many {safe_media_label} redirects")
                        location = str(
                            response.headers.get("location") or ""
                        ).strip()
                        if not location:
                            raise ValueError(
                                f"{safe_media_label} redirect is missing location"
                            )
                        next_url = urljoin(current_url, location)
                    else:
                        response.raise_for_status()
                        with open(destination, 'wb') as file_obj:
                            for chunk in response.iter_bytes(chunk_size=8192):
                                if chunk:
                                    file_obj.write(chunk)
                        return
                current_url = next_url
            raise ValueError(f"too many {safe_media_label} redirects")

        # 更全面的用户代理池，包含移动端UA
        user_agents = [
            # 桌面端浏览器
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36',
            'Mozilla/5.0 (Macintosh; Intel Mac OS X 14_1) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.1 Safari/605.1.15',
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Edg/119.0.0.0',
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:109.0) Gecko/20100101 Firefox/120.0',
            # 移动端浏览器
            'Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1',
            'Mozilla/5.0 (Android 13; Mobile; rv:109.0) Gecko/115.0 Firefox/115.0',
            'Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/117.0.0.0 Mobile Safari/537.36 EdgA/117.0.2045.52'
        ]

        def _update_line_param(target_url: str, line_value: int) -> str:
            """替换/添加 line 参数，保持其余查询参数不变。"""
            parsed = urlparse(target_url)
            query = parse_qs(parsed.query)
            query["line"] = [str(line_value)]
            return urlunparse(parsed._replace(query=urlencode(query, doseq=True)))

        # 只有旧 Aweme 播放端点支持 line 线路降级；浏览器返回的签名 CDN
        # 必须保持原 URL，否则改写查询参数会使签名失效。
        is_legacy_aweme_url = _is_legacy_aweme_play_url(url)
        parsed_line = parse_qs(urlparse(url).query).get("line", [None])[0]

        # 默认优先使用 line=1，然后按 0、2、原始值尝试
        line_candidates = []
        for candidate in [1, 0, 2, parsed_line]:
            if candidate is None:
                continue
            try:
                candidate_int = int(candidate)
            except (TypeError, ValueError):
                continue
            if candidate_int not in line_candidates:
                line_candidates.append(candidate_int)
        if not line_candidates:
            line_candidates = [1, 0, 2]

        # 非旧 Aweme 播放端点不改 line，仅按原 URL 尝试一次。
        if not is_legacy_aweme_url:
            line_candidates = [None]

        # 根据URL判断平台，设置正确的Referer
        is_xiaohongshu_url = any(host in url for host in ("xhscdn.com", "xiaohongshu.com"))
        is_kuaishou_url = _is_kuaishou_media_url(url) or any(
            host in url
            for host in (
                "kuaishou.com",
                "kwaicdn.com",
                "kwimgs.com",
                "yximgs.com",
                "chenzhongtech.com",
                "gifshow.com",
                "kwai",
            )
        )

        if is_xiaohongshu_url:
            referer = 'https://www.xiaohongshu.com/'
        elif is_kuaishou_url:
            referer = 'https://c.kuaishou.com/'
        else:
            referer = 'https://www.douyin.com/'

        # A short, unique name in the same directory keeps the final rename
        # atomic without making long destination names exceed filesystem limits.
        save_path_obj = Path(save_path)
        temporary_path = str(save_path_obj.parent / f".{uuid.uuid4().hex}.part")

        for line_value in line_candidates:
            url_to_use = _update_line_param(url, line_value) if line_value is not None else url

            line_msg = f" (line={line_value})" if line_value is not None else ""
            try:
                # 仅输出线路，不打印长URL
                print(f"[下载] 尝试{line_msg}")
                headers = {
                    'User-Agent': random.choice(user_agents),
                    'Accept': '*/*',
                    'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
                    'Connection': 'keep-alive',
                    'Cache-Control': 'no-cache',
                    'Pragma': 'no-cache',
                    'Referer': referer
                }

                # 快速探测（Range 请求，短超时），失败则直接换线路
                quick_timeout = httpx.Timeout(connect=5, read=5, write=5, pool=5)
                try:
                    with httpx.Client(
                        timeout=quick_timeout,
                        follow_redirects=not enforce_media_safety,
                    ) as client:
                        probe_headers = dict(headers)
                        probe_headers["Range"] = "bytes=0-4095"
                        if enforce_media_safety:
                            _safe_probe(client, url_to_use, probe_headers)
                        else:
                            probe_resp = client.get(
                                url_to_use,
                                headers=probe_headers,
                            )
                            probe_resp.raise_for_status()
                except Exception as probe_err:
                    print(
                        f"下载文件失败{line_msg} "
                        f"(探测失败: {type(probe_err).__name__})"
                    )
                    raise probe_err

                # 正式下载，使用稍长超时
                stream_timeout = httpx.Timeout(connect=5, read=timeout, write=timeout, pool=timeout)
                with httpx.Client(
                    timeout=stream_timeout,
                    follow_redirects=not enforce_media_safety,
                ) as client:
                    if enforce_media_safety:
                        _safe_stream_to_file(
                            client,
                            url_to_use,
                            headers,
                            temporary_path,
                        )
                    else:
                        with client.stream(
                            'GET', url_to_use, headers=headers
                        ) as response:
                            response.raise_for_status()

                            # 流式下载，避免内存占用过大
                            with open(temporary_path, 'wb') as f:
                                for chunk in response.iter_bytes(chunk_size=8192):
                                    if chunk:
                                        f.write(chunk)

                if not self._is_valid_mp4_file(temporary_path):
                    raise ValueError("下载响应不是有效的 MP4 文件")

                # 下载完整后再原子替换目标，失败时不会破坏已有文件。
                os.replace(temporary_path, save_path)
                return True

            except Exception as e:
                print(f"下载文件失败{line_msg}: {type(e).__name__}")
                # 如果下载失败，删除不完整的文件
                if os.path.exists(temporary_path):
                    try:
                        os.remove(temporary_path)
                    except OSError:
                        pass
                # 不在同一线路重试，直接切换下一条线路
                continue

        return False

    @staticmethod
    def _is_valid_mp4_file(path: str) -> bool:
        """Reject empty/error HTML responses before publishing the final file."""
        try:
            if os.path.getsize(path) < 12:
                return False
            with open(path, 'rb') as file_obj:
                header = file_obj.read(64)
            first_box_type = header[4:8]
            return first_box_type in {b'ftyp', b'moov', b'mdat', b'free', b'wide', b'styp'} or b'ftyp' in header[4:]
        except OSError:
            return False
    
    def get_video_info(self, share_text: str) -> Dict[str, any]:
        """
        仅获取视频信息，不下载
        
        Args:
            share_text: 分享文本或链接
            
        Returns:
            视频信息字典
        """
        return self.parse_video(share_text)
    
    def download_and_transcribe(
        self, 
        share_text: str, 
        save_dir: str = "downloads",
        language: str = "auto",
        keep_video: bool = True,
        device: str = "cuda:0",
        verbose: bool = False
    ) -> Dict[str, any]:
        """
        下载视频并转录为文字（完整流程）
        
        Args:
            share_text: 分享文本或链接
            save_dir: 保存目录
            language: 语言代码 ("auto", "zh", "en", "yue", "ja", "ko")
            keep_video: 是否保留下载的视频文件
            device: 推理设备 ("cuda:0" 或 "cpu")
            verbose: 是否显示详细日志（默认 False，简洁模式）
            
        Returns:
            包含视频信息和转录文本的字典
        """
        from kb_utils.audio_transcriber import clean_text
        from datetime import datetime
        
        # 获取当前时间
        current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        print("\n" + "=" * 60)
        print(">>> 当前任务：文案提取")
        print(">>> 提取方式：短视频分享链接")
        print(f">>> 执行时间：{current_time}")
        print("-" * 60)
        print("子任务完成清单：")
        
        # 1. 下载视频
        success, video_path, video_info = self.download_video(
            share_text, 
            save_dir=save_dir
        )
        
        if not success:
            error_msg = video_info.get('error', '下载失败')
            print(f"[-] 视频下载失败: {error_msg}")
            print("=" * 60)
            return {
                'success': False,
                'error': error_msg,
                'video_info': video_info
            }
        
        try:
            # 2. 转录视频
            from kb_utils.audio_transcriber import AudioTranscriber
            from app.services.gpu_resource_manager import gpu_task

            with gpu_task("asr"):
                transcriber = AudioTranscriber(device=device, verbose=verbose)
                try:
                    transcript = transcriber.transcribe_video(
                        video_path,
                        language=language,
                        keep_audio=False  # 不保留临时音频文件
                    )
                finally:
                    release = getattr(transcriber, "release", None)
                    if callable(release):
                        release()
            
            # 3. 清理视频文件（如果不需要保留）
            if not keep_video:
                try:
                    os.remove(video_path)
                    if verbose:
                        safe_path = clean_text(str(video_path))
                        print(f"[+] 已删除临时视频: {safe_path}")
                except Exception as e:
                    if verbose:
                        safe_error = clean_text(str(e))
                        print(f"[警告] 删除视频失败: {safe_error}")
            
            # 4. 打印结果
            print("-" * 60)
            print("[*] 提取结果：")
            print(transcript)
            print("=" * 60)
            
            # 5. 返回结果
            return {
                'success': True,
                'video_path': video_path if keep_video else None,
                'transcript': transcript,
                'video_info': video_info,
                'language': language
            }
            
        except Exception as e:
            # 转录失败，清理视频文件
            error_msg = f'转录失败: {str(e)}'
            print(f"[-] {error_msg}")
            print("=" * 60)
            
            if not keep_video and os.path.exists(video_path):
                try:
                    os.remove(video_path)
                except OSError:
                    pass
            
            return {
                'success': False,
                'error': error_msg,
                'video_path': video_path if keep_video else None,
                'video_info': video_info
            }


# 便捷函数
def download_video(share_text: str, save_dir: str = "downloads", 
                   filename: Optional[str] = None) -> Tuple[bool, str, Dict]:
    """
    快速下载视频的便捷函数
    
    Args:
        share_text: 分享文本或链接
        save_dir: 保存目录
        filename: 文件名（可选）
        
    Returns:
        (是否成功, 保存路径, 视频信息)
    """
    downloader = VideoDownloader()
    return downloader.download_video(share_text, save_dir, filename)


def get_video_info(share_text: str) -> Dict[str, any]:
    """
    快速获取视频信息的便捷函数
    
    Args:
        share_text: 分享文本或链接
        
    Returns:
        视频信息字典
    """
    downloader = VideoDownloader()
    return downloader.get_video_info(share_text)
