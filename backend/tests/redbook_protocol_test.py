from __future__ import annotations

from urllib.parse import urlparse

import pytest

from app.services.extract_service import ExtractLinkError, ExtractService
from kb_utils import video_downloader as video_downloader_module
from kb_utils.video_downloader import VideoDownloader
from parser import redbook_protocol as protocol_module
from parser.redbook import RedbookParser
from parser.redbook_protocol import (
    RedbookProtocolError,
    extract_initial_state_from_html,
    extract_redbook_note_id,
    parse_redbook_initial_state,
    resolve_redbook_share_target,
)


NOTE_ID = "6acc537f0000000018011f75"
XSEC_TOKEN = "ABFN0Q22xrg9nF103b_z8PVgTcfOXEYB7LA7NJJ4j7jIY="
_VALID_MP4 = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00" + b"xhs-mp4"


def _pc_ssr_html(*, note_id: str = NOTE_ID) -> str:
    # Includes real-world JS literals ``undefined`` both in arrays and objects,
    # an ``undefined`` placeholder entry in ``noteDetailMap`` before the real
    # note, and literal ``undefined`` / ``</script>`` inside caption strings.
    raw_js_state = (
        "{"
        '"global":{"value":undefined,"arr":[undefined,1]},'
        '"note":{"firstNoteId":"' + note_id + '","noteDetailMap":{'
        '"undefined":{},'
        '"' + note_id + '":{"note":{'
        '"noteId":"' + note_id + '",'
        '"type":"video",'
        '"title":"白粥新吃法 </script> value:undefined 保留原字",'
        '"desc":"详细步骤说明",'
        '"user":{"nickname":"美食作者"},'
        '"imageList":[{"url":"","urlDefault":"http://sns-webpic-qc.xhscdn.com/cover_hd.jpg"}],'
        '"video":{'
        '"capa":{"duration":12},'
        '"consumer":{"originVideoKey":"pre_post/origin_raw_key"},'
        '"media":{"stream":{"h264":['
        '{"height":960,"width":540,"avgBitrate":800,"masterUrl":"http://sns-video-v3.xhscdn.com/low_540.mp4?sign=LOW"},'
        '{"height":1920,"width":1080,"avgBitrate":2600,"masterUrl":"http://sns-video-v3.xhscdn.com/high_1080.mp4?sign=HIGH","backupUrls":["http://sns-bak-v1.xhscdn.com/high_1080.mp4","https://evil.example/hijack.mp4"]}'
        ']}}'
        '}}}}}'
        "}"
    )
    return f"<!doctype html><html><script>window.__INITIAL_STATE__={raw_js_state}</script></html>"


def _mobile_image_note_html(*, note_id: str = NOTE_ID) -> str:
    raw_js_state = (
        '{"noteData":{"data":{"noteData":{'
        f'"noteId":"{note_id}",'
        '"type":"normal",'
        '"title":"图文笔记标题",'
        '"desc":"图文内容",'
        '"user":{"nickName":"图文作者"},'
        '"imageList":['
        '{"urlDefault":"http://sns-webpic-qc.xhscdn.com/img1.jpg"},'
        '{"urlDefault":"http://sns-webpic-qc.xhscdn.com/img2.jpg"}'
        ']}}}}'
    )
    return f"<html><script>window.__INITIAL_STATE__ = {raw_js_state};</script></html>"


class _FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        *,
        text: str = "",
        headers: dict[str, str] | None = None,
        chunks: tuple[bytes, ...] = (),
    ) -> None:
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}
        self._chunks = chunks
        self.closed = False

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
        yield from self._chunks


def test_share_text_url_extraction_strips_adjacent_chinese_copy_suffix() -> None:
    parser = RedbookParser()
    share_copy = (
        "68 美食作者发布了一篇小红书笔记，快来看吧！ 😆 AbCdEf 😆 "
        "http://xhslink.com/a/XyZ123AbC，复制本条信息，打开【小红书】App查看精彩内容！"
    )
    extracted = parser.extract_url_from_share_text(share_copy)
    assert extracted == "http://xhslink.com/a/XyZ123AbC"


def test_extract_note_id_supports_explore_discovery_and_profile_paths() -> None:
    assert (
        extract_redbook_note_id(
            f"https://www.xiaohongshu.com/explore/{NOTE_ID}?xsec_token={XSEC_TOKEN}"
        )
        == NOTE_ID
    )
    assert (
        extract_redbook_note_id(
            f"https://www.xiaohongshu.com/discovery/item/{NOTE_ID}?xsec_source=app_share"
        )
        == NOTE_ID
    )
    assert (
        extract_redbook_note_id(
            f"https://www.xiaohongshu.com/user/profile/601eaaf7000000000100a625/{NOTE_ID}?xsec_token={XSEC_TOKEN}"
        )
        == NOTE_ID
    )
    assert extract_redbook_note_id("http://xhslink.com/a/XyZ123AbC") == ""


def test_initial_state_decoder_preserves_string_literals_and_sorts_hd_h264() -> None:
    state = extract_initial_state_from_html(_pc_ssr_html())
    assert state is not None

    parsed = parse_redbook_initial_state(state, NOTE_ID)
    assert parsed is not None
    # ``undefined`` inside the title string literal was NOT turned into ``null``!
    assert "value:undefined" in parsed["title"]
    assert "</script>" in parsed["title"]
    assert parsed["author"] == "美食作者"
    assert parsed["duration_ms"] == 12_000
    assert parsed["cover_url"] == "https://sns-webpic-qc.xhscdn.com/cover_hd.jpg"
    assert parsed["video_url_candidates"] == [
        "https://sns-video-v3.xhscdn.com/high_1080.mp4?sign=HIGH",
        "https://sns-bak-v1.xhscdn.com/high_1080.mp4",
        "https://sns-video-v3.xhscdn.com/low_540.mp4?sign=LOW",
        "https://sns-video-bd.xhscdn.com/pre_post/origin_raw_key",
        "https://sns-video-hw.xhscdn.com/pre_post/origin_raw_key",
    ]


def test_xhslink_short_url_preserves_xsec_source_and_fetches_once(monkeypatch) -> None:
    monkeypatch.setattr(
        protocol_module,
        "is_public_dns_hostname",
        lambda _host, _cache=None: True,
    )
    calls: list[tuple[str, str]] = []

    resolved_mobile = (
        f"https://www.xiaohongshu.com/discovery/item/{NOTE_ID}"
        f"?xsec_source=app_share&xhsshare=CopyLink&xsec_token={XSEC_TOKEN}"
    )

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
            calls.append((url, headers.get("User-Agent", "")))
            if "xhslink.com" in url:
                return _FakeResponse(302, headers={"location": resolved_mobile})
            return _FakeResponse(200, text=_pc_ssr_html())

    monkeypatch.setattr(protocol_module.httpx, "Client", Client)

    share_copy = (
        "42 作者发布了一篇小红书笔记 http://xhslink.com/a/ShortCode123，复制本条信息，打开【小红书】App查看！"
    )
    result = RedbookParser().parse(share_copy)
    assert result["success"] is True
    assert result["video_id"] == NOTE_ID
    assert calls == [
        ("http://xhslink.com/a/ShortCode123", protocol_module.REDBOOK_MOBILE_USER_AGENT),
        (resolved_mobile, protocol_module.REDBOOK_MOBILE_USER_AGENT),
    ]


def test_missing_token_and_image_note_produce_actionable_safe_errors(
    tmp_path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        protocol_module,
        "is_public_dns_hostname",
        lambda _host, _cache=None: True,
    )

    class MissingTokenClient:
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
                headers={
                    "location": (
                        "https://www.xiaohongshu.com/404/sec_abc"
                        "?error_code=300031&source=xhs_sec_server"
                    )
                },
            )

    monkeypatch.setattr(protocol_module.httpx, "Client", MissingTokenClient)
    missing_tok = RedbookParser().parse(f"https://www.xiaohongshu.com/explore/{NOTE_ID}")
    assert missing_tok["success"] is False
    assert missing_tok["error_code"] == "redbook_token_required"

    # Image-only note parses cleanly for /api/download/parse, and gives a clear
    # image-note message when download_video / extract_from_link is requested.
    class ImageNoteClient:
        def __init__(self, **_kwargs) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        @staticmethod
        def get(_url: str, *, headers: dict[str, str], timeout=None):
            return _FakeResponse(200, text=_mobile_image_note_html())

    monkeypatch.setattr(protocol_module.httpx, "Client", ImageNoteClient)
    downloader = VideoDownloader()
    parsed_img = downloader.parse_video(
        f"https://www.xiaohongshu.com/discovery/item/{NOTE_ID}?xsec_source=app_share&xsec_token={XSEC_TOKEN}"
    )
    assert parsed_img["success"] is True
    assert len(parsed_img["images"]) == 2
    assert parsed_img["video_url"] == ""

    service = ExtractService(downloader=downloader)
    with pytest.raises(ExtractLinkError) as exc_info:
        service.extract_from_link(
            f"https://www.xiaohongshu.com/discovery/item/{NOTE_ID}?xsec_source=app_share&xsec_token={XSEC_TOKEN}"
        )
    assert exc_info.value.error_code == "REDBOOK_IMAGE_NOTE_UNSUPPORTED"
    assert "图文笔记" in str(exc_info.value)


def test_video_downloader_supports_redbook_multi_cdn_and_ssrf_guard(
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    first = "https://sns-video-v3.xhscdn.com/stream/master.mp4?sign=SECRET_XHS_1"
    second = "https://sns-bak-v1.xhscdn.com/stream/backup.mp4?sign=SECRET_XHS_2"
    downloader = VideoDownloader()

    monkeypatch.setattr(
        downloader,
        "parse_video",
        lambda _share_text: {
            "success": True,
            "platform": "小红书",
            "title": "小红书多源回退测试",
            "video_url": first,
            "video_url_raw": first,
            "video_url_candidates": [first, second],
        },
    )
    seen_referers: list[str] = []

    class StreamClient:
        def __init__(self, **kwargs) -> None:
            assert kwargs.get("follow_redirects") is False

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        @staticmethod
        def stream(_method: str, url: str, **kwargs):
            headers = kwargs.get("headers") or {}
            seen_referers.append(headers.get("Referer", ""))
            if url == first:
                return _FakeResponse(502)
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
            in {"sns-video-v3.xhscdn.com", "sns-bak-v1.xhscdn.com"}
            else []
        ),
    )

    ok, saved_path, info = downloader.download_video(
        f"https://www.xiaohongshu.com/explore/{NOTE_ID}?xsec_token={XSEC_TOKEN}",
        save_dir=str(tmp_path),
    )
    assert ok is True
    assert info["video_url"] == second
    assert "video_url_candidates" not in info
    assert all(r == "https://www.xiaohongshu.com/" for r in seen_referers)
    with open(saved_path, "rb") as file_obj:
        assert file_obj.read() == _VALID_MP4
    out = capsys.readouterr().out
    assert "SECRET_XHS_1" not in out
    assert "SECRET_XHS_2" not in out

    with pytest.raises(RedbookProtocolError) as bad_host:
        resolve_redbook_share_target("https://attacker.example/explore/" + NOTE_ID)
    assert bad_host.value.code == "unsupported_url"
