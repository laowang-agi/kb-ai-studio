from __future__ import annotations

import json
import re
from urllib.parse import urlparse

import pytest

from app.services.extract_service import ExtractLinkError, ExtractService
from kb_utils import video_downloader as video_downloader_module
from kb_utils.video_downloader import VideoDownloader
from parser import kuaishou_protocol as protocol_module
from parser.kuaishou import KuaishouParser
from parser.kuaishou_protocol import (
    KuaishouProtocolError,
    extract_init_state_from_html,
    extract_kuaishou_photo_id,
    extract_kuaishou_with_protocol,
    resolve_kuaishou_share_target,
)


PHOTO_ID = "3xvn79e97k5ss4q"
_VALID_MP4 = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00" + b"kuaishou-mp4"


def _sample_h5_html(
    *,
    photo_id: str = "5208413175347998613",
    caption: str = "快手纯协议测试作品 </script>; 依然稳健",
    result_code: int = 1,
) -> str:
    state = {
        "tusjoh_share": {
            "result": 1,
            "hostName": "c.kuaishou.com",
        },
        "tusjoh_detail": {
            "result": result_code,
            "photo": {
                "photoId": photo_id,
                "caption": caption,
                "userName": "测试创作者",
                "duration": 18_420,
                "coverUrls": [
                    {
                        "cdn": "p2.a.yximgs.com",
                        "url": "http://p2.a.yximgs.com/upic/cover_test.jpg",
                    }
                ],
                "mainMvUrls": [
                    {
                        "cdn": "tymov2.a.kwimgs.com",
                        "url": "https://tymov2.a.kwimgs.com/upic/main_one.mp4?pkey=SECRET_ONE",
                    },
                    {
                        "cdn": "txmov2.a.kwimgs.com",
                        "url": "https://txmov2.a.kwimgs.com/upic/main_two.mp4?pkey=SECRET_TWO",
                    },
                ],
                "manifest": {
                    "adaptationSet": [
                        {
                            "representation": [
                                {
                                    "height": 1920,
                                    "width": 1080,
                                    "maxBitrate": 2400,
                                    "url": "https://alimov2.a.kwimgs.com/upic/hd_1080.mp4?pkey=SECRET_HD",
                                    "backupUrl": [
                                        "https://alimov2.a.kwimgs.com/hls/index.m3u8?pkey=SKIP_HLS",
                                        "https://attacker.example/evil.mp4",
                                    ],
                                }
                            ]
                        }
                    ]
                },
            },
        }
    }
    return (
        "<!doctype html><html><head><script>"
        f"window.INIT_STATE = {json.dumps(state, ensure_ascii=False)};"
        "</script></head><body></body></html>"
    )


class _FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        *,
        text: str = "",
        headers: dict[str, str] | None = None,
        url: str = "https://c.kuaishou.com/",
        chunks: tuple[bytes, ...] = (),
    ) -> None:
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}
        self.url = url
        self._chunks = chunks
        self.closed = False
        self.consumed_chunks = 0

    def __enter__(self):
        return self

    def __exit__(self, *_args) -> None:
        self.closed = True
        return None

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def iter_bytes(self, chunk_size: int):
        assert chunk_size in {4096, 8192}
        for chunk in self._chunks:
            self.consumed_chunks += 1
            yield chunk


def test_extract_photo_id_distinguishes_direct_work_urls_from_short_tokens() -> None:
    assert (
        extract_kuaishou_photo_id(
            f"https://www.kuaishou.com/short-video/{PHOTO_ID}?authorId=abc"
        )
        == PHOTO_ID
    )
    assert (
        extract_kuaishou_photo_id(
            f"https://c.kuaishou.com/fw/photo/{PHOTO_ID}?fid=123"
        )
        == PHOTO_ID
    )
    assert (
        extract_kuaishou_photo_id(
            f"https://v.m.chenzhongtech.com/fw/long-video/{PHOTO_ID}?cc=share_copylink"
        )
        == PHOTO_ID
    )
    assert (
        extract_kuaishou_photo_id(
            f"https://m.gifshow.com/fw/photo/{PHOTO_ID}"
        )
        == PHOTO_ID
    )
    assert (
        extract_kuaishou_photo_id(
            f"https://www.kuaishou.com/new-reco?photoId={PHOTO_ID}"
        )
        == PHOTO_ID
    )
    # Short codes and /f/ share tokens MUST resolve via HTTP redirect first.
    assert extract_kuaishou_photo_id("https://v.kuaishou.com/2y9A1bCdE") == ""
    assert extract_kuaishou_photo_id("https://ksurl.cn/abc12345") == ""
    assert (
        extract_kuaishou_photo_id(
            "https://www.kuaishou.com/f/X-7a8b9c0d1e2f3g4h"
        )
        == ""
    )


def test_init_state_raw_decode_handles_script_closing_tag_and_filters_hls() -> None:
    html = _sample_h5_html()
    init_state = extract_init_state_from_html(html)

    assert init_state is not None
    parsed = protocol_module.parse_init_state_work(init_state, PHOTO_ID)
    assert parsed is not None
    assert "</script>;" in parsed["title"]
    assert parsed["author"] == "测试创作者"
    assert parsed["duration_ms"] == 18_420
    assert parsed["cover_url"] == "https://p2.a.yximgs.com/upic/cover_test.jpg"
    assert parsed["video_id"] == PHOTO_ID

    deleted_state = {
        "tusjoh_share": {"result": 1},
        "tusjoh_detail": {
            "result": 223,
            "error_msg": "获取失败，作品可能已被删除或尚未上传",
        },
    }
    deleted = protocol_module.parse_init_state_work(deleted_state, PHOTO_ID)
    assert deleted is not None
    assert deleted["_error_code"] == "kuaishou_content_unavailable"
    assert parsed["video_url_candidates"] == [
        "https://tymov2.a.kwimgs.com/upic/main_one.mp4?pkey=SECRET_ONE",
        "https://txmov2.a.kwimgs.com/upic/main_two.mp4?pkey=SECRET_TWO",
        "https://alimov2.a.kwimgs.com/upic/hd_1080.mp4?pkey=SECRET_HD",
    ]
    assert all(".m3u8" not in url for url in parsed["video_url_candidates"])
    assert all("attacker.example" not in url for url in parsed["video_url_candidates"])


def test_short_link_and_f_token_resolve_without_extra_hops_and_use_fresh_did(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        protocol_module,
        "is_public_dns_hostname",
        lambda _host, _cache=None: True,
    )
    seen_cookies: list[str] = []
    requested_urls: list[str] = []

    routes = {
        "https://v.kuaishou.com/J7xYz9": _FakeResponse(
            302,
            headers={
                "location": (
                    f"https://v.m.chenzhongtech.com/fw/photo/{PHOTO_ID}"
                    "?fid=123&shareToken=X-abc"
                )
            },
        ),
        "https://www.kuaishou.com/f/X-9988776655": _FakeResponse(
            302,
            headers={
                "location": f"https://www.kuaishou.com/short-video/{PHOTO_ID}"
            },
        ),
        f"https://c.kuaishou.com/fw/photo/{PHOTO_ID}": _FakeResponse(
            200,
            text=_sample_h5_html(),
        ),
    }

    class Client:
        def __init__(self, **kwargs) -> None:
            assert kwargs.get("follow_redirects") is False

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        @staticmethod
        def get(url: str, *, headers: dict[str, str], timeout=None):
            assert timeout is not None
            requested_urls.append(url)
            seen_cookies.append(headers.get("Cookie", ""))
            return routes[url]

    monkeypatch.setattr(protocol_module.httpx, "Client", Client)

    parser = KuaishouParser()
    first = parser.parse("复制此消息打开快手观看 https://v.kuaishou.com/J7xYz9。")
    second = parser.parse("https://www.kuaishou.com/f/X-9988776655")

    assert first["success"] is True
    assert second["success"] is True
    assert first["video_id"] == PHOTO_ID
    assert second["video_id"] == PHOTO_ID
    assert first["source"] == "protocol_h5"
    assert len(first["video_url_candidates"]) == 3
    # Neither resolved work page was fetched twice during redirect resolution.
    assert requested_urls == [
        "https://v.kuaishou.com/J7xYz9",
        f"https://c.kuaishou.com/fw/photo/{PHOTO_ID}",
        "https://www.kuaishou.com/f/X-9988776655",
        f"https://c.kuaishou.com/fw/photo/{PHOTO_ID}",
    ]
    dids = [
        re.search(r"did=(web_[0-9a-f]{32})", cookie).group(1)
        for cookie in seen_cookies
    ]
    assert len(set(dids)) == len(dids)


def test_protocol_falls_back_to_chenzhongtech_h5_when_primary_h5_fails(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        protocol_module,
        "is_public_dns_hostname",
        lambda _host, _cache=None: True,
    )
    visited: list[str] = []

    class Client:
        def __init__(self, **_kwargs) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        @staticmethod
        def get(url: str, *, headers: dict[str, str], timeout=None):
            assert headers.get("User-Agent") == protocol_module.KUAISHOU_MOBILE_USER_AGENT
            assert timeout is not None
            visited.append(url)
            if "c.kuaishou.com" in url:
                return _FakeResponse(502, text="bad gateway")
            return _FakeResponse(200, text=_sample_h5_html())

    monkeypatch.setattr(protocol_module.httpx, "Client", Client)

    result = extract_kuaishou_with_protocol(PHOTO_ID)
    assert result is not None
    assert result["video_id"] == PHOTO_ID
    assert visited == [
        f"https://c.kuaishou.com/fw/photo/{PHOTO_ID}",
        f"https://v.m.chenzhongtech.com/fw/photo/{PHOTO_ID}",
    ]


def test_unavailable_and_captcha_responses_are_classified_safely(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        protocol_module,
        "is_public_dns_hostname",
        lambda _host, _cache=None: True,
    )

    class UnavailableClient:
        def __init__(self, **_kwargs) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        @staticmethod
        def get(_url: str, *, headers: dict[str, str], timeout=None):
            return _FakeResponse(
                200,
                text='{"result": 2, "error_msg": "INTERNAL_RAW_UPSTREAM_MSG"}',
            )

    monkeypatch.setattr(protocol_module.httpx, "Client", UnavailableClient)
    unavailable = KuaishouParser().parse(
        f"https://www.kuaishou.com/short-video/{PHOTO_ID}"
    )
    assert unavailable["success"] is False
    assert unavailable["error_code"] == "kuaishou_content_unavailable"
    assert "INTERNAL_RAW_UPSTREAM_MSG" not in str(unavailable)

    class CaptchaRedirectClient:
        def __init__(self, **_kwargs) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        @staticmethod
        def get(_url: str, *, headers: dict[str, str], timeout=None):
            return _FakeResponse(
                302,
                headers={"location": "https://captcha.zt.kuaishou.com/mobile/index.html"},
            )

    monkeypatch.setattr(protocol_module.httpx, "Client", CaptchaRedirectClient)
    verification = KuaishouParser().parse("https://v.kuaishou.com/blockedCode")
    assert verification["success"] is False
    assert verification["error_code"] == "kuaishou_verification_required"


def test_share_redirect_rejects_cross_domain_and_private_dns(monkeypatch) -> None:
    monkeypatch.setattr(
        protocol_module,
        "is_public_dns_hostname",
        lambda host, _cache=None: host != "private.kuaishou.com",
    )

    with pytest.raises(KuaishouProtocolError) as unsupported:
        resolve_kuaishou_share_target("https://evil.example/short-video/3xvn79e97k5ss4q")
    assert unsupported.value.code == "unsupported_url"

    with pytest.raises(KuaishouProtocolError) as unsafe_dns:
        resolve_kuaishou_share_target("https://private.kuaishou.com/f/X-123456")
    assert unsafe_dns.value.code == "unsafe_redirect"


def test_video_downloader_supports_kuaishou_multi_cdn_and_kwimgs_safety(
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    first = "https://tymov2.a.kwimgs.com/upic/fail.mp4?pkey=SECRET_KS_ONE"
    second = "https://txmov2.a.kwimgs.com/upic/ok.mp4?pkey=SECRET_KS_TWO"
    downloader = VideoDownloader()
    assert downloader.detect_platform("https://m.gifshow.com/fw/photo/3xvn79e97k5ss4q") == "kuaishou"

    monkeypatch.setattr(
        downloader,
        "parse_video",
        lambda _share_text: {
            "success": True,
            "platform": "快手",
            "title": "快手双源回退测试",
            "video_url": first,
            "video_url_raw": first,
            "video_url_candidates": [first, second],
        },
    )

    seen_headers: list[dict[str, str]] = []

    class StreamClient:
        def __init__(self, **kwargs) -> None:
            assert kwargs.get("follow_redirects") is False

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        @staticmethod
        def stream(method: str, url: str, **kwargs):
            assert method == "GET"
            headers = kwargs.get("headers") or {}
            seen_headers.append(dict(headers))
            if url == first:
                return _FakeResponse(503)
            if "Range" in headers:
                return _FakeResponse(206, chunks=(b"probe",))
            return _FakeResponse(200, chunks=(_VALID_MP4,))

    monkeypatch.setattr(video_downloader_module.httpx, "Client", StreamClient)
    monkeypatch.setattr(
        video_downloader_module.socket,
        "getaddrinfo",
        lambda host, port, **_kwargs: (
            [(2, 1, 6, "", ("8.8.8.8", port))]
            if urlparse(f"https://{host}").hostname
            in {"tymov2.a.kwimgs.com", "txmov2.a.kwimgs.com"}
            else []
        ),
    )

    success, saved_path, video_info = downloader.download_video(
        f"https://www.kuaishou.com/short-video/{PHOTO_ID}",
        save_dir=str(tmp_path),
    )

    assert success is True
    assert video_info["video_url"] == second
    assert "video_url_candidates" not in video_info
    assert seen_headers
    assert all(h.get("Referer") == "https://c.kuaishou.com/" for h in seen_headers)
    with open(saved_path, "rb") as file_obj:
        assert file_obj.read() == _VALID_MP4
    out = capsys.readouterr().out
    assert "SECRET_KS_ONE" not in out
    assert "SECRET_KS_TWO" not in out

    # Cross-domain redirect from kwimgs.com must be rejected before connecting.
    class UnsafeRedirectClient:
        def __init__(self, **_kwargs) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        @staticmethod
        def stream(_method: str, _url: str, **_kwargs):
            return _FakeResponse(
                302,
                headers={"location": "https://attacker.example/evil.mp4"},
            )

    monkeypatch.setattr(
        video_downloader_module.httpx,
        "Client",
        UnsafeRedirectClient,
    )
    assert (
        downloader._download_file(  # noqa: SLF001
            second,
            str(tmp_path / "blocked.mp4"),
            enforce_kuaishou_media_safety=True,
        )
        is False
    )


def test_extract_service_maps_kuaishou_error_codes_cleanly() -> None:
    class _FailingKsDownloader:
        @staticmethod
        def detect_platform(_url: str) -> str:
            return "kuaishou"

        @staticmethod
        def download_video(*, share_text: str, save_dir: str):
            assert share_text and save_dir
            return False, "", {
                "success": False,
                "error": "RAW_KS_INTERNAL_SECRET",
                "error_code": "kuaishou_content_unavailable",
            }

    service = ExtractService(downloader=_FailingKsDownloader())
    with pytest.raises(ExtractLinkError) as exc_info:
        service.extract_from_link(f"https://www.kuaishou.com/short-video/{PHOTO_ID}")

    assert exc_info.value.error_code == "KUAISHOU_CONTENT_UNAVAILABLE"
    assert "快手作品暂时无法访问" in str(exc_info.value)
    assert "RAW_KS_INTERNAL_SECRET" not in str(exc_info.value)
