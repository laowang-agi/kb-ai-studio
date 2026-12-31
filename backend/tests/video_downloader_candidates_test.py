from urllib.parse import parse_qs, urlparse

from kb_utils import video_downloader as video_downloader_module
from kb_utils.video_downloader import VideoDownloader


_VALID_MP4 = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00" + b"video-data"


class _RedirectResponse:
    def __init__(
        self,
        status_code: int,
        *,
        location: str = "",
        chunks: tuple[bytes, ...] = (),
    ) -> None:
        self.status_code = status_code
        self.headers = {"location": location} if location else {}
        self._chunks = chunks
        self.consumed_chunks = 0
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _traceback) -> None:
        self.closed = True
        return None

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError("request failed")

    def iter_bytes(self, chunk_size: int):
        assert chunk_size in {4096, 8192}
        for chunk in self._chunks:
            self.consumed_chunks += 1
            yield chunk


def _install_redirect_client(
    monkeypatch,
    *,
    probe_responses: dict[str, _RedirectResponse],
    stream_responses: dict[str, _RedirectResponse] | None = None,
    resolved_ips: dict[str, str] | None = None,
) -> tuple[list[tuple[str, str]], list[bool]]:
    events: list[tuple[str, str]] = []
    follow_redirects_values: list[bool] = []
    stream_routes = stream_responses or {}
    dns_routes = resolved_ips or {}

    class Client:
        def __init__(self, **kwargs) -> None:
            follow_redirects_values.append(bool(kwargs.get("follow_redirects")))

        def __enter__(self):
            return self

        def __exit__(self, _exc_type, _exc, _traceback) -> None:
            return None

        def stream(self, method: str, url: str, **kwargs):
            assert method == "GET"
            headers = kwargs.get("headers") or {}
            request_kind = "probe" if "Range" in headers else "stream"
            events.append((request_kind, url))
            routes = probe_responses if request_kind == "probe" else stream_routes
            return routes[url]

    def fake_getaddrinfo(host: str, port: int, **_kwargs):
        address = dns_routes.get(host, "1.1.1.1")
        return [(2, 1, 6, "", (address, port))]

    monkeypatch.setattr(video_downloader_module.httpx, "Client", Client)
    monkeypatch.setattr(
        video_downloader_module.socket,
        "getaddrinfo",
        fake_getaddrinfo,
    )
    return events, follow_redirects_values


def _douyin_result(
    candidates: list[str],
    *,
    raw_url: str = "",
) -> dict[str, object]:
    return {
        "success": True,
        "title": "candidate-test",
        "video_url": candidates[0] if candidates else "",
        "video_url_raw": raw_url,
        "video_url_candidates": candidates,
    }


def test_douyin_candidates_fall_back_to_second_url_and_update_result(
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    first = "https://v26-web.douyinvod.com/video.mp4?signature=SECRET_FIRST"
    second = "https://v11-weba.douyinvod.com/video.mp4?signature=SECRET_SECOND"
    downloader = VideoDownloader()
    monkeypatch.setattr(
        downloader,
        "parse_video",
        lambda _share_text: _douyin_result([first, second]),
    )
    attempted: list[str] = []

    def fake_download(url: str, _save_path: str, **_kwargs) -> bool:
        attempted.append(url)
        return url == second

    monkeypatch.setattr(downloader, "_download_file", fake_download)

    success, _path, video_info = downloader.download_video(
        "https://v.douyin.com/example/",
        save_dir=str(tmp_path),
    )

    assert success is True
    assert attempted == [first, second]
    assert video_info["video_url"] == second
    assert "video_url_candidates" not in video_info
    output = capsys.readouterr().out
    assert first not in output
    assert second not in output


def test_douyin_candidates_are_deduplicated_before_download(
    tmp_path,
    monkeypatch,
) -> None:
    first = "https://v26-web.douyinvod.com/one.mp4?signature=one"
    second = "https://v11-weba.douyinvod.com/two.mp4?signature=two"
    downloader = VideoDownloader()
    monkeypatch.setattr(
        downloader,
        "parse_video",
        lambda _share_text: _douyin_result(
            [first, first, "", second, first, second]
        ),
    )
    attempted: list[str] = []

    def fake_download(url: str, _save_path: str, **_kwargs) -> bool:
        attempted.append(url)
        return url == second

    monkeypatch.setattr(downloader, "_download_file", fake_download)

    success, _path, video_info = downloader.download_video(
        "https://v.douyin.com/example/",
        save_dir=str(tmp_path),
    )

    assert success is True
    assert attempted == [first, second]
    assert "video_url_candidates" not in video_info


def test_douyin_candidates_exhaust_before_legacy_aweme_line_fallback(
    tmp_path,
    monkeypatch,
) -> None:
    first = "https://v26-web.douyinvod.com/one.mp4?signature=one"
    second = "https://v11-weba.douyinvod.com/two.mp4?signature=two"
    raw_url = (
        "https://aweme.snssdk.com/aweme/v1/play/"
        "?video_id=example&line=0"
    )
    recovered = "https://v26-web.douyinvod.com/recovered.mp4?signature=recovered"
    downloader = VideoDownloader()
    monkeypatch.setattr(
        downloader,
        "parse_video",
        lambda _share_text: _douyin_result([first, second], raw_url=raw_url),
    )
    attempted: list[str] = []
    redirect_inputs: list[str] = []

    def fake_download(url: str, _save_path: str, **_kwargs) -> bool:
        attempted.append(url)
        return url == recovered

    def fake_redirect(url: str) -> str:
        redirect_inputs.append(url)
        assert parse_qs(urlparse(url).query)["line"] == ["1"]
        return recovered

    monkeypatch.setattr(downloader, "_download_file", fake_download)
    monkeypatch.setattr(
        downloader.parsers["douyin"],
        "_get_video_redirect_url",
        fake_redirect,
    )

    success, _path, video_info = downloader.download_video(
        "https://v.douyin.com/example/",
        save_dir=str(tmp_path),
    )

    assert success is True
    assert attempted == [first, second, recovered]
    assert len(redirect_inputs) == 1
    assert video_info["video_url"] == recovered
    assert "video_url_candidates" not in video_info


def test_non_douyin_download_ignores_douyin_candidate_and_line_fallback(
    tmp_path,
    monkeypatch,
) -> None:
    primary = "https://sns-video.example/xhs.mp4"
    douyin_candidate = "https://v26-web.douyinvod.com/video.mp4?signature=secret"
    downloader = VideoDownloader()
    monkeypatch.setattr(
        downloader,
        "parse_video",
        lambda _share_text: {
            "success": True,
            "title": "xhs-test",
            "video_url": primary,
            "video_url_raw": (
                "https://aweme.snssdk.com/aweme/v1/play/"
                "?video_id=example&line=0"
            ),
            "video_url_candidates": [douyin_candidate],
        },
    )
    attempted: list[str] = []
    monkeypatch.setattr(
        downloader,
        "_download_file",
        lambda url, _save_path, **_kwargs: attempted.append(url) or False,
    )
    monkeypatch.setattr(
        downloader.parsers["douyin"],
        "_get_video_redirect_url",
        lambda _url: (_ for _ in ()).throw(
            AssertionError("non-Douyin download must not use Aweme fallback")
        ),
    )

    success, _path, video_info = downloader.download_video(
        "https://www.xiaohongshu.com/explore/example",
        save_dir=str(tmp_path),
    )

    assert success is False
    assert attempted == [primary]
    assert "video_url_candidates" not in video_info


def test_douyin_media_redirect_refuses_cross_domain_target(
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    initial = "https://v26-web.douyinvod.com/start?signature=SECRET_INITIAL"
    target = "https://attacker.example/video?signature=SECRET_TARGET"
    events, follow_values = _install_redirect_client(
        monkeypatch,
        probe_responses={
            initial: _RedirectResponse(302, location=target),
        },
    )

    success = VideoDownloader()._download_file(  # noqa: SLF001
        initial,
        str(tmp_path / "video.mp4"),
        enforce_douyin_media_safety=True,
    )

    assert success is False
    assert events == [("probe", initial)]
    assert follow_values == [False]
    output = capsys.readouterr().out
    assert initial not in output
    assert target not in output


def test_douyin_media_redirect_refuses_http_target(
    tmp_path,
    monkeypatch,
) -> None:
    initial = "https://v26-web.douyinvod.com/start"
    target = "http://v11-web.douyinvod.com/video"
    events, _follow_values = _install_redirect_client(
        monkeypatch,
        probe_responses={
            initial: _RedirectResponse(302, location=target),
        },
    )

    success = VideoDownloader()._download_file(  # noqa: SLF001
        initial,
        str(tmp_path / "video.mp4"),
        enforce_douyin_media_safety=True,
    )

    assert success is False
    assert events == [("probe", initial)]


def test_douyin_media_redirect_refuses_nonstandard_https_port(
    tmp_path,
    monkeypatch,
) -> None:
    initial = "https://v26-web.douyinvod.com/start"
    target = "https://v11-web.douyinvod.com:8443/video"
    events, _follow_values = _install_redirect_client(
        monkeypatch,
        probe_responses={
            initial: _RedirectResponse(302, location=target),
        },
    )

    success = VideoDownloader()._download_file(  # noqa: SLF001
        initial,
        str(tmp_path / "video.mp4"),
        enforce_douyin_media_safety=True,
    )

    assert success is False
    assert events == [("probe", initial)]


def test_douyin_media_redirect_refuses_private_dns_target(
    tmp_path,
    monkeypatch,
) -> None:
    initial = "https://v26-web.douyinvod.com/start"
    target = "https://v11-web.douyinvod.com/video"
    events, _follow_values = _install_redirect_client(
        monkeypatch,
        probe_responses={
            initial: _RedirectResponse(302, location=target),
        },
        resolved_ips={
            "v26-web.douyinvod.com": "1.1.1.1",
            "v11-web.douyinvod.com": "10.0.0.8",
        },
    )

    success = VideoDownloader()._download_file(  # noqa: SLF001
        initial,
        str(tmp_path / "video.mp4"),
        enforce_douyin_media_safety=True,
    )

    assert success is False
    assert events == [("probe", initial)]


def test_douyin_media_redirect_refuses_multicast_dns_target(
    tmp_path,
    monkeypatch,
) -> None:
    initial = "https://v26-web.douyinvod.com/start"
    events, _follow_values = _install_redirect_client(
        monkeypatch,
        probe_responses={
            initial: _RedirectResponse(206, chunks=(b"probe",)),
        },
        resolved_ips={"v26-web.douyinvod.com": "224.0.0.1"},
    )

    success = VideoDownloader()._download_file(  # noqa: SLF001
        initial,
        str(tmp_path / "video.mp4"),
        enforce_douyin_media_safety=True,
    )

    assert success is False
    assert events == []


def test_windows_proxy_fake_ip_is_accepted_only_for_allowlisted_media(
    tmp_path,
    monkeypatch,
) -> None:
    media_url = "https://v26-web.douyinvod.com/video"
    monkeypatch.setattr(video_downloader_module.sys, "platform", "win32")
    _events, _follow_values = _install_redirect_client(
        monkeypatch,
        probe_responses={
            media_url: _RedirectResponse(206, chunks=(b"probe",)),
        },
        stream_responses={
            media_url: _RedirectResponse(200, chunks=(_VALID_MP4,)),
        },
        resolved_ips={"v26-web.douyinvod.com": "198.18.0.42"},
    )

    success = VideoDownloader()._download_file(  # noqa: SLF001
        media_url,
        str(tmp_path / "video.mp4"),
        enforce_douyin_media_safety=True,
    )

    assert success is True


def test_douyin_media_redirect_allows_safe_cdn_for_probe_and_stream(
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    initial = "https://v26-web.douyinvod.com/start?signature=SECRET_INITIAL"
    target = "https://v11-web.douyinvod.com/video?signature=SECRET_TARGET"
    probe_redirect = _RedirectResponse(302, location=target)
    probe_final = _RedirectResponse(206, chunks=(b"probe", b"unused"))
    stream_redirect = _RedirectResponse(307, location=target)
    stream_final = _RedirectResponse(200, chunks=(_VALID_MP4,))
    events, follow_values = _install_redirect_client(
        monkeypatch,
        probe_responses={
            initial: probe_redirect,
            target: probe_final,
        },
        stream_responses={
            initial: stream_redirect,
            target: stream_final,
        },
        resolved_ips={
            "v26-web.douyinvod.com": "1.1.1.1",
            "v11-web.douyinvod.com": "8.8.8.8",
        },
    )
    target_path = tmp_path / "video.mp4"

    success = VideoDownloader()._download_file(  # noqa: SLF001
        initial,
        str(target_path),
        enforce_douyin_media_safety=True,
    )

    assert success is True
    assert target_path.read_bytes() == _VALID_MP4
    assert events == [
        ("probe", initial),
        ("probe", target),
        ("stream", initial),
        ("stream", target),
    ]
    assert follow_values == [False, False]
    assert probe_redirect.closed is True
    assert probe_final.closed is True
    assert probe_final.consumed_chunks == 1
    output = capsys.readouterr().out
    assert initial not in output
    assert target not in output


def test_douyin_probe_closes_200_stream_after_first_chunk(
    tmp_path,
    monkeypatch,
) -> None:
    media_url = "https://v26-web.douyinvod.com/video"
    probe_response = _RedirectResponse(
        200,
        chunks=(b"first", b"large-second", b"large-third"),
    )
    stream_response = _RedirectResponse(200, chunks=(_VALID_MP4,))
    _events, _follow_values = _install_redirect_client(
        monkeypatch,
        probe_responses={media_url: probe_response},
        stream_responses={media_url: stream_response},
    )

    success = VideoDownloader()._download_file(  # noqa: SLF001
        media_url,
        str(tmp_path / "video.mp4"),
        enforce_douyin_media_safety=True,
    )

    assert success is True
    assert probe_response.consumed_chunks == 1
    assert probe_response.closed is True


def test_signed_cdn_failure_is_not_line_rewritten_or_logged(
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    signed_url = (
        "https://v26-web.douyinvod.com/video.mp4"
        "?line=9&signature=DO_NOT_LOG_THIS"
    )
    attempted: list[str] = []

    class FailingClient:
        def __init__(self, **_kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, _exc_type, _exc, _traceback) -> None:
            return None

        def stream(self, _method: str, url: str, **_kwargs):
            attempted.append(url)
            raise RuntimeError(f"failed signed request: {url}")

    monkeypatch.setattr(
        video_downloader_module.httpx,
        "Client",
        lambda **kwargs: FailingClient(**kwargs),
    )
    monkeypatch.setattr(
        video_downloader_module.socket,
        "getaddrinfo",
        lambda _host, port, **_kwargs: [(2, 1, 6, "", ("1.1.1.1", port))],
    )

    success = VideoDownloader()._download_file(  # noqa: SLF001
        signed_url,
        str(tmp_path / "video.mp4"),
    )

    assert success is False
    assert attempted == [signed_url]
    assert signed_url not in capsys.readouterr().out


def test_parse_failure_drops_temporary_candidates_before_return(
    tmp_path,
    monkeypatch,
) -> None:
    downloader = VideoDownloader()
    monkeypatch.setattr(
        downloader,
        "parse_video",
        lambda _share_text: {
            "success": False,
            "error": "parse failed",
            "video_url_candidates": [
                "https://v26-web.douyinvod.com/video.mp4?signature=secret"
            ],
        },
    )

    success, _path, video_info = downloader.download_video(
        "https://v.douyin.com/example/",
        save_dir=str(tmp_path),
    )

    assert success is False
    assert video_info["error"] == "parse failed"
    assert "video_url_candidates" not in video_info
