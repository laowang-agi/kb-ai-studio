"""Audited one-time backfill for user-facing product release copy.

The immutable release records remain the internal audit truth.  This migration
only appends public-copy overrides and deliberately hides every historical
entry that is not explicitly curated below.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from app.core.local_db import get_connection, init_local_db
from app.services.release_service import _audit, normalize_release_display_version


BACKFILL_META_KEY = "product_release_public_copy_backfill_20260720_v1"
EXPECTED_ENTRY_COUNT = 83
OVERRIDE_REASON = "面向用户的公网更新动态文案回填；原始发布记录保持不变"


def _entry(
    section_title: str,
    section_type: str,
    title: str,
    detail: str,
) -> dict[str, str]:
    return {
        "public_section_title": section_title,
        "public_section_type": section_type,
        "public_title": title,
        "public_detail": detail,
    }


# Matching is intentionally strict: release date + displayed version + the
# complete ordered list of original entry titles must agree before any write.
# An expected title without a ``visible_entries`` item is hidden by default.
PUBLIC_COPY_MANIFEST: tuple[dict[str, Any], ...] = (
    {
        "release_date": "2026-07-20",
        "display_version": "kb-口播-1.5.4",
        "is_visible": True,
        "public_title": "更新动态展示优化",
        "public_summary": "更新动态内容已改为更简洁、面向用户的说明。",
        "expected_titles": ("统一更新日志版本名称格式",),
        "visible_entries": {
            "统一更新日志版本名称格式": _entry(
                "体验优化",
                "improvement",
                "更新动态展示更加清晰",
                "更新说明已统一为更简洁、易读的用户文案。",
            ),
        },
    },
    {
        "release_date": "2026-07-19",
        "display_version": "kb-口播-1.5.3",
        "is_visible": True,
        "public_title": "桌面端更新体验升级",
        "public_summary": "桌面端支持应用内更新，并加强更新文件安全校验。",
        "expected_titles": (
            "支持应用内自动更新",
            "更新包增加独立签名与完整性校验",
            "统一管理版本、更新日志与灰度发布",
            "旧版需要最后手动覆盖安装一次",
        ),
        "visible_entries": {
            "支持应用内自动更新": _entry(
                "功能更新",
                "feature",
                "桌面端支持自动更新",
                "桌面端可自动检查并下载新版本，用户确认后即可安装；长期未使用的旧版本也能直接升级到最新版。",
            ),
            "更新包增加独立签名与完整性校验": _entry(
                "安全更新",
                "security",
                "更新文件增加安全校验",
                "安装前会自动检查更新文件，文件损坏或被替换时将停止安装。",
            ),
            "旧版需要最后手动覆盖安装一次": _entry(
                "使用说明",
                "maintenance",
                "旧版升级说明",
                "1.5.1 用户需要手动覆盖安装 1.5.3 一次，此后即可在应用内完成更新。",
            ),
        },
    },
    {
        "release_date": "2026-07-19",
        "display_version": "kb-口播-1.5.1",
        "is_visible": False,
        "public_title": None,
        "public_summary": None,
        "expected_titles": (
            "线上版与桌面版共用更新日志",
            "老旧 PC 客户端可直接升级到最新版本",
            "后台统一管理发布、灰度与审计记录",
            "线上刷新与桌面更新分别按需执行",
            "桌面安装包启用签名发布闸门",
            "桌面安装包支持断点续传和长期缓存",
        ),
        "visible_entries": {},
    },
    {
        "release_date": "2026-07-18",
        "display_version": "kb-口播-1.5",
        "is_visible": True,
        "public_title": "自动任务与封面功能升级",
        "public_summary": "连续添加自动任务更加方便，多人同时制作也更稳定。",
        "expected_titles": (
            "创作页支持连续添加任务",
            "任务队列支持完整生命周期管理",
            "封面支持多个文字图层",
            "增加多用户公平调度",
            "优化并发生成资源调度",
        ),
        "visible_entries": {
            "创作页支持连续添加任务": _entry(
                "功能更新",
                "feature",
                "支持连续添加自动制作任务",
                "添加一条任务后可继续准备下一条，已添加的内容会自动完成后续制作。",
            ),
            "任务队列支持完整生命周期管理": _entry(
                "功能更新",
                "feature",
                "自动任务可随时管理",
                "支持暂停、继续、取消、失败重试和查看处理记录。",
            ),
            "封面支持多个文字图层": _entry(
                "功能更新",
                "feature",
                "封面支持多个文字内容",
                "可自由添加、编辑、排列，并分别设置每段文字的样式。",
            ),
            "增加多用户公平调度": _entry(
                "体验优化",
                "improvement",
                "多人、多任务制作更加稳定",
                "多位用户同时使用或连续添加多条任务时，生成过程更加稳定顺畅。",
            ),
        },
    },
    {
        "release_date": "2026-07-13",
        "display_version": "kb-口播-1.5",
        "is_visible": True,
        "public_title": "字幕与封面体验升级",
        "public_summary": "字幕显示、动画、编辑精度和封面生成速度得到提升。",
        "expected_titles": (
            "提升字幕时间轴准确性",
            "字幕与封面统一渲染效果",
            "丰富字幕样式和动画",
            "升级字幕与封面编辑交互",
            "加快封面字体加载",
        ),
        "visible_entries": {
            "提升字幕时间轴准确性": _entry(
                "体验优化",
                "improvement",
                "字幕与声音对齐更加准确",
                "改善停顿、换行和画中画场景下的字幕切分与显示时机。",
            ),
            "字幕与封面统一渲染效果": _entry(
                "体验优化",
                "improvement",
                "预览与最终成片效果保持一致",
                "编辑时看到的字幕和封面效果将更接近最终生成结果。",
            ),
            "丰富字幕样式和动画": _entry(
                "功能更新",
                "feature",
                "新增更多字幕样式和动画",
                "支持智能换行、描边、阴影、关键词效果及多种进出场动画。",
            ),
            "升级字幕与封面编辑交互": _entry(
                "体验优化",
                "improvement",
                "字幕和封面编辑更加精准",
                "优化拖拽、缩放、旋转、吸附和边界控制。",
            ),
            "加快封面字体加载": _entry(
                "性能优化",
                "performance",
                "封面生成速度提升",
                "使用大型字体制作封面时，首次生成和重复生成等待时间更短。",
            ),
        },
    },
    {
        "release_date": "2026-07-04",
        "display_version": "kb-口播-1.5",
        "is_visible": True,
        "public_title": "上传、安全与桌面端体验优化",
        "public_summary": "上传进度、内容安全提醒和桌面端发布体验得到提升。",
        "expected_titles": (
            "上传过程显示真实进度",
            "完善桌面安装与窗口适配",
            "增加图片和视频内容安全检测",
            "PC 桌面端支持本机发布",
        ),
        "visible_entries": {
            "上传过程显示真实进度": _entry(
                "体验优化",
                "improvement",
                "上传进度更加清晰",
                "上传视频、音频和素材时，可查看百分比、速度及预计剩余时间。",
            ),
            "完善桌面安装与窗口适配": _entry(
                "体验优化",
                "improvement",
                "桌面端使用体验优化",
                "改善应用启动、图标显示和不同屏幕尺寸下的窗口适配。",
            ),
            "增加图片和视频内容安全检测": _entry(
                "安全更新",
                "security",
                "增加内容安全提醒",
                "上传和发布前会主动检查疑似风险画面，帮助用户及时处理。",
            ),
            "PC 桌面端支持本机发布": _entry(
                "功能更新",
                "feature",
                "桌面端支持本机发布",
                "可通过本机浏览器完成账号授权和视频发布。",
            ),
        },
    },
    {
        "release_date": "2026-07-01",
        "display_version": "kb-口播-1.5",
        "is_visible": True,
        "public_title": "任务进度体验优化",
        "public_summary": "生成进度、失败原因和页面恢复后的任务状态更加清晰。",
        "expected_titles": (
            "增加任务实时执行详情",
            "刷新后继续跟踪后台任务",
            "优化长任务阶段提示",
        ),
        "visible_entries": {
            "增加任务实时执行详情": _entry(
                "体验优化",
                "improvement",
                "生成进度和失败原因更加清晰",
                "可以查看当前处理阶段，并在失败时获得明确说明。",
            ),
            "刷新后继续跟踪后台任务": _entry(
                "体验优化",
                "improvement",
                "刷新或短暂断网后继续显示进度",
                "页面恢复后会继续展示原任务状态，无需重新开始。",
            ),
            "优化长任务阶段提示": _entry(
                "体验优化",
                "improvement",
                "长时间生成任务的等待提示更准确",
                "处理过程中会展示更清晰的当前阶段和进度。",
            ),
        },
    },
    {
        "release_date": "2026-06-27",
        "display_version": "kb-口播-1.5",
        "is_visible": True,
        "public_title": "多人在线创作体验升级",
        "public_summary": "多人同时制作、离开页面后继续生成等体验得到完善。",
        "expected_titles": (
            "上线多用户服务端",
            "完善管理后台运营工具",
            "耗时操作统一进入后台任务队列",
            "增加分队列并发与任务优先级",
        ),
        "visible_entries": {
            "上线多用户服务端": _entry(
                "功能更新",
                "feature",
                "支持多人同时在线创作",
                "每位用户的项目、素材和任务相互独立，可同时进行制作。",
            ),
            "耗时操作统一进入后台任务队列": _entry(
                "体验优化",
                "improvement",
                "离开页面后生成仍会继续",
                "配音、口播、字幕和封面等任务不再依赖页面一直打开。",
            ),
            "增加分队列并发与任务优先级": _entry(
                "体验优化",
                "improvement",
                "多人同时操作更加顺畅",
                "多位用户同时创作时，页面操作和生成任务响应更加稳定。",
            ),
        },
    },
    {
        "release_date": "2026-06-17",
        "display_version": "kb-口播-1.5",
        "is_visible": True,
        "public_title": "配音能力升级",
        "public_summary": "增加参考音色克隆和更多语言配音能力。",
        "expected_titles": (
            "新增配音方案二",
            "支持全球多语种配音",
            "完善读音与语言设置",
        ),
        "visible_entries": {
            "新增配音方案二": _entry(
                "功能更新",
                "feature",
                "新增参考音色克隆",
                "可使用参考音频生成相近音色，为不同内容选择合适的配音方式。",
            ),
            "支持全球多语种配音": _entry(
                "功能更新",
                "feature",
                "支持更多语言配音",
                "可制作跨语言口播，并使用参考音色朗读不同语言内容。",
            ),
            "完善读音与语言设置": _entry(
                "体验优化",
                "improvement",
                "读音和语言设置更加易用",
                "优化多音字提示、语言排序和配音设置。",
            ),
        },
    },
    {
        "release_date": "2026-06-16",
        "display_version": "kb-口播-1.5",
        "is_visible": True,
        "public_title": "制作内容同步修复",
        "public_summary": "重新制作后，字幕、封面和发布内容会正确使用最新结果。",
        "expected_titles": (
            "重新制作后字幕不更新的问题",
            "封面标题未同步最新文案的问题",
            "发布页仍读取旧视频的问题",
            "替换封面模板图片后预览不刷新的问题",
        ),
        "visible_entries": {
            "重新制作后字幕不更新的问题": _entry(
                "问题修复",
                "bugfix",
                "重新制作后字幕会同步更新",
                "上游视频或标题变化后，字幕将使用本次最新内容重新生成。",
            ),
            "封面标题未同步最新文案的问题": _entry(
                "问题修复",
                "bugfix",
                "封面标题会同步最新文案",
                "标题变化后会提示重新生成封面，不再沿用上一版内容。",
            ),
            "发布页仍读取旧视频的问题": _entry(
                "问题修复",
                "bugfix",
                "重新制作后发布最新成片",
                "发布时会优先使用本次制作的最新视频。",
            ),
            "替换封面模板图片后预览不刷新的问题": _entry(
                "问题修复",
                "bugfix",
                "替换封面模板图片后立即更新预览",
                "上传新图片后，编辑预览和模板缩略图会同步刷新。",
            ),
        },
    },
    {
        "release_date": "2026-06-15",
        "display_version": "kb-口播-1.4",
        "is_visible": True,
        "public_title": "参考音色配音稳定性优化",
        "public_summary": "参考音色中文配音和配音方式切换更加稳定。",
        "expected_titles": (
            "TTS方案二误读系统提示的问题",
            "TTS方案二中文配音生成失败的问题",
            "切换TTS方案时旧模型占用显存的问题",
            "TTS方案二发布版音频生成失败的问题",
        ),
        "visible_entries": {
            "TTS方案二误读系统提示的问题": _entry(
                "问题修复",
                "bugfix",
                "修复配音开头出现额外朗读的问题",
                "参考音色配音现在只朗读用户填写的正文。",
            ),
            "TTS方案二中文配音生成失败的问题": _entry(
                "问题修复",
                "bugfix",
                "提升参考音色中文配音稳定性",
                "修复部分中文文案和使用环境下可能生成失败的问题。",
            ),
            "切换TTS方案时旧模型占用显存的问题": _entry(
                "体验优化",
                "improvement",
                "切换配音方式更加稳定",
                "在不同配音方式之间切换时，减少生成中断和异常。",
            ),
        },
    },
    {
        "release_date": "2026-06-14",
        "display_version": "kb-口播-1.3",
        "is_visible": True,
        "public_title": "画中画与封面问题修复",
        "public_summary": "画中画位置、二次制作和封面预览等问题已修复。",
        "expected_titles": (
            "画中画上中下位置不生效的问题",
            "二次制作时画中画沿用旧配置的问题",
            "保存封面模板时输入文字看不清的问题",
            "跳过封面后发布旧视频的问题",
        ),
        "visible_entries": {
            "画中画上中下位置不生效的问题": _entry(
                "问题修复",
                "bugfix",
                "画中画位置选择正确生效",
                "画中画选择上方、中间或下方后，会正确显示在对应位置。",
            ),
            "二次制作时画中画沿用旧配置的问题": _entry(
                "问题修复",
                "bugfix",
                "重新制作后不再沿用旧画中画设置",
                "生成新口播后，可以重新决定是否使用画中画及其位置。",
            ),
            "保存封面模板时输入文字看不清的问题": _entry(
                "问题修复",
                "bugfix",
                "保存封面模板时文字显示更清晰",
                "保存模板时，输入的文字和提示内容现在可以清晰显示。",
            ),
            "跳过封面后发布旧视频的问题": _entry(
                "问题修复",
                "bugfix",
                "跳过封面后正确发布最新视频",
                "跳过封面时，发布环节会使用本次制作的最新视频。",
            ),
        },
    },
    {
        "release_date": "2026-06-13",
        "display_version": "kb-口播-1.2",
        "is_visible": True,
        "public_title": "创作流程与生成稳定性优化",
        "public_summary": "任务进度、页面保护和多项生成结果状态更加准确。",
        "expected_titles": (
            "配音和口播生成等待体验",
            "刷新或关闭页面前的保护提醒",
            "页面数据加载速度",
            "后端启动稳定性",
            "导出与接口鉴权稳定性",
            "发布版字幕渲染失败的问题",
            "视频发布成功后任务误报失败的问题",
            "创作步骤完成状态显示不准的问题",
            "重新生成配音后仍使用旧口播视频的问题",
            "生成任务进度跟踪中断的问题",
        ),
        "visible_entries": {
            "配音和口播生成等待体验": _entry(
                "体验优化",
                "improvement",
                "生成进度更加清晰可靠",
                "显示当前处理阶段，短暂网络波动后也会继续跟踪任务。",
            ),
            "刷新或关闭页面前的保护提醒": _entry(
                "体验优化",
                "improvement",
                "刷新或关闭前增加保护提醒",
                "存在未保存内容或正在生成时，会先提示确认。",
            ),
            "页面数据加载速度": _entry(
                "性能优化",
                "performance",
                "页面数据加载更快",
                "项目内容和列表页面的打开速度得到提升。",
            ),
            "发布版字幕渲染失败的问题": _entry(
                "问题修复",
                "bugfix",
                "字幕生成更加稳定",
                "修复部分环境下字幕视频可能生成失败的问题。",
            ),
            "视频发布成功后任务误报失败的问题": _entry(
                "问题修复",
                "bugfix",
                "发布结果状态更加准确",
                "视频发布成功后会正确显示成功状态。",
            ),
            "创作步骤完成状态显示不准的问题": _entry(
                "问题修复",
                "bugfix",
                "创作步骤和生成结果状态更加准确",
                "步骤完成情况以实际结果为准，配音变化后会提示重新生成口播。",
            ),
        },
    },
    {
        "release_date": "2026-06-12",
        "display_version": "kb-口播-1.1",
        "is_visible": True,
        "public_title": "生成和预览性能优化",
        "public_summary": "连续生成任务和图片、视频预览更加稳定顺畅。",
        "expected_titles": (
            "GPU 推理任务排队稳定性",
            "图片和视频资源重复加载速度",
        ),
        "visible_entries": {
            "GPU 推理任务排队稳定性": _entry(
                "体验优化",
                "improvement",
                "多项生成任务同时进行更加稳定",
                "连续执行配音、口播和视频处理时，减少资源冲突造成的失败。",
            ),
            "图片和视频资源重复加载速度": _entry(
                "性能优化",
                "performance",
                "图片和视频预览加载更快",
                "已加载且未变化的内容无需重复下载。",
            ),
        },
    },
    {
        "release_date": "2026-06-11",
        "display_version": "kb-口播-1.0",
        "is_visible": True,
        "public_title": "创作流程与应用体验优化",
        "public_summary": "继续编辑、草稿保护、任务恢复和素材加载体验得到改善。",
        "expected_titles": (
            "从作品管理继续编辑打开错项目的问题",
            "刷新后创作步骤回到第一步的问题",
            "未创建项目时文案无法保存的问题",
            "页面切换后滚动位置不重置的问题",
            "生成任务短暂查询失败后中断跟踪的问题",
            "接口错误没有页面提示的问题",
            "发布版 TTS方案二音色克隆生成失败的问题",
            "模型设置保存后风格解析仍提示未配置 Key 的问题",
            "智能剪辑生成画中画或字幕时间轴失败的问题",
            "素材库视频列表加载速度",
            "后端连接检测频率",
            "创作资源列表重复请求",
            "图片缩略图首屏加载速度",
            "后端长任务处理稳定性",
            "数据库并发读写稳定性",
            "项目列表加载速度",
            "后端事件循环调度稳定性",
            "应用启动时黑色闪屏的问题",
            "发布版前端目录混用的问题",
            "旧前端入口下线",
            "前端旧代码和检查流程",
            "前端配置入口混淆的问题",
            "断网或内网环境图标显示问题",
            "前端安装包体积与安全扫描噪音",
        ),
        "visible_entries": {
            "从作品管理继续编辑打开错项目的问题": _entry(
                "问题修复",
                "bugfix",
                "继续编辑时正确打开所选作品",
                "从作品管理继续编辑时，会正确进入刚刚选择的作品。",
            ),
            "刷新后创作步骤回到第一步的问题": _entry(
                "问题修复",
                "bugfix",
                "创作进度和文案草稿保护更加完善",
                "刷新后会回到原来的创作步骤，创建项目前填写的文案也会得到保护。",
            ),
            "生成任务短暂查询失败后中断跟踪的问题": _entry(
                "问题修复",
                "bugfix",
                "任务异常提示与恢复更加可靠",
                "短暂网络异常后会继续跟踪生成任务，并显示清晰的错误提示。",
            ),
            "发布版 TTS方案二音色克隆生成失败的问题": _entry(
                "问题修复",
                "bugfix",
                "配音和智能剪辑生成更加稳定",
                "修复部分情况下参考音色配音、画中画或字幕时间处理失败的问题。",
            ),
            "素材库视频列表加载速度": _entry(
                "性能优化",
                "performance",
                "素材和作品列表加载更快",
                "优化素材、缩略图、创作资源和作品列表的加载速度。",
            ),
            "应用启动时黑色闪屏的问题": _entry(
                "体验优化",
                "improvement",
                "应用启动和弱网环境下显示更加稳定",
                "减少启动时的黑色闪屏，断网或内网环境下图标也能正常显示。",
            ),
        },
    },
)


class ReleasePublicCopyBackfillError(RuntimeError):
    """Raised when production history does not match the reviewed manifest."""


def _manifest_sha256() -> str:
    payload = json.dumps(
        PUBLIC_COPY_MANIFEST,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _load_marker(raw: str) -> dict[str, Any]:
    try:
        value = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ReleasePublicCopyBackfillError("public-copy marker is invalid") from exc
    if not isinstance(value, dict):
        raise ReleasePublicCopyBackfillError("public-copy marker is invalid")
    return value


def _release_key(date: str, display_version: str) -> tuple[str, str]:
    return (str(date or "")[:10], str(display_version or "").strip())


def _resolve_manifest(
    conn: Any,
    *,
    strict_history: bool,
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, version, display_version, release_date
        FROM product_releases
        WHERE status IN ('published', 'paused', 'replaced') AND withdrawn_at = ''
        """
    ).fetchall()
    expected_count = len(PUBLIC_COPY_MANIFEST)
    if strict_history and len(rows) != expected_count:
        raise ReleasePublicCopyBackfillError(
            f"released history count drifted: expected {expected_count}, got {len(rows)}"
        )

    actual: dict[tuple[str, str], Any] = {}
    for row in rows:
        display = normalize_release_display_version(row["version"], row["display_version"])
        key = _release_key(row["release_date"], display)
        if key in actual:
            raise ReleasePublicCopyBackfillError(f"duplicate released history key: {key!r}")
        actual[key] = row

    expected_keys = {
        _release_key(item["release_date"], item["display_version"])
        for item in PUBLIC_COPY_MANIFEST
    }
    actual_keys = set(actual)
    if strict_history and actual_keys != expected_keys:
        missing = sorted(expected_keys - set(actual))
        unexpected = sorted(set(actual) - expected_keys)
        raise ReleasePublicCopyBackfillError(
            f"released history identity drifted: missing={missing!r}, unexpected={unexpected!r}"
        )
    if not expected_keys.issubset(actual_keys):
        missing = sorted(expected_keys - actual_keys)
        raise ReleasePublicCopyBackfillError(
            f"applied release history is missing reviewed rows: {missing!r}"
        )

    resolved: list[dict[str, Any]] = []
    total_entries = 0
    for item in PUBLIC_COPY_MANIFEST:
        key = _release_key(item["release_date"], item["display_version"])
        row = actual[key]
        entry_rows = conn.execute(
            """
            SELECT id, title
            FROM product_release_entries
            WHERE release_id = ?
            ORDER BY section_order ASC, entry_order ASC, rowid ASC
            """,
            (row["id"],),
        ).fetchall()
        actual_titles = tuple(str(entry_row["title"] or "") for entry_row in entry_rows)
        expected_titles = tuple(item["expected_titles"])
        if actual_titles != expected_titles:
            raise ReleasePublicCopyBackfillError(
                f"release entries drifted for {key!r}: expected={expected_titles!r}, actual={actual_titles!r}"
            )
        if len(set(actual_titles)) != len(actual_titles):
            raise ReleasePublicCopyBackfillError(f"duplicate original entry title for {key!r}")
        unknown_visible = set(item["visible_entries"]) - set(expected_titles)
        if unknown_visible:
            raise ReleasePublicCopyBackfillError(
                f"curated entry is not in original history for {key!r}: {sorted(unknown_visible)!r}"
            )
        total_entries += len(entry_rows)
        resolved.append(
            {
                "manifest": item,
                "release_id": str(row["id"]),
                "entries": [dict(entry_row) for entry_row in entry_rows],
            }
        )

    if total_entries != EXPECTED_ENTRY_COUNT:
        raise ReleasePublicCopyBackfillError(
            f"released entry count drifted: expected {EXPECTED_ENTRY_COUNT}, got {total_entries}"
        )
    return resolved


def _release_override_id(release_id: str, digest: str) -> str:
    suffix = hashlib.sha256(f"{digest}:release:{release_id}".encode()).hexdigest()[:32]
    return f"release_public_copy_{suffix}"


def _entry_override_id(entry_id: str, digest: str) -> str:
    suffix = hashlib.sha256(f"{digest}:entry:{entry_id}".encode()).hexdigest()[:32]
    return f"release_entry_public_copy_{suffix}"


def _expected_entry_override(item: dict[str, Any], title: str) -> dict[str, Any]:
    public_copy = item["visible_entries"].get(title)
    if public_copy is None:
        return {
            "is_visible": 0,
            "public_section_title": None,
            "public_section_type": None,
            "public_title": None,
            "public_detail": None,
        }
    return {"is_visible": 1, **public_copy}


def _assert_override_row(row: Any, expected: dict[str, Any], *, label: str) -> None:
    if row is None:
        raise ReleasePublicCopyBackfillError(f"applied public-copy row is missing: {label}")
    for key, value in expected.items():
        if row[key] != value:
            raise ReleasePublicCopyBackfillError(
                f"applied public-copy row conflicts: {label}.{key}"
            )


def _assert_applied_rows(
    conn: Any,
    resolved: list[dict[str, Any]],
    *,
    digest: str,
    git_commit: str,
) -> None:
    for release in resolved:
        item = release["manifest"]
        release_id = release["release_id"]
        row = conn.execute(
            "SELECT * FROM product_release_public_overrides WHERE id = ?",
            (_release_override_id(release_id, digest),),
        ).fetchone()
        _assert_override_row(
            row,
            {
                "release_id": release_id,
                "is_visible": int(bool(item["is_visible"])),
                "public_title": item["public_title"],
                "public_summary": item["public_summary"],
                "reason": OVERRIDE_REASON,
                "actor_type": "migration",
            },
            label=f"release {release_id}",
        )
        for entry_row in release["entries"]:
            entry_id = str(entry_row["id"])
            expected = _expected_entry_override(item, str(entry_row["title"]))
            override = conn.execute(
                "SELECT * FROM product_release_entry_public_overrides WHERE id = ?",
                (_entry_override_id(entry_id, digest),),
            ).fetchone()
            _assert_override_row(
                override,
                {
                    "entry_id": entry_id,
                    **expected,
                    "reason": OVERRIDE_REASON,
                    "actor_type": "migration",
                },
                label=f"entry {entry_id}",
            )

        audits = conn.execute(
            """
            SELECT after_json, git_commit FROM desktop_release_audits
            WHERE release_id = ? AND action = 'public_changelog_copy_backfill'
            """,
            (release_id,),
        ).fetchall()
        matched = False
        for audit in audits:
            try:
                after = json.loads(str(audit["after_json"] or "{}"))
            except (TypeError, ValueError):
                continue
            if after.get("manifest_sha256") == digest and str(audit["git_commit"] or "") == git_commit:
                matched = True
                break
        if not matched:
            raise ReleasePublicCopyBackfillError(
                f"public-copy audit is missing for release {release_id}"
            )


def _assert_no_override_conflicts(conn: Any, resolved: list[dict[str, Any]]) -> None:
    release_ids = [release["release_id"] for release in resolved]
    entry_ids = [
        str(entry["id"])
        for release in resolved
        for entry in release["entries"]
    ]
    release_placeholders = ",".join("?" for _ in release_ids)
    entry_placeholders = ",".join("?" for _ in entry_ids)
    release_conflict = conn.execute(
        f"SELECT release_id FROM product_release_public_overrides WHERE release_id IN ({release_placeholders}) LIMIT 1",
        release_ids,
    ).fetchone()
    if release_conflict is not None:
        raise ReleasePublicCopyBackfillError(
            f"public release override already exists: {release_conflict['release_id']}"
        )
    entry_conflict = conn.execute(
        f"SELECT entry_id FROM product_release_entry_public_overrides WHERE entry_id IN ({entry_placeholders}) LIMIT 1",
        entry_ids,
    ).fetchone()
    if entry_conflict is not None:
        raise ReleasePublicCopyBackfillError(
            f"public entry override already exists: {entry_conflict['entry_id']}"
        )


def _plan_with_connection(conn: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    digest = _manifest_sha256()
    marker = conn.execute(
        "SELECT value FROM app_meta WHERE key = ?", (BACKFILL_META_KEY,)
    ).fetchone()
    if marker is not None:
        stored = _load_marker(str(marker["value"] or ""))
        if str(stored.get("manifest_sha256") or "") != digest:
            raise ReleasePublicCopyBackfillError("public-copy manifest hash changed")
    else:
        stored = None
    resolved = _resolve_manifest(conn, strict_history=marker is None)
    visible_entry_count = sum(
        len(release["manifest"]["visible_entries"]) for release in resolved
    )
    if marker is not None:
        assert stored is not None
        git_commit = str(stored.get("git_commit") or "")
        if not git_commit:
            raise ReleasePublicCopyBackfillError("public-copy marker has no git commit")
        _assert_applied_rows(
            conn,
            resolved,
            digest=digest,
            git_commit=git_commit,
        )
        return (
            {
                "status": "already_applied",
                "manifest_sha256": digest,
                "release_count": len(resolved),
                "entry_count": EXPECTED_ENTRY_COUNT,
                "visible_entry_count": visible_entry_count,
                "git_commit": git_commit,
            },
            resolved,
        )

    _assert_no_override_conflicts(conn, resolved)
    return (
        {
            "status": "ready",
            "manifest_sha256": digest,
            "release_count": len(resolved),
            "entry_count": EXPECTED_ENTRY_COUNT,
            "visible_entry_count": visible_entry_count,
            "hidden_entry_count": EXPECTED_ENTRY_COUNT - visible_entry_count,
            "dates": sorted({item["manifest"]["release_date"] for item in resolved}),
        },
        resolved,
    )


def plan_release_public_copy_backfill() -> dict[str, Any]:
    """Validate all source rows and return a dry-run plan without writing."""

    init_local_db()
    with get_connection() as conn:
        plan, _ = _plan_with_connection(conn)
        return plan


def apply_release_public_copy_backfill(
    *,
    git_commit: str,
    actor_name: str = "Codex",
) -> dict[str, Any]:
    """Append all reviewed overrides atomically and record per-release audits."""

    commit = str(git_commit or "").strip()
    if not commit:
        raise ReleasePublicCopyBackfillError("git_commit is required")
    name = str(actor_name or "Codex").strip() or "Codex"
    init_local_db()
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        plan, resolved = _plan_with_connection(conn)
        if plan["status"] == "already_applied":
            return plan

        digest = str(plan["manifest_sha256"])
        created_at = datetime.now(timezone.utc).isoformat()
        actor = {"actor_type": "migration", "actor_name": name}
        for release in resolved:
            item = release["manifest"]
            release_id = release["release_id"]
            conn.execute(
                """
                INSERT INTO product_release_public_overrides (
                    id, release_id, is_visible, public_title, public_summary,
                    reason, actor_type, actor_name, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'migration', ?, ?)
                """,
                (
                    _release_override_id(release_id, digest),
                    release_id,
                    int(bool(item["is_visible"])),
                    item["public_title"],
                    item["public_summary"],
                    OVERRIDE_REASON,
                    name,
                    created_at,
                ),
            )
            visible_for_release = 0
            for entry_row in release["entries"]:
                entry_id = str(entry_row["id"])
                expected = _expected_entry_override(item, str(entry_row["title"]))
                visible_for_release += int(expected["is_visible"])
                conn.execute(
                    """
                    INSERT INTO product_release_entry_public_overrides (
                        id, entry_id, is_visible, public_section_title,
                        public_section_type, public_title, public_detail,
                        reason, actor_type, actor_name, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'migration', ?, ?)
                    """,
                    (
                        _entry_override_id(entry_id, digest),
                        entry_id,
                        expected["is_visible"],
                        expected["public_section_title"],
                        expected["public_section_type"],
                        expected["public_title"],
                        expected["public_detail"],
                        OVERRIDE_REASON,
                        name,
                        created_at,
                    ),
                )

            _audit(
                conn,
                release_id=release_id,
                actor=actor,
                action="public_changelog_copy_backfill",
                reason=OVERRIDE_REASON,
                after={
                    "manifest_sha256": digest,
                    "display_version": item["display_version"],
                    "release_date": item["release_date"],
                    "entry_count": len(release["entries"]),
                    "visible_entry_count": visible_for_release,
                    "release_visible": bool(item["is_visible"]),
                },
                git_commit=commit,
            )

        marker_value = {
            "manifest_sha256": digest,
            "release_count": len(resolved),
            "entry_count": EXPECTED_ENTRY_COUNT,
            "visible_entry_count": int(plan["visible_entry_count"]),
            "git_commit": commit,
        }
        conn.execute(
            "INSERT INTO app_meta (key, value, updated_at) VALUES (?, ?, ?)",
            (
                BACKFILL_META_KEY,
                json.dumps(marker_value, ensure_ascii=False, sort_keys=True),
                created_at,
            ),
        )

    return {**plan, "status": "applied", "git_commit": commit}


assert len(PUBLIC_COPY_MANIFEST) == 15
assert sum(len(item["expected_titles"]) for item in PUBLIC_COPY_MANIFEST) == EXPECTED_ENTRY_COUNT
