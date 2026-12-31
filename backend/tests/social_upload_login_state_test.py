from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from social_upload import account_validator, login_handlers


class _CountLocator:
    def __init__(self, count: int) -> None:
        self._count = count

    async def count(self) -> int:
        return self._count


class _PositiveLocator:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.first = self
        self.error = error
        self.wait_calls: list[tuple[str, int]] = []

    async def wait_for(self, *, state: str, timeout: int) -> None:
        self.wait_calls.append((state, timeout))
        if self.error is not None:
            raise self.error


class _ProbePage:
    def __init__(
        self,
        current_url: str,
        *,
        negative_texts: set[str] | None = None,
        positive_error: Exception | None = None,
        goto_error: Exception | None = None,
    ) -> None:
        self.url = current_url
        self.negative_texts = negative_texts or set()
        self.positive = _PositiveLocator(error=positive_error)
        self.goto_error = goto_error
        self.goto_urls: list[str] = []
        self.locator_selectors: list[str] = []
        self.closed = False

    async def goto(self, url: str, **_kwargs) -> None:
        self.goto_urls.append(url)
        if self.goto_error is not None:
            raise self.goto_error

    async def wait_for_timeout(self, _timeout: int) -> None:
        return None

    def get_by_text(self, text: str, **_kwargs) -> _CountLocator:
        return _CountLocator(1 if text in self.negative_texts else 0)

    def locator(self, selector: str) -> _PositiveLocator:
        self.locator_selectors.append(selector)
        return self.positive

    async def close(self) -> None:
        self.closed = True


class _ProbeContext:
    def __init__(self, page: _ProbePage | None = None, *, error: Exception | None = None) -> None:
        self.page = page
        self.error = error

    async def new_page(self) -> _ProbePage:
        if self.error is not None:
            raise self.error
        assert self.page is not None
        return self.page


@pytest.mark.parametrize(
    ("platform_key", "host", "path_prefix", "positive_selector"),
    [
        ("douyin", "creator.douyin.com", "/creator-micro/content/post/video", "input[type='file']"),
        ("kuaishou", "cp.kuaishou.com", "/article/publish/video", "button[class^='_upload-btn']"),
        ("xhs", "creator.xiaohongshu.com", "/publish/publish", "input.upload-input"),
        ("tencent", "channels.weixin.qq.com", "/platform/post/create", ".post-upload-wrap .ant-upload-btn"),
    ],
)
def test_all_platforms_map_to_protected_publish_evidence(
    platform_key: str,
    host: str,
    path_prefix: str,
    positive_selector: str,
) -> None:
    probe = login_handlers.LOGIN_STATE_PROBES[platform_key]

    assert host in probe["hosts"]
    assert path_prefix in probe["path_prefixes"]
    assert any(positive_selector in selector for selector in probe["positive_selectors"])


@pytest.mark.parametrize("platform_key", ["douyin", "kuaishou", "xhs", "tencent"])
def test_protected_page_and_real_control_validate_for_each_platform(platform_key: str) -> None:
    probe = login_handlers.LOGIN_STATE_PROBES[platform_key]
    page = _ProbePage(probe["url"])

    result = asyncio.run(login_handlers.validate_login_candidate(_ProbeContext(page), platform_key))

    assert result is True
    assert page.goto_urls == [probe["url"]]
    assert page.positive.wait_calls == [(probe["positive_state"], 8000)]
    assert page.closed is True


@pytest.mark.parametrize("platform_key", ["douyin", "kuaishou", "xhs", "tencent"])
def test_login_page_url_change_is_not_authentication(platform_key: str) -> None:
    probe = login_handlers.LOGIN_STATE_PROBES[platform_key]
    host = next(iter(probe["hosts"]))
    page = _ProbePage(f"https://{host}/login?redirect=publish")

    result = asyncio.run(login_handlers.validate_login_candidate(_ProbeContext(page), platform_key))

    assert result is False
    assert page.positive.wait_calls == []
    assert page.closed is True


@pytest.mark.parametrize("platform_key", ["kuaishou", "tencent"])
def test_kuaishou_and_tencent_require_a_real_upload_control(platform_key: str) -> None:
    probe = login_handlers.LOGIN_STATE_PROBES[platform_key]
    page = _ProbePage(probe["url"], positive_error=TimeoutError("control missing"))

    result = asyncio.run(login_handlers.validate_login_candidate(_ProbeContext(page), platform_key))

    assert result is False
    assert page.positive.wait_calls == [("visible", 8000)]


def test_probe_exception_fails_closed() -> None:
    context = _ProbeContext(error=RuntimeError("browser unavailable"))

    assert asyncio.run(login_handlers.validate_login_candidate(context, "douyin")) is False
    assert asyncio.run(login_handlers.validate_login_candidate(context, "unknown")) is False


def test_second_real_candidate_is_required_after_false_navigation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcomes = iter((False, True))
    calls: list[str] = []

    async def validate(_context, platform_key: str) -> bool:
        calls.append(platform_key)
        return next(outcomes)

    monkeypatch.setattr(login_handlers, "validate_login_candidate", validate)

    async def scenario() -> tuple[bool, bool, bool]:
        event = asyncio.Event()
        event.set()
        first = await login_handlers._consume_login_candidate(event, object(), "douyin")
        cleared_after_first = not event.is_set()
        event.set()
        second = await login_handlers._consume_login_candidate(event, object(), "douyin")
        return first, second, cleared_after_first

    first, second, cleared_after_first = asyncio.run(scenario())

    assert first is False
    assert second is True
    assert cleared_after_first is True
    assert calls == ["douyin", "douyin"]


class _VisibilityItem:
    def __init__(self, visible: bool) -> None:
        self._visible = visible

    async def is_visible(self) -> bool:
        return self._visible


class _VisibilityListLocator:
    def __init__(self, visibilities: list[bool]) -> None:
        self._items = [_VisibilityItem(flag) for flag in visibilities]

    async def count(self) -> int:
        return len(self._items)

    def nth(self, index: int) -> _VisibilityItem:
        return self._items[index]


def test_hidden_negative_text_in_dom_does_not_reject_authenticated_page() -> None:
    probe = login_handlers.LOGIN_STATE_PROBES["douyin"]
    hidden_page = _ProbePage("https://creator.douyin.com/creator-micro/content/publish")
    hidden_page.get_by_text = lambda text, **_kw: (  # type: ignore[method-assign]
        _VisibilityListLocator([False, False]) if text == "安全验证" else _VisibilityListLocator([])
    )
    assert asyncio.run(login_handlers.validate_login_candidate(_ProbeContext(hidden_page), "douyin")) is True

    visible_page = _ProbePage("https://creator.douyin.com/creator-micro/content/publish")
    visible_page.get_by_text = lambda text, **_kw: (  # type: ignore[method-assign]
        _VisibilityListLocator([False, True]) if text == "安全验证" else _VisibilityListLocator([])
    )
    assert asyncio.run(login_handlers.validate_login_candidate(_ProbeContext(visible_page), "douyin")) is False


@pytest.mark.parametrize(
    ("validator", "platform_key"),
    [
        (account_validator.cookie_auth_douyin, "douyin"),
        (account_validator.cookie_auth_kuaishou, "kuaishou"),
        (account_validator.cookie_auth_xhs, "xhs"),
        (account_validator.cookie_auth_tencent, "tencent"),
    ],
)
def test_account_validators_share_the_platform_probe(
    monkeypatch: pytest.MonkeyPatch,
    validator,
    platform_key: str,
) -> None:
    calls: list[tuple[Path, str, bool]] = []

    async def shared(account_file, actual_platform: str, preview: bool = False) -> bool:
        calls.append((account_file, actual_platform, preview))
        return True

    monkeypatch.setattr(account_validator, "_validate_account_with_shared_probe", shared)
    account_file = Path("state.json")

    assert asyncio.run(validator(account_file, preview=True)) is True
    assert calls == [(account_file, platform_key, True)]
