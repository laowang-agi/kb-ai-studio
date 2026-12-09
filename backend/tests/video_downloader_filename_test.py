import asyncio
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.api.routers.download import _safe_filename, download_video
from app.api.schemas.download_schemas import VideoDownloadRequest
from kb_utils import video_downloader as video_downloader_module
from kb_utils.video_downloader import VideoDownloader


def test_long_chinese_title_is_utf8_safe_for_linux_filesystems(tmp_path, monkeypatch) -> None:
    downloader = VideoDownloader()
    long_title = (
        "别给孩子贴负面标签家长做到这3点 还记得曾经在外人面前被贬低的童年自己吗 "
        "不要复刻打压式的原生伤害你随口的一句话都可能变成她的人生剧本 "
        "好好说话温柔立界养出内心有底气敢堂堂正正做自己的小孩"
    )
    assert len(f"{long_title}.mp4".encode("utf-8")) > 255

    monkeypatch.setattr(
        downloader,
        "parse_video",
        lambda _share_text: {
            "success": True,
            "title": long_title,
            "video_url": "https://example.invalid/video.mp4",
            "video_url_raw": "",
        },
    )

    def fake_download(_url: str, save_path: str, **_kwargs) -> bool:
        Path(save_path).write_bytes(b"video")
        return True

    monkeypatch.setattr(downloader, "_download_file", fake_download)

    success, video_path, _video_info = downloader.download_video(
        "https://v.douyin.com/example/",
        save_dir=str(tmp_path),
    )

    output_name = Path(video_path).name
    assert success is True
    assert Path(video_path).read_bytes() == b"video"
    assert output_name.endswith(".mp4")
    assert len(output_name) <= 104
    assert len(output_name.encode("utf-8")) <= 240


@pytest.mark.parametrize(
    "filename",
    ["../escape.mp4", "..\\escape.mp4", "folder/name.mp4", "folder\\name.mp4"],
)
def test_download_api_rejects_filename_paths(filename: str) -> None:
    with pytest.raises(HTTPException) as exc_info:
        _safe_filename(filename)

    assert exc_info.value.status_code == 400


def test_download_route_preserves_invalid_filename_as_400() -> None:
    request = VideoDownloadRequest(
        share_text="https://v.douyin.com/example/",
        filename="../escape.mp4",
    )

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(download_video(request, object()))  # type: ignore[arg-type]

    assert exc_info.value.status_code == 400


def test_custom_filename_is_normalized_inside_download_directory(tmp_path, monkeypatch) -> None:
    downloader = VideoDownloader()
    monkeypatch.setattr(
        downloader,
        "parse_video",
        lambda _share_text: {
            "success": True,
            "title": "ignored",
            "video_url": "https://example.invalid/video.mp4",
            "video_url_raw": "",
        },
    )

    captured_paths: list[Path] = []

    def fake_download(_url: str, save_path: str, **_kwargs) -> bool:
        captured_paths.append(Path(save_path))
        return True

    monkeypatch.setattr(downloader, "_download_file", fake_download)

    success, video_path, _video_info = downloader.download_video(
        "https://v.douyin.com/example/",
        save_dir=str(tmp_path),
        filename="../../outside.mp4",
    )

    assert success is True
    assert Path(video_path).parent == tmp_path
    assert Path(video_path).name == "outside.mp4"
    assert captured_paths == [Path(video_path)]


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("CON.mp4", "_CON.mp4"),
        ("aux.txt", "_aux.txt.mp4"),
        ("LPT1", "_LPT1.mp4"),
        ("CONIN$", "_CONIN$.mp4"),
        ("COM¹", "_COM¹.mp4"),
    ],
)
def test_windows_reserved_filenames_are_prefixed(filename: str, expected: str) -> None:
    assert VideoDownloader()._build_output_filename(filename) == expected  # noqa: SLF001


@pytest.mark.parametrize("filename", ["こんにちは", "안녕하세요", "résumé", "家庭✨"])
def test_valid_unicode_filename_characters_are_preserved(filename: str) -> None:
    assert VideoDownloader()._build_output_filename(filename) == f"{filename}.mp4"  # noqa: SLF001


def test_automatic_filenames_are_unique(tmp_path, monkeypatch) -> None:
    downloader = VideoDownloader()
    monkeypatch.setattr(
        downloader,
        "parse_video",
        lambda _share_text: {
            "success": True,
            "title": "same title",
            "video_url": "https://example.invalid/video.mp4",
            "video_url_raw": "",
        },
    )
    monkeypatch.setattr(downloader, "_download_file", lambda *_args, **_kwargs: True)

    first = downloader.download_video("https://v.douyin.com/one/", save_dir=str(tmp_path))[1]
    second = downloader.download_video("https://v.douyin.com/two/", save_dir=str(tmp_path))[1]

    assert first != second
    assert Path(first).parent == tmp_path
    assert Path(second).parent == tmp_path


class _FakeResponse:
    def __init__(self, chunks: list[bytes], *, failure: Exception | None = None) -> None:
        self._chunks = chunks
        self._failure = failure

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _traceback) -> None:
        return None

    @staticmethod
    def raise_for_status() -> None:
        return None

    def iter_bytes(self, chunk_size: int):
        assert chunk_size == 8192
        yield from self._chunks
        if self._failure is not None:
            raise self._failure


class _FakeHttpClient:
    def __init__(self, stream_response: _FakeResponse, **_kwargs) -> None:
        self._stream_response = stream_response

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _traceback) -> None:
        return None

    @staticmethod
    def get(_url: str, *, headers: dict[str, str]) -> _FakeResponse:
        assert headers["Range"] == "bytes=0-4095"
        return _FakeResponse([])

    def stream(self, method: str, _url: str, *, headers: dict[str, str]) -> _FakeResponse:
        assert method == "GET"
        assert headers["Referer"] == "https://www.douyin.com/"
        return self._stream_response


def _install_fake_http_client(monkeypatch, response: _FakeResponse) -> None:
    monkeypatch.setattr(
        video_downloader_module.httpx,
        "Client",
        lambda **kwargs: _FakeHttpClient(response, **kwargs),
    )


def test_atomic_download_replaces_target_only_after_valid_mp4(tmp_path, monkeypatch) -> None:
    target = tmp_path / "target.mp4"
    target.write_bytes(b"old")
    valid_mp4 = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00" + b"video-data"
    _install_fake_http_client(monkeypatch, _FakeResponse([valid_mp4]))

    assert VideoDownloader()._download_file("https://cdn.example/video", str(target)) is True  # noqa: SLF001
    assert target.read_bytes() == valid_mp4
    assert list(tmp_path.glob(".*.part")) == []


@pytest.mark.parametrize(
    "response",
    [
        _FakeResponse([b"\x00\x00\x00\x20ftypisom"], failure=RuntimeError("connection lost")),
        _FakeResponse([b"<html>blocked</html>"]),
    ],
)
def test_failed_or_invalid_download_preserves_existing_target(tmp_path, monkeypatch, response) -> None:
    target = tmp_path / "target.mp4"
    target.write_bytes(b"existing-good-file")
    _install_fake_http_client(monkeypatch, response)

    assert VideoDownloader()._download_file("https://cdn.example/video", str(target)) is False  # noqa: SLF001
    assert target.read_bytes() == b"existing-good-file"
    assert list(tmp_path.glob(".*.part")) == []
