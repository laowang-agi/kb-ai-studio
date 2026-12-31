from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from parser import douyin as douyin_module
from parser import douyin_browser as douyin_browser_module
from parser.douyin import DouyinParser
from parser.douyin_browser import (
    DouyinBrowserError,
    _run_browser_extract,
    find_aweme_detail,
    is_explicit_content_unavailable,
    normalize_aweme_detail,
    normalize_dom_fallback,
)


VIDEO_ID = "7662698619041138036"


def _play_addr(url: str, width: int, height: int) -> dict:
    return {"url_list": [url], "width": width, "height": height}


def _aweme_payload() -> dict:
    return {
        "aweme_id": VIDEO_ID,
        "desc": "测试作品",
        "author": {"nickname": "测试作者"},
        "duration": 12_345,
        "video": {
            "bit_rate": [
                {
                    "is_h265": 1,
                    "bit_rate": 9_000_000,
                    "play_addr": _play_addr(
                        "https://v26-web.douyinvod.com/h265.mp4?token=secret",
                        2160,
                        3840,
                    ),
                },
                {
                    "is_h265": 0,
                    "bit_rate": 900_000,
                    "play_addr": _play_addr(
                        "https://v11-web.douyinvod.com/720.mp4?token=secret",
                        720,
                        1280,
                    ),
                },
                {
                    "is_h265": 0,
                    "bit_rate": 1_800_000,
                    "play_addr": _play_addr(
                        "https://v26-web.douyinvod.com/1080.mp4?token=secret",
                        1080,
                        1920,
                    ),
                },
            ],
            "cover": {
                "url_list": ["https://p3.douyinpic.com/cover.jpeg?token=secret"]
            },
        },
    }


def test_find_aweme_detail_recurses_but_requires_the_exact_work_id() -> None:
    wrong = {**_aweme_payload(), "aweme_id": "7000000000000000000"}
    target = _aweme_payload()
    payload = {"data": {"aweme_list": [wrong, {"nested": target}]}}

    assert find_aweme_detail(payload, VIDEO_ID) == target
    assert find_aweme_detail(payload, "7999999999999999999") is None


def test_explicit_content_unavailable_signals_do_not_expose_platform_text() -> None:
    assert is_explicit_content_unavailable(
        {
            "status_code": 4,
            "status_msg": "UPSTREAM_PRIVATE_TRACE_DO_NOT_ECHO",
        }
    ) is True
    assert is_explicit_content_unavailable(
        {
            "data": {
                "filter_list": [
                    {"detail_msg": "UPSTREAM_FILTER_DETAIL_DO_NOT_ECHO"}
                ]
            }
        }
    ) is True
    assert is_explicit_content_unavailable(
        {"status_code": 0, "status_msg": "success", "data": {}}
    ) is False
    exact_filter = {
        "status_code": 0,
        "aweme_detail": None,
        "filter_detail": {"aweme_id": VIDEO_ID},
    }
    assert is_explicit_content_unavailable(exact_filter, VIDEO_ID) is True
    assert is_explicit_content_unavailable(
        exact_filter,
        "7000000000000000000",
    ) is False
    assert is_explicit_content_unavailable(
        {
            "status_code": 0,
            "aweme_detail": None,
            "data": {"filter_detail": {"aweme_id": VIDEO_ID}},
        },
        VIDEO_ID,
    ) is False


def test_normalize_aweme_detail_prefers_largest_h264_and_keeps_fallbacks() -> None:
    result = normalize_aweme_detail(_aweme_payload(), VIDEO_ID)

    assert result["video_url"].startswith(
        "https://v26-web.douyinvod.com/1080.mp4"
    )
    assert "h265" not in " ".join(result["video_url_candidates"])
    assert len(result["video_url_candidates"]) == 2
    assert result["duration_ms"] == 12_345
    assert result["source"] == "browser_json"


def test_browser_candidate_list_is_bounded_to_three_renditions_and_six_urls() -> None:
    payload = _aweme_payload()
    payload["video"]["bit_rate"] = [
        {
            "is_h265": 0,
            "bit_rate": bitrate,
            "play_addr": {
                "width": width,
                "height": height,
                "url_list": [
                    f"https://v26-web.douyinvod.com/{width}-{index}.mp4"
                    for index in range(3)
                ],
            },
        }
        for width, height, bitrate in (
            (2160, 3840, 4_000_000),
            (1080, 1920, 2_000_000),
            (720, 1280, 1_000_000),
            (540, 960, 500_000),
        )
    ]

    result = normalize_aweme_detail(payload, VIDEO_ID)

    assert len(result["video_url_candidates"]) == 6
    assert all("540-" not in url for url in result["video_url_candidates"])


def test_normalize_aweme_detail_rejects_untrusted_or_mismatched_media() -> None:
    payload = _aweme_payload()
    payload["video"]["bit_rate"] = [
        {
            "is_h265": 0,
            "play_addr": _play_addr(
                "https://attacker.example/internal.mp4", 1080, 1920
            ),
        }
    ]
    payload["video"].pop("cover")

    with pytest.raises(DouyinBrowserError) as exc_info:
        normalize_aweme_detail(payload, VIDEO_ID)
    assert exc_info.value.code == "media_url_missing"

    with pytest.raises(DouyinBrowserError) as mismatch:
        normalize_aweme_detail(_aweme_payload(), "7999999999999999999")
    assert mismatch.value.code == "content_mismatch"


def test_dom_fallback_requires_the_exact_page_work_id() -> None:
    payload = {
        "page_video_id": VIDEO_ID,
        "video_url": "https://v26-web.douyinvod.com/video.mp4?token=secret",
        "title": "测试作品",
        "author": "测试作者",
    }

    assert normalize_dom_fallback(payload, VIDEO_ID)["source"] == "browser_dom"
    with pytest.raises(DouyinBrowserError) as mismatch:
        normalize_dom_fallback(
            {**payload, "page_video_id": "7000000000000000000"}, VIDEO_ID
        )
    assert mismatch.value.code == "content_mismatch"


def test_parser_falls_back_to_browser_and_preserves_download_candidates(
    monkeypatch,
) -> None:
    parser = DouyinParser()
    monkeypatch.setattr(
        parser,
        "_resolve_share_url",
        lambda _url: f"https://www.douyin.com/video/{VIDEO_ID}",
    )
    monkeypatch.setattr(
        douyin_module,
        "extract_douyin_with_protocol",
        lambda _video_id: None,
    )
    monkeypatch.setattr(
        douyin_module,
        "extract_douyin_with_browser",
        lambda video_id: normalize_aweme_detail(_aweme_payload(), video_id),
    )

    result = parser.parse(
        "7.28 复制打开抖音，看看作品 https://v.douyin.com/example/。"
    )

    assert result["success"] is True
    assert result["video_id"] == VIDEO_ID
    assert result["source"] == "browser_json"
    assert len(result["video_url_candidates"]) == 2


def test_explicit_protocol_content_error_does_not_launch_browser(monkeypatch) -> None:
    parser = DouyinParser()
    monkeypatch.setattr(
        parser,
        "_resolve_share_url",
        lambda _url: f"https://www.douyin.com/video/{VIDEO_ID}",
    )
    monkeypatch.setattr(
        douyin_module,
        "extract_douyin_with_protocol",
        lambda _video_id: {
            "_error": "该抖音作品暂时无法访问，可能已删除、设为私密或限制分享",
            "_error_code": "content_unavailable",
        },
    )
    monkeypatch.setattr(
        douyin_module,
        "extract_douyin_with_browser",
        lambda _video_id: (_ for _ in ()).throw(
            AssertionError("explicit content errors must not launch a browser")
        ),
    )

    result = parser.parse("https://v.douyin.com/example/")

    assert result == {
        "success": False,
        "platform": "抖音",
        "error": "该抖音作品暂时无法访问，可能已删除、设为私密或限制分享",
        "error_code": "content_unavailable",
    }


def test_parser_uses_protocol_result_without_launching_browser(monkeypatch) -> None:
    parser = DouyinParser()
    monkeypatch.setattr(
        parser,
        "_resolve_share_url",
        lambda _url: f"https://www.douyin.com/video/{VIDEO_ID}",
    )
    protocol_result = normalize_aweme_detail(_aweme_payload(), VIDEO_ID)
    protocol_result["source"] = "protocol_json"
    monkeypatch.setattr(
        douyin_module,
        "extract_douyin_with_protocol",
        lambda _video_id: protocol_result,
    )
    monkeypatch.setattr(
        douyin_module,
        "extract_douyin_with_browser",
        lambda _video_id: (_ for _ in ()).throw(
            AssertionError("protocol success must not launch a browser")
        ),
    )

    result = parser.parse("https://v.douyin.com/example/")

    assert result["success"] is True
    assert result["source"] == "protocol_json"
    assert result["video_id"] == VIDEO_ID


def test_legacy_unavailable_payload_returns_fixed_message_and_error_code(
    monkeypatch,
) -> None:
    upstream_marker = "UPSTREAM_LEGACY_DETAIL_DO_NOT_ECHO"
    router_payload = {
        "loaderData": {
            "video_(id)/page": {
                "videoInfoRes": {
                    "item_list": [],
                    "filter_list": [{"detail_msg": upstream_marker}],
                }
            }
        }
    }

    class Response:
        status_code = 200
        headers: dict[str, str] = {}
        text = (
            "<script>window._ROUTER_DATA = "
            + json.dumps(router_payload, ensure_ascii=False)
            + "</script>"
        )

        @staticmethod
        def raise_for_status() -> None:
            return None

    class Client:
        def __init__(self, **_kwargs) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        @staticmethod
        def get(_url, **_kwargs):
            return Response()

    monkeypatch.setattr(douyin_module.httpx, "Client", Client)
    monkeypatch.setattr(
        douyin_module,
        "is_public_dns_hostname",
        lambda _host, _cache=None: True,
    )

    result = DouyinParser()._get_video_info_from_router(
        f"https://www.douyin.com/video/{VIDEO_ID}"
    )

    assert result == {
        "_error": "该抖音作品暂时无法访问，可能已删除、设为私密或限制分享",
        "_error_code": "content_unavailable",
    }
    assert upstream_marker not in str(result)


def test_legacy_router_rejects_cross_domain_redirect_without_requesting_it(
    monkeypatch,
) -> None:
    requested: list[str] = []

    class Response:
        status_code = 302
        headers = {"location": "https://attacker.example/private"}
        text = ""

        @staticmethod
        def raise_for_status() -> None:
            return None

    class Client:
        def __init__(self, **kwargs) -> None:
            assert kwargs["follow_redirects"] is False

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        @staticmethod
        def get(url, **_kwargs):
            requested.append(url)
            return Response()

    monkeypatch.setattr(douyin_module.httpx, "Client", Client)
    monkeypatch.setattr(
        douyin_module,
        "is_public_dns_hostname",
        lambda _host, _cache=None: True,
    )

    result = DouyinParser()._get_video_info_from_router(
        f"https://www.douyin.com/video/{VIDEO_ID}"
    )

    assert result == {}
    assert requested == [f"https://www.iesdouyin.com/share/video/{VIDEO_ID}/"]


def test_parser_rejects_non_douyin_url_before_any_request(monkeypatch) -> None:
    parser = DouyinParser()
    monkeypatch.setattr(
        parser,
        "_resolve_share_url",
        lambda _url: (_ for _ in ()).throw(
            AssertionError("untrusted URL must be rejected first")
        ),
    )

    result = parser.parse("https://attacker.example/video/7662698619041138036")

    assert result["success"] is False
    assert result["error_code"] == "unsupported_url"


@pytest.mark.parametrize(
    "url",
    [
        f"https://user@www.douyin.com/video/{VIDEO_ID}",
        f"https://user:password@www.douyin.com/video/{VIDEO_ID}",
        f"https://www.douyin.com:444/video/{VIDEO_ID}",
    ],
)
def test_page_and_media_url_guards_reject_userinfo_and_nonstandard_ports(
    url: str,
) -> None:
    assert douyin_browser_module.is_allowed_douyin_page_url(url) is False
    media_url = url.replace("www.douyin.com/video", "v26-web.douyinvod.com")
    assert douyin_browser_module.is_allowed_douyin_media_url(media_url) is False


def test_public_dns_guard_rejects_mixed_private_results_and_caches(
    monkeypatch,
) -> None:
    calls: list[str] = []

    def fake_getaddrinfo(host, _port, **_kwargs):
        calls.append(host)
        return [
            (2, 1, 6, "", ("93.184.216.34", 443)),
            (2, 1, 6, "", ("192.168.10.5", 443)),
        ]

    monkeypatch.setattr(
        douyin_browser_module.socket, "getaddrinfo", fake_getaddrinfo
    )
    cache: dict[str, bool] = {}

    assert (
        douyin_browser_module.is_public_dns_hostname(
            "www.douyin.com", cache
        )
        is False
    )
    assert (
        douyin_browser_module.is_public_dns_hostname(
            "www.douyin.com", cache
        )
        is False
    )
    assert calls == ["www.douyin.com"]


def test_public_dns_guard_accepts_windows_proxy_fake_ips_only_for_allowlisted_hosts(
    monkeypatch,
) -> None:
    def fake_getaddrinfo(_host, _port, **_kwargs):
        return [
            (2, 1, 6, "", ("198.18.0.194", 443)),
            (23, 1, 6, "", ("fdfe:dcba:9876::9c", 443, 0, 0)),
        ]

    monkeypatch.setattr(douyin_browser_module.os, "name", "nt")
    monkeypatch.setattr(
        douyin_browser_module.socket, "getaddrinfo", fake_getaddrinfo
    )

    assert douyin_browser_module.is_public_dns_hostname("v.douyin.com") is True
    assert (
        douyin_browser_module.is_public_dns_hostname("attacker.example")
        is False
    )


def test_public_dns_guard_rejects_proxy_fake_ips_outside_windows(
    monkeypatch,
) -> None:
    def fake_getaddrinfo(_host, _port, **_kwargs):
        return [
            (2, 1, 6, "", ("198.18.0.194", 443)),
            (23, 1, 6, "", ("fdfe:dcba:9876::9c", 443, 0, 0)),
        ]

    monkeypatch.setattr(douyin_browser_module.os, "name", "posix")
    monkeypatch.setattr(
        douyin_browser_module.socket, "getaddrinfo", fake_getaddrinfo
    )

    assert (
        douyin_browser_module.is_public_dns_hostname("v.douyin.com") is False
    )


@pytest.mark.parametrize(
    ("family", "address"),
    [
        (2, "224.0.0.1"),
        (23, "ff02::1"),
    ],
)
def test_public_dns_guard_rejects_multicast_addresses(
    monkeypatch,
    family: int,
    address: str,
) -> None:
    def fake_getaddrinfo(_host, _port, **_kwargs):
        endpoint = (address, 443) if family == 2 else (address, 443, 0, 0)
        return [(family, 1, 6, "", endpoint)]

    monkeypatch.setattr(douyin_browser_module.os, "name", "nt")
    monkeypatch.setattr(
        douyin_browser_module.socket, "getaddrinfo", fake_getaddrinfo
    )

    assert (
        douyin_browser_module.is_public_dns_hostname("v.douyin.com") is False
    )


def test_video_id_extraction_does_not_truncate_an_overlong_identifier() -> None:
    parser = DouyinParser()

    assert parser._extract_video_id(  # noqa: SLF001
        "https://www.douyin.com/video/12345678901234567890123"
    ) == ""


def test_short_link_resolution_stops_before_fetching_the_full_video_page(
    monkeypatch,
) -> None:
    requested: list[str] = []
    monkeypatch.setattr(
        douyin_module,
        "is_public_dns_hostname",
        lambda _host, _cache=None: True,
    )

    class Response:
        status_code = 302
        headers = {"location": f"https://www.douyin.com/video/{VIDEO_ID}?foo=1"}
        url = "https://v.douyin.com/example/"

        @staticmethod
        def raise_for_status() -> None:
            return None

    class Client:
        def __init__(self, **_kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def get(self, url: str, **_kwargs):
            requested.append(url)
            return Response()

    monkeypatch.setattr(douyin_module.httpx, "Client", Client)

    resolved = DouyinParser()._resolve_share_url(  # noqa: SLF001
        "https://v.douyin.com/example/"
    )

    assert resolved == f"https://www.douyin.com/video/{VIDEO_ID}?foo=1"
    assert requested == ["https://v.douyin.com/example/"]


def test_short_link_resolution_refuses_cross_domain_redirect(monkeypatch) -> None:
    monkeypatch.setattr(
        douyin_module,
        "is_public_dns_hostname",
        lambda _host, _cache=None: True,
    )

    class Response:
        status_code = 302
        headers = {"location": "http://127.0.0.1/private"}
        url = "https://v.douyin.com/example/"

        @staticmethod
        def raise_for_status() -> None:
            return None

    class Client:
        def __init__(self, **_kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        @staticmethod
        def get(_url: str, **_kwargs):
            return Response()

    monkeypatch.setattr(douyin_module.httpx, "Client", Client)

    with pytest.raises(DouyinBrowserError) as exc_info:
        DouyinParser()._resolve_share_url("https://v.douyin.com/example/")  # noqa: SLF001
    assert exc_info.value.code == "unsafe_redirect"


def test_short_link_resolution_refuses_private_dns_before_request(
    monkeypatch,
) -> None:
    requested: list[str] = []

    class Client:
        def __init__(self, **_kwargs) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def get(self, url, **_kwargs):
            requested.append(url)
            raise AssertionError("private DNS target must not be requested")

    monkeypatch.setattr(douyin_module.httpx, "Client", Client)
    monkeypatch.setattr(
        douyin_module,
        "is_public_dns_hostname",
        lambda _host, _cache=None: False,
    )

    with pytest.raises(DouyinBrowserError) as blocked:
        DouyinParser()._resolve_share_url("https://v.douyin.com/example/")

    assert blocked.value.code == "unsafe_redirect"
    assert requested == []
    assert "v.douyin.com" not in str(blocked.value)


def test_legacy_line_fallback_does_not_request_private_dns_target(
    monkeypatch,
) -> None:
    class Client:
        def __init__(self, **_kwargs) -> None:
            raise AssertionError("private media target must not create a client")

    monkeypatch.setattr(douyin_module.httpx, "Client", Client)
    monkeypatch.setattr(
        douyin_module,
        "is_public_dns_hostname",
        lambda _host, _cache=None: False,
    )
    candidate = (
        "https://aweme.snssdk.com/aweme/v1/play/"
        "?video_id=test&line=0"
    )

    assert DouyinParser()._get_best_video_url([candidate]) == ""  # noqa: SLF001


def test_legacy_media_redirect_rejects_cross_domain_location_without_requesting_it(
    monkeypatch,
) -> None:
    candidate = "https://aweme.snssdk.com/aweme/v1/play/?video_id=test"
    requested: list[str] = []

    class Response:
        status_code = 302
        headers = {"location": "https://attacker.example/private.mp4"}

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

    class Client:
        def __init__(self, **kwargs) -> None:
            assert kwargs["follow_redirects"] is False

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        @staticmethod
        def stream(_method, url, **_kwargs):
            requested.append(url)
            return Response()

    monkeypatch.setattr(douyin_module.httpx, "Client", Client)
    monkeypatch.setattr(
        douyin_module,
        "is_public_dns_hostname",
        lambda _host, _cache=None: True,
    )

    assert DouyinParser()._get_video_redirect_url(candidate) == ""  # noqa: SLF001
    assert requested == [candidate]


def test_legacy_media_redirect_does_not_consume_a_200_video_body(
    monkeypatch,
) -> None:
    candidate = "https://aweme.snssdk.com/aweme/v1/play/?video_id=test"

    class Response:
        status_code = 200
        headers: dict[str, str] = {}

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        @staticmethod
        def raise_for_status() -> None:
            return None

        @staticmethod
        def iter_bytes(**_kwargs):
            raise AssertionError("redirect resolution must not consume media bytes")

    class Client:
        def __init__(self, **kwargs) -> None:
            assert kwargs["follow_redirects"] is False

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        @staticmethod
        def stream(_method, url, **_kwargs):
            assert url == candidate
            return Response()

    monkeypatch.setattr(douyin_module.httpx, "Client", Client)
    monkeypatch.setattr(
        douyin_module,
        "is_public_dns_hostname",
        lambda _host, _cache=None: True,
    )

    assert DouyinParser()._get_video_redirect_url(candidate) == candidate  # noqa: SLF001


class _FakeResponse:
    url = "https://www.douyin.com/aweme/v1/web/aweme/detail/?id=redacted"
    status = 200

    @staticmethod
    def json() -> dict:
        return {"aweme_detail": _aweme_payload()}


class _InsecureResponse:
    url = (
        "http://www.douyin.com/aweme/v1/web/aweme/detail/"
        f"?aweme_id={VIDEO_ID}"
    )
    status = 200

    @staticmethod
    def json() -> dict:
        return {
            "aweme_detail": {
                **_aweme_payload(),
                "desc": "HTTP_RESPONSE_MUST_NOT_BE_USED",
            }
        }


def test_browser_runner_closes_anonymous_runtime_after_structured_response(
    monkeypatch,
) -> None:
    state = SimpleNamespace(
        context_closed=False,
        browser_closed=False,
        route_actions=[],
    )
    dns_calls: list[str] = []

    def fake_public_dns(host: str, cache=None) -> bool:
        if cache is not None and host in cache:
            return bool(cache[host])
        dns_calls.append(host)
        result = host != "private.douyinstatic.com"
        if cache is not None:
            cache[host] = result
        return result

    monkeypatch.setattr(
        douyin_browser_module, "is_public_dns_hostname", fake_public_dns
    )

    class Route:
        def abort(self) -> None:
            state.route_actions.append("abort")

        def continue_(self) -> None:
            state.route_actions.append("continue")

    def request(url: str, resource_type: str):
        return SimpleNamespace(url=url, resource_type=resource_type)

    class Page:
        url = f"https://www.douyin.com/video/{VIDEO_ID}"

        def route(self, _pattern, handler) -> None:
            self.route_handler = handler

        def on(self, event, handler) -> None:
            assert event == "response"
            self.response_handler = handler

        @staticmethod
        def set_default_timeout(_timeout) -> None:
            return None

        def goto(self, _url, **_kwargs) -> None:
            self.route_handler(
                Route(),
                request(f"https://www.douyin.com/video/{VIDEO_ID}", "document"),
            )
            self.route_handler(
                Route(), request("http://localhost/private", "fetch")
            )
            self.route_handler(
                Route(), request("https://attacker.example/app.js", "script")
            )
            self.route_handler(
                Route(), request("http://lf.douyinstatic.com/app.js", "script")
            )
            self.route_handler(
                Route(),
                request("https://private.douyinstatic.com/app.js", "script"),
            )
            self.route_handler(
                Route(),
                request("https://lf.douyinstatic.com/app.js", "script"),
            )
            self.response_handler(_InsecureResponse())
            self.response_handler(_FakeResponse())

        @staticmethod
        def wait_for_timeout(_timeout) -> None:
            return None

    class Context:
        def __init__(self) -> None:
            self.page = Page()

        def new_page(self):
            return self.page

        def close(self) -> None:
            state.context_closed = True

    class Browser:
        def __init__(self) -> None:
            self.context = Context()

        def new_context(self, **_kwargs):
            assert _kwargs["accept_downloads"] is False
            assert _kwargs["service_workers"] == "block"
            return self.context

        def close(self) -> None:
            state.browser_closed = True

    class Chromium:
        @staticmethod
        def launch(**_kwargs):
            assert _kwargs["headless"] is True
            assert "--no-sandbox" in _kwargs["args"]
            return Browser()

    class Factory:
        def __enter__(self):
            return SimpleNamespace(chromium=Chromium())

        def __exit__(self, *_args) -> None:
            return None

    result = _run_browser_extract(
        VIDEO_ID,
        timeout_seconds=2,
        playwright_factory=Factory,
    )

    assert result["source"] == "browser_json"
    assert result["title"] == "测试作品"
    assert state.context_closed is True
    assert state.browser_closed is True
    assert state.route_actions == [
        "continue",
        "abort",
        "abort",
        "abort",
        "abort",
        "continue",
    ]
    assert dns_calls == [
        "www.douyin.com",
        "private.douyinstatic.com",
        "lf.douyinstatic.com",
    ]


def test_browser_runner_classifies_target_unavailable_response_and_closes() -> None:
    upstream_marker = "UPSTREAM_STATUS_DETAIL_DO_NOT_ECHO"
    state = SimpleNamespace(context_closed=False, browser_closed=False)

    class Response:
        url = (
            "https://www.douyin.com/aweme/v1/web/aweme/detail/"
            f"?aweme_id={VIDEO_ID}"
        )
        status = 200

        @staticmethod
        def json() -> dict:
            return {
                "status_code": 4,
                "status_msg": upstream_marker,
                "filter_list": [{"detail_msg": upstream_marker}],
            }

    class Page:
        url = f"https://www.douyin.com/video/{VIDEO_ID}"

        @staticmethod
        def route(_pattern, _handler) -> None:
            return None

        def on(self, event, handler) -> None:
            assert event == "response"
            self.response_handler = handler

        @staticmethod
        def set_default_timeout(_timeout) -> None:
            return None

        def goto(self, _url, **_kwargs) -> None:
            self.response_handler(Response())

    class Context:
        @staticmethod
        def new_page():
            return Page()

        def close(self) -> None:
            state.context_closed = True

    class Browser:
        @staticmethod
        def new_context(**kwargs):
            assert kwargs["accept_downloads"] is False
            assert kwargs["service_workers"] == "block"
            return Context()

        def close(self) -> None:
            state.browser_closed = True

    class Chromium:
        @staticmethod
        def launch(**_kwargs):
            return Browser()

    class Factory:
        def __enter__(self):
            return SimpleNamespace(chromium=Chromium())

        def __exit__(self, *_args) -> None:
            return None

    with pytest.raises(DouyinBrowserError) as unavailable:
        _run_browser_extract(
            VIDEO_ID,
            timeout_seconds=2,
            playwright_factory=Factory,
        )

    assert unavailable.value.code == "content_unavailable"
    assert upstream_marker not in str(unavailable.value)
    assert state.context_closed is True
    assert state.browser_closed is True


def test_browser_runner_rejects_same_domain_redirect_to_another_work() -> None:
    state = SimpleNamespace(context_closed=False, browser_closed=False)

    class Page:
        url = "https://www.douyin.com/video/7000000000000000000"

        @staticmethod
        def route(_pattern, _handler) -> None:
            return None

        @staticmethod
        def on(_event, _handler) -> None:
            return None

        @staticmethod
        def set_default_timeout(_timeout) -> None:
            return None

        @staticmethod
        def goto(_url, **_kwargs) -> None:
            return None

    class Context:
        @staticmethod
        def new_page():
            return Page()

        def close(self) -> None:
            state.context_closed = True

    class Browser:
        @staticmethod
        def new_context(**kwargs):
            assert kwargs["service_workers"] == "block"
            return Context()

        def close(self) -> None:
            state.browser_closed = True

    class Chromium:
        @staticmethod
        def launch(**_kwargs):
            return Browser()

    class Factory:
        def __enter__(self):
            return SimpleNamespace(chromium=Chromium())

        def __exit__(self, *_args) -> None:
            return None

    with pytest.raises(DouyinBrowserError) as mismatch:
        _run_browser_extract(
            VIDEO_ID,
            timeout_seconds=2,
            playwright_factory=Factory,
        )

    assert mismatch.value.code == "content_mismatch"
    assert state.context_closed is True
    assert state.browser_closed is True


def _make_dom_runtime_factory(payload: dict, state, clock):
    class Page:
        url = f"https://www.douyin.com/video/{VIDEO_ID}"

        @staticmethod
        def route(_pattern, _handler) -> None:
            return None

        @staticmethod
        def on(_event, _handler) -> None:
            return None

        @staticmethod
        def set_default_timeout(_timeout) -> None:
            return None

        @staticmethod
        def goto(_url, **_kwargs) -> None:
            return None

        @staticmethod
        def evaluate(_expression):
            return dict(payload)

        @staticmethod
        def wait_for_timeout(timeout_ms) -> None:
            clock.now += float(timeout_ms) / 1000.0

    class Context:
        @staticmethod
        def new_page():
            return Page()

        def close(self) -> None:
            state.context_closed = True

    class Browser:
        @staticmethod
        def new_context(**kwargs):
            assert kwargs["accept_downloads"] is False
            assert kwargs["service_workers"] == "block"
            return Context()

        def close(self) -> None:
            state.browser_closed = True

    class Chromium:
        @staticmethod
        def launch(**_kwargs):
            return Browser()

    class Factory:
        def __enter__(self):
            return SimpleNamespace(chromium=Chromium())

        def __exit__(self, *_args) -> None:
            return None

    return Factory


def test_browser_runner_uses_exact_visible_dom_player_when_json_is_absent(
    monkeypatch,
) -> None:
    state = SimpleNamespace(context_closed=False, browser_closed=False)
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(douyin_browser_module.time, "monotonic", lambda: clock.now)
    factory = _make_dom_runtime_factory(
        {
            "page_video_id": VIDEO_ID,
            "video_url": "https://v26-web.douyinvod.com/video.mp4?token=secret",
            "title": "测试作品",
            "author": "测试作者",
            "duration_ms": 12_000,
        },
        state,
        clock,
    )

    result = _run_browser_extract(
        VIDEO_ID,
        timeout_seconds=3,
        playwright_factory=factory,
    )

    assert result["source"] == "browser_dom"
    assert result["video_id"] == VIDEO_ID
    assert state.context_closed is True
    assert state.browser_closed is True


def test_browser_runner_stops_on_verification_and_closes_runtime(monkeypatch) -> None:
    state = SimpleNamespace(context_closed=False, browser_closed=False)
    clock = SimpleNamespace(now=200.0)
    monkeypatch.setattr(douyin_browser_module.time, "monotonic", lambda: clock.now)
    factory = _make_dom_runtime_factory(
        {"verification_selector": True, "body_text": "请完成安全验证"},
        state,
        clock,
    )

    with pytest.raises(DouyinBrowserError) as blocked:
        _run_browser_extract(
            VIDEO_ID,
            timeout_seconds=2,
            playwright_factory=factory,
        )

    assert blocked.value.code == "verification_required"
    assert state.context_closed is True
    assert state.browser_closed is True


def test_browser_runner_times_out_without_media_and_closes_runtime(monkeypatch) -> None:
    state = SimpleNamespace(context_closed=False, browser_closed=False)
    clock = SimpleNamespace(now=300.0)
    monkeypatch.setattr(douyin_browser_module.time, "monotonic", lambda: clock.now)
    factory = _make_dom_runtime_factory({}, state, clock)

    with pytest.raises(DouyinBrowserError) as timeout:
        _run_browser_extract(
            VIDEO_ID,
            timeout_seconds=1,
            playwright_factory=factory,
        )

    assert timeout.value.code == "browser_timeout"
    assert state.context_closed is True
    assert state.browser_closed is True


def test_browser_semaphore_wait_is_included_in_total_timeout(monkeypatch) -> None:
    clock = SimpleNamespace(now=500.0)
    state = SimpleNamespace(released=False, acquire_timeout=None)
    captured: dict[str, float] = {}

    class Semaphore:
        @staticmethod
        def acquire(*, timeout: float) -> bool:
            state.acquire_timeout = timeout
            clock.now += 4.0
            return True

        @staticmethod
        def release() -> None:
            state.released = True

    def fake_run(_video_id: str, *, timeout_seconds: float, **_kwargs):
        captured["timeout_seconds"] = timeout_seconds
        return {"source": "budget-test"}

    monkeypatch.setattr(douyin_browser_module.time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(douyin_browser_module, "_BROWSER_SEMAPHORE", Semaphore())
    monkeypatch.setattr(douyin_browser_module, "_run_browser_extract", fake_run)

    result = douyin_browser_module.extract_douyin_with_browser(
        VIDEO_ID,
        timeout_seconds=8,
    )

    assert result == {"source": "budget-test"}
    assert state.acquire_timeout == pytest.approx(5.0)
    assert captured["timeout_seconds"] == pytest.approx(4.0)
    assert state.released is True
