import asyncio

from app.utils import douyin_link


def test_extracts_sec_user_id_from_direct_profile_url():
    token = "MS4wLjABAAAA-direct_profile_token"

    assert asyncio.run(
        douyin_link.extract_sec_user_id(f"https://www.douyin.com/user/{token}")
    ) == token


def test_resolves_author_from_pasted_video_share_text(monkeypatch):
    token = "MS4wLjABAAAA-video_author_token"
    share_text = (
        "0.02 复制打开抖音，看看【宫野剪辑日记的作品】 "
        "https://v.douyin.com/AbCdEfGh/"
    )

    async def fake_resolve_short_link(url: str) -> str:
        assert url == "https://v.douyin.com/AbCdEfGh/"
        return "https://www.douyin.com/video/7530000000000000000"

    async def fake_extract_content_author(url: str):
        assert url == "https://www.douyin.com/video/7530000000000000000"
        return token

    monkeypatch.setattr(douyin_link, "resolve_short_link", fake_resolve_short_link)
    monkeypatch.setattr(
        douyin_link,
        "extract_content_author_sec_user_id",
        fake_extract_content_author,
    )

    assert asyncio.run(douyin_link.extract_sec_user_id(share_text)) == token


def test_returns_none_when_share_text_contains_no_url():
    assert asyncio.run(
        douyin_link.extract_sec_user_id("0.02 复制打开抖音，看看这个作品")
    ) is None
