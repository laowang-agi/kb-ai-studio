"""Compatibility parser for the historical Markdown changelog."""

from __future__ import annotations

import re


APP_VERSION_PREFIX = "kb-口播"
HIDDEN_SECTION_TITLES = {"前后端影响范围", "验证"}


def _section_type(title: str) -> str:
    if "BUG" in title or "修复" in title:
        return "bugfix"
    if "性能" in title or "稳定" in title:
        return "performance"
    if any(word in title for word in ("视觉", "用户", "流程", "体验", "优化")):
        return "improvement"
    if any(word in title for word in ("部署", "工程", "验证", "影响")):
        return "maintenance"
    return "other"


def _split_entry(text: str) -> dict[str, str]:
    normalized = text.strip()
    if "：" in normalized:
        title, detail = normalized.split("：", 1)
    elif ":" in normalized:
        title, detail = normalized.split(":", 1)
    else:
        title, detail = normalized, ""
    return {"title": title.strip(), "detail": detail.strip()}


def public_timeline_version(sequence_index: int) -> str:
    """Return the public changelog label for a zero-based chronological index.

    Public timeline labels intentionally stay separate from the internal product
    and desktop SemVer identities.  The oldest visible release starts at 1.0;
    every ten visible releases advance the major digit (1.9 -> 2.0).
    """

    normalized_index = max(int(sequence_index), 0)
    major = 1 + normalized_index // 10
    minor = normalized_index % 10
    return f"{APP_VERSION_PREFIX}-{major}.{minor}"


def _flush_entry(section: dict[str, object] | None, entry_lines: list[str]) -> None:
    if not section or not entry_lines:
        entry_lines.clear()
        return
    entry_text = " ".join(line.strip() for line in entry_lines if line.strip())
    if entry_text:
        entries = section.setdefault("entries", [])
        assert isinstance(entries, list)
        entries.append(_split_entry(entry_text))
    entry_lines.clear()


def parse_changelog(text: str) -> dict[str, object]:
    releases: list[dict[str, object]] = []
    current_release: dict[str, object] | None = None
    current_section: dict[str, object] | None = None
    entry_lines: list[str] = []

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        date_match = re.match(r"^##\s+(.+?)\s*$", line)
        section_match = re.match(r"^###\s+(.+?)\s*$", line)
        entry_match = re.match(r"^\d+\.\s+(.+?)\s*$", line)
        if date_match:
            _flush_entry(current_section, entry_lines)
            current_release = {"date": date_match.group(1).strip(), "sections": []}
            releases.append(current_release)
            current_section = None
            continue
        if section_match and current_release:
            _flush_entry(current_section, entry_lines)
            title = section_match.group(1).strip()
            if title in HIDDEN_SECTION_TITLES:
                current_section = None
                continue
            current_section = {"title": title, "type": _section_type(title), "entries": []}
            sections = current_release.setdefault("sections", [])
            assert isinstance(sections, list)
            sections.append(current_section)
            continue
        if entry_match and current_section:
            _flush_entry(current_section, entry_lines)
            entry_lines.append(entry_match.group(1))
            continue
        if line.strip() and entry_lines:
            entry_lines.append(line.strip())

    _flush_entry(current_section, entry_lines)
    release_count = len(releases)
    for index, release in enumerate(releases):
        release["version"] = public_timeline_version(release_count - index - 1)

    total_entries = 0
    section_counts: dict[str, int] = {}
    for release in releases:
        sections = release.get("sections", [])
        if not isinstance(sections, list):
            continue
        for section in sections:
            if not isinstance(section, dict):
                continue
            entries = section.get("entries", [])
            entry_count = len(entries) if isinstance(entries, list) else 0
            total_entries += entry_count
            section_type = str(section.get("type") or "other")
            section_counts[section_type] = section_counts.get(section_type, 0) + entry_count
    return {
        "version": str(releases[0]["version"]) if releases else public_timeline_version(0),
        "latest_date": str(releases[0]["date"]) if releases else "",
        "total_entries": total_entries,
        "section_counts": section_counts,
        "releases": releases,
    }
