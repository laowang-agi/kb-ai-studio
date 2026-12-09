from __future__ import annotations

import pytest

from social_upload.keyboard_shortcuts import get_select_all_shortcut


@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        ("darwin", "Meta+KeyA"),
        ("win32", "Control+KeyA"),
        ("win64", "Control+KeyA"),
        ("linux", "Control+KeyA"),
    ],
)
def test_select_all_shortcut_is_cross_platform(platform: str, expected: str) -> None:
    assert get_select_all_shortcut(platform) == expected


@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        ("darwin", "Meta+KeyA"),
        ("win32", "Control+KeyA"),
    ],
)
def test_select_all_shortcut_uses_runtime_platform_by_default(
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
    expected: str,
) -> None:
    monkeypatch.setattr("social_upload.keyboard_shortcuts.sys.platform", platform)

    assert get_select_all_shortcut() == expected
