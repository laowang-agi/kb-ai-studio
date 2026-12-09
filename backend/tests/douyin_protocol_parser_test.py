from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from parser import douyin_protocol as protocol_module
from parser.douyin_protocol import extract_douyin_with_protocol


VIDEO_ID = "7662698619041138036"


def _aweme_payload() -> dict:
    return {
        "aweme_id": VIDEO_ID,
        "desc": "协议解析测试作品",
        "author": {"nickname": "测试作者"},
        "duration": 12_345,
        "video": {
            "bit_rate": [
                {
                    "is_h265": 0,
                    "bit_rate": 1_800_000,
                    "play_addr": {
                        "width": 1080,
                        "height": 1920,
                        "url_list": [
                            "https://v26-web.douyinvod.com/video.mp4?token=secret"
                        ],
                    },
                }
            ],
            "cover": {
                "url_list": ["https://p3.douyinpic.com/cover.jpeg"]
            },
        },
    }


def test_register_ttwid_uses_anonymous_union_contract(monkeypatch) -> None:
    recorded = {}

    class Response:
        status_code = 200
        cookies = SimpleNamespace(
            jar=[SimpleNamespace(name="ttwid", value="1%7Canonymous-token-value")]
        )

    class Client:
        def __init__(self, **kwargs) -> None:
            recorded["client_kwargs"] = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        @staticmethod
        def post(url, *, headers, json):
            recorded["url"] = url
            recorded["headers"] = headers
            recorded["json"] = json
            return Response()

    monkeypatch.setattr(protocol_module.httpx, "Client", Client)

    result = protocol_module._register_anonymous_ttwid(  # noqa: SLF001
        time.monotonic() + 1
    )

    assert result is not None
    assert result.ttwid == "1%7Canonymous-token-value"
    assert recorded["url"] == (
        "https://ttwid.bytedance.com/ttwid/union/register/"
    )
    assert recorded["headers"] == {
        "Content-Type": "application/json",
        "User-Agent": protocol_module.USERAGENT,
    }
    assert recorded["json"] == {
        "region": "cn",
        "aid": 6383,
        "needFid": False,
        "service": "www.douyin.com",
        "migrate_info": {"ticket": "", "source": "node"},
        "cbUrlProtocol": "https",
        "union": True,
    }
    assert recorded["client_kwargs"]["follow_redirects"] is False


def test_protocol_detail_uses_only_ttwid_and_exact_work_id(monkeypatch) -> None:
    session = protocol_module._AnonymousProtocolSession(  # noqa: SLF001
        ttwid="1%7Canonymous-token-value",
        expires_at=time.monotonic() + 60,
    )
    monkeypatch.setattr(protocol_module, "_SESSION", session)
    recorded = {"get_count": 0}

    class Response:
        status_code = 200
        content = b"json"

        @staticmethod
        def json() -> dict:
            return {"status_code": 0, "aweme_detail": _aweme_payload()}

    class Client:
        def __init__(self, **kwargs) -> None:
            recorded["client_kwargs"] = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        @staticmethod
        def get(url, *, params, headers):
            recorded["get_count"] += 1
            recorded["url"] = url
            recorded["params"] = params
            recorded["headers"] = headers
            return Response()

    monkeypatch.setattr(protocol_module.httpx, "Client", Client)

    result = extract_douyin_with_protocol(VIDEO_ID, timeout_seconds=1.5)

    assert result is not None
    assert result["source"] == "protocol_json"
    assert result["video_id"] == VIDEO_ID
    assert result["video_url"].startswith("https://v26-web.douyinvod.com/")
    assert recorded["get_count"] == 1
    assert recorded["url"] == (
        "https://www.douyin.com/aweme/v1/web/aweme/detail/"
    )
    assert recorded["params"]["aweme_id"] == VIDEO_ID
    assert recorded["params"]["support_h265"] == "0"
    assert "msToken" not in recorded["params"]
    assert {
        key: value
        for key, value in recorded["params"].items()
        if key != "aweme_id"
    } == protocol_module._DETAIL_PARAMS  # noqa: SLF001
    assert recorded["headers"] == {
        "User-Agent": protocol_module.USERAGENT,
        "Origin": "https://www.douyin.com",
        "Referer": f"https://www.douyin.com/video/{VIDEO_ID}",
        "Cookie": "ttwid=1%7Canonymous-token-value",
    }


def test_protocol_empty_response_invalidates_session_without_retry(
    monkeypatch,
) -> None:
    session = protocol_module._AnonymousProtocolSession(  # noqa: SLF001
        ttwid="1%7Canonymous-token-value",
        expires_at=time.monotonic() + 60,
    )
    monkeypatch.setattr(protocol_module, "_SESSION", session)
    recorded = {"get_count": 0}

    class Response:
        status_code = 200
        content = b""

    class Client:
        def __init__(self, **_kwargs) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        @staticmethod
        def get(_url, *, params, headers):
            recorded["get_count"] += 1
            return Response()

    monkeypatch.setattr(protocol_module.httpx, "Client", Client)

    assert extract_douyin_with_protocol(VIDEO_ID, timeout_seconds=1.5) is None
    assert recorded["get_count"] == 1
    assert protocol_module._SESSION is None  # noqa: SLF001


def test_exact_filter_detail_returns_fixed_unavailable_and_keeps_session(
    monkeypatch,
) -> None:
    session = protocol_module._AnonymousProtocolSession(  # noqa: SLF001
        ttwid="1%7Canonymous-token-value",
        expires_at=time.monotonic() + 60,
        generation=41,
    )
    monkeypatch.setattr(protocol_module, "_SESSION", session)

    class Response:
        status_code = 200
        content = b"json"

        @staticmethod
        def json() -> dict:
            return {
                "status_code": 0,
                "aweme_detail": None,
                "filter_detail": {
                    "aweme_id": VIDEO_ID,
                    "detail_msg": "UPSTREAM_PRIVATE_DETAIL_DO_NOT_ECHO",
                },
            }

    class Client:
        def __init__(self, **_kwargs) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        @staticmethod
        def get(_url, *, params, headers):
            return Response()

    monkeypatch.setattr(protocol_module.httpx, "Client", Client)

    result = extract_douyin_with_protocol(VIDEO_ID, timeout_seconds=1.5)

    assert result == {
        "_error": "该抖音作品暂时无法访问，可能已删除、设为私密或限制分享",
        "_error_code": "content_unavailable",
    }
    assert "UPSTREAM_PRIVATE_DETAIL_DO_NOT_ECHO" not in str(result)
    assert protocol_module._SESSION is session  # noqa: SLF001
    assert session.has_usable_response is True


def test_filter_detail_must_be_top_level_and_match_the_target_id() -> None:
    matching = {
        "status_code": 0,
        "aweme_detail": None,
        "filter_detail": {"aweme_id": VIDEO_ID},
    }

    assert protocol_module.is_exact_content_unavailable(
        matching,
        VIDEO_ID,
    )
    assert not protocol_module.is_exact_content_unavailable(
        {
            **matching,
            "filter_detail": {"aweme_id": "7000000000000000000"},
        },
        VIDEO_ID,
    )
    assert not protocol_module.is_exact_content_unavailable(
        {
            "status_code": 0,
            "aweme_detail": None,
            "data": {"filter_detail": {"aweme_id": VIDEO_ID}},
        },
        VIDEO_ID,
    )
    assert not protocol_module.is_exact_content_unavailable(
        {**matching, "aweme_detail": _aweme_payload()},
        VIDEO_ID,
    )


def test_first_fresh_403_is_retained_and_second_403_evicts(monkeypatch) -> None:
    session = protocol_module._AnonymousProtocolSession(  # noqa: SLF001
        ttwid="1%7Canonymous-token-value",
        expires_at=time.monotonic() + 60,
        generation=42,
    )
    monkeypatch.setattr(protocol_module, "_SESSION", session)

    class Response:
        status_code = 403
        content = b"blocked"

    class Client:
        def __init__(self, **_kwargs) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        @staticmethod
        def get(_url, *, params, headers):
            return Response()

    monkeypatch.setattr(protocol_module.httpx, "Client", Client)

    assert extract_douyin_with_protocol(VIDEO_ID, timeout_seconds=1.5) is None
    assert protocol_module._SESSION is session  # noqa: SLF001
    assert session.initial_forbidden_retained is True

    assert extract_douyin_with_protocol(VIDEO_ID, timeout_seconds=1.5) is None
    assert protocol_module._SESSION is None  # noqa: SLF001


def test_403_after_a_usable_response_evicts_immediately(monkeypatch) -> None:
    session = protocol_module._AnonymousProtocolSession(  # noqa: SLF001
        ttwid="1%7Canonymous-token-value",
        expires_at=time.monotonic() + 60,
        generation=43,
        has_usable_response=True,
    )
    monkeypatch.setattr(protocol_module, "_SESSION", session)

    assert protocol_module._handle_forbidden(session) is False  # noqa: SLF001
    assert protocol_module._SESSION is None  # noqa: SLF001


def test_stale_generation_cannot_mutate_the_current_session(monkeypatch) -> None:
    stale = protocol_module._AnonymousProtocolSession(  # noqa: SLF001
        ttwid="1%7Cstale-anonymous-token",
        expires_at=time.monotonic() + 60,
        generation=50,
    )
    current = protocol_module._AnonymousProtocolSession(  # noqa: SLF001
        ttwid="1%7Ccurrent-anonymous-token",
        expires_at=time.monotonic() + 60,
        generation=51,
    )
    monkeypatch.setattr(protocol_module, "_SESSION", current)

    assert protocol_module._handle_forbidden(stale) is False  # noqa: SLF001
    protocol_module._mark_session_usable(stale)  # noqa: SLF001
    protocol_module._invalidate_session(stale)  # noqa: SLF001

    assert protocol_module._SESSION is current  # noqa: SLF001
    assert current.has_usable_response is False
    assert current.initial_forbidden_retained is False


def test_new_registration_advances_the_session_generation(monkeypatch) -> None:
    registered = protocol_module._AnonymousProtocolSession(  # noqa: SLF001
        ttwid="1%7Cnew-anonymous-token-value",
        expires_at=time.monotonic() + 60,
    )
    monkeypatch.setattr(protocol_module, "_SESSION", None)
    monkeypatch.setattr(protocol_module, "_SESSION_GENERATION", 100)
    monkeypatch.setattr(
        protocol_module,
        "_register_anonymous_ttwid",
        lambda _deadline: registered,
    )

    result = protocol_module._get_anonymous_session(  # noqa: SLF001
        time.monotonic() + 1
    )

    assert result is registered
    assert result.generation == 101
    assert protocol_module._SESSION_GENERATION == 101  # noqa: SLF001


def test_concurrent_fresh_403s_retain_once_then_evict(monkeypatch) -> None:
    session = protocol_module._AnonymousProtocolSession(  # noqa: SLF001
        ttwid="1%7Canonymous-token-value",
        expires_at=time.monotonic() + 60,
        generation=52,
    )
    monkeypatch.setattr(protocol_module, "_SESSION", session)

    with ThreadPoolExecutor(max_workers=2) as pool:
        retained = list(
            pool.map(
                lambda _index: protocol_module._handle_forbidden(  # noqa: SLF001
                    session
                ),
                range(2),
            )
        )

    assert sorted(retained) == [False, True]
    assert session.initial_forbidden_retained is True
    assert protocol_module._SESSION is None  # noqa: SLF001


def test_busy_protocol_gate_falls_back_without_invalidating_session(
    monkeypatch,
) -> None:
    session = protocol_module._AnonymousProtocolSession(  # noqa: SLF001
        ttwid="1%7Canonymous-token-value",
        expires_at=time.monotonic() + 60,
    )
    monkeypatch.setattr(protocol_module, "_SESSION", session)

    class BusyGate:
        @staticmethod
        def acquire(*, timeout):
            assert 0 < timeout <= 1.5
            return False

        @staticmethod
        def release() -> None:
            raise AssertionError("an unacquired gate must not be released")

    monkeypatch.setattr(protocol_module, "_DETAIL_SEMAPHORE", BusyGate())
    monkeypatch.setattr(
        protocol_module.httpx,
        "Client",
        lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("a busy protocol gate must not make a request")
        ),
    )

    assert extract_douyin_with_protocol(VIDEO_ID, timeout_seconds=1.5) is None
    assert protocol_module._SESSION is session  # noqa: SLF001


def test_protocol_budget_is_always_between_one_and_two_seconds() -> None:
    assert protocol_module._bounded_protocol_timeout(0.1) == 1.0  # noqa: SLF001
    assert protocol_module._bounded_protocol_timeout(1.7) == 1.7  # noqa: SLF001
    assert protocol_module._bounded_protocol_timeout(99) == 2.0  # noqa: SLF001
