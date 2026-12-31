

"""

字幕生成模块

支持从时间戳生成 SRT 字幕、枚举项目字体并探测视频信息。

"""



import logging
import os

import subprocess

from pathlib import Path

from typing import List, Tuple, Optional, Dict, Any, Set
from urllib.parse import quote

from datetime import timedelta


logger = logging.getLogger(__name__)





class SubtitleGenerator:

    """字幕生成器，基于 SenseVoice 时间戳生成 SRT 字幕"""



    def __init__(self):

        """初始化字幕生成器"""

        pass



    FONT_EXTENSIONS = {'.ttf', '.otf', '.ttc'}
    DEFAULT_FALLBACK_FONT_FAMILY = "Alibaba PuHuiTi 3.0"
    CJK_COVERAGE_SAMPLE = "中文测试天地人物国家视频字幕模板预览生成"

    FONT_NAME_ALIASES = {
        "arial": "Arial",
        "Arial": "Arial",
        "msyh": "Microsoft YaHei",
        "msyhbd": "Microsoft YaHei",
        "msyhl": "Microsoft YaHei",
        "微软雅黑": "Microsoft YaHei",
        "微软雅黑 Light": "Microsoft YaHei",
        "Microsoft YaHei": "Microsoft YaHei",
        "Microsoft YaHei Bold": "Microsoft YaHei",
        "Microsoft YaHei Light": "Microsoft YaHei",
    }

    _FONT_CACHE_KEY: Optional[Tuple[Tuple[str, int, int], ...]] = None
    _FONT_CACHE_ENTRIES: List[dict] = []
    _FONT_CMAP_CACHE: Dict[Tuple[str, int, int], Set[int]] = {}



    @staticmethod

    def _get_project_font_dir() -> Path:

        return Path(__file__).parent.parent / "assets" / "font"



    @staticmethod

    def _iter_font_files(font_dirs: List[Path]):

        for font_dir in font_dirs:

            if not font_dir.exists():

                continue

            for font_file in font_dir.rglob("*"):

                if font_file.is_file() and font_file.suffix.lower() in SubtitleGenerator.FONT_EXTENSIONS:

                    yield font_file



    @staticmethod

    def _build_font_identifier(font_file: Path, source: str) -> str:

        return font_file.stem



    @staticmethod

    def _get_subtitle_fallback_font_family() -> str:

        value = str(os.getenv("SUBTITLE_FALLBACK_FONT_FAMILY") or "").strip()

        if value:

            return value

        try:

            from app.settings import settings

            configured = str(getattr(settings, "SUBTITLE_FALLBACK_FONT_FAMILY", "") or "").strip()

            if configured:

                return configured

        except Exception:

            pass

        return SubtitleGenerator.DEFAULT_FALLBACK_FONT_FAMILY



    @staticmethod

    def _read_font_name_record(tt, name_ids: Tuple[int, ...], preferred_langs: Optional[Tuple[int, ...]] = None) -> Optional[str]:

        preferred_langs = preferred_langs or (0x0000, 0x0409, 0x0804, 0x0404, 0x0C04)

        records: List[Tuple[int, int, str]] = []

        for record in tt["name"].names:

            if record.nameID not in name_ids:

                continue

            try:

                decoded = record.toUnicode().strip()

            except Exception:

                continue

            if decoded:

                records.append((record.nameID, record.langID, decoded))

        for name_id in name_ids:

            for lang_id in preferred_langs:

                for record_name_id, record_lang_id, decoded in records:

                    if record_name_id == name_id and record_lang_id == lang_id:

                        return decoded

            for record_name_id, _record_lang_id, decoded in records:

                if record_name_id == name_id:

                    return decoded

        return None



    @staticmethod

    def _font_display_name(font_file: Path, *candidates: Optional[str]) -> str:

        values = [str(value or "").strip() for value in candidates]

        values.append(font_file.stem)

        values = [value for value in values if value]

        for value in values:

            if any(

                0x3400 <= ord(char) <= 0x4DBF

                or 0x4E00 <= ord(char) <= 0x9FFF

                or 0xF900 <= ord(char) <= 0xFAFF

                for char in value

            ):

                return value

        return values[0] if values else font_file.stem



    @staticmethod

    def _extract_font_metadata(font_file: Path) -> dict:

        identifier = SubtitleGenerator._build_font_identifier(font_file, "project")
        family = font_file.stem
        subfamily = "Regular"
        full_name = font_file.stem
        localized_family = None
        localized_full_name = None
        weight = 400
        style = "normal"
        tt = None

        try:
            from fontTools.ttLib import TTFont

            tt = TTFont(str(font_file), fontNumber=0) if font_file.suffix.lower() == ".ttc" else TTFont(str(font_file))
            family = SubtitleGenerator._read_font_name_record(tt, (16, 1)) or family
            localized_family = SubtitleGenerator._read_font_name_record(
                tt,
                (16, 1),
                (0x0804, 0x0404, 0x0C04, 0x0000, 0x0409),
            )
            subfamily = SubtitleGenerator._read_font_name_record(tt, (17, 2)) or subfamily
            full_name = SubtitleGenerator._read_font_name_record(tt, (4,)) or full_name
            localized_full_name = SubtitleGenerator._read_font_name_record(
                tt,
                (4,),
                (0x0804, 0x0404, 0x0C04, 0x0000, 0x0409),
            )
            if "OS/2" in tt:
                weight = int(getattr(tt["OS/2"], "usWeightClass", weight) or weight)
            head = tt["head"] if "head" in tt else None
            mac_style = int(getattr(head, "macStyle", 0) or 0)
            if mac_style & 0x02 or "italic" in subfamily.casefold() or "oblique" in subfamily.casefold():
                style = "italic"
        except Exception as exc:
            logger.warning("Failed to read font metadata for %s: %s", font_file, exc)
        finally:
            if tt is not None:
                try:
                    tt.close()
                except Exception:
                    pass

        if identifier.startswith("AlibabaPuHuiTi-3-") or family.startswith("Alibaba PuHuiTi 3.0"):
            family = "Alibaba PuHuiTi 3.0"
        elif identifier in {"msyh", "msyhbd", "msyhl"} or family.startswith("Microsoft YaHei") or family.startswith("微软雅黑"):
            family = "Microsoft YaHei"

        display_name = SubtitleGenerator._font_display_name(
            font_file,
            localized_full_name,
            localized_family,
            full_name,
            family,
        )

        return {
            "id": identifier,
            "family": family.strip() or font_file.stem,
            "display_name": display_name,
            "subfamily": subfamily,
            "full_name": full_name,
            "weight": weight,
            "style": style,
        }



    @staticmethod

    def _parse_font_identifier(font_name: str) -> Tuple[Optional[str], str]:

        if font_name.startswith("project::"):

            return "project", font_name[len("project::"):]

        if "::" in font_name:

            _, _, raw_name = font_name.partition("::")

            return None, raw_name

        return None, font_name



    @staticmethod

    def _get_font_cache_key() -> Tuple[Tuple[str, int, int], ...]:

        font_dir = SubtitleGenerator._get_project_font_dir()

        if not font_dir.exists():

            return tuple()



        key_parts: List[Tuple[str, int, int]] = []

        for font_file in SubtitleGenerator._iter_font_files([font_dir]):

            try:

                stat = font_file.stat()

            except OSError:

                continue

            key_parts.append((str(font_file.relative_to(font_dir)).casefold(), int(stat.st_mtime_ns), int(stat.st_size)))



        return tuple(sorted(key_parts))



    @staticmethod

    def resolve_font_entry(font_name: str) -> Optional[dict]:

        raw_value = str(font_name or "").strip()

        if not raw_value:

            return None



        alias_value = SubtitleGenerator.FONT_NAME_ALIASES.get(raw_value, raw_value)

        preferred_source, parsed_name = SubtitleGenerator._parse_font_identifier(alias_value)

        candidates = [alias_value]

        if raw_value not in candidates:

            candidates.append(raw_value)

        if parsed_name and parsed_name not in candidates:

            candidates.append(parsed_name)



        normalized_candidates = {candidate.casefold() for candidate in candidates}

        for entry in SubtitleGenerator.get_available_fonts():

            source = entry.get("source")

            if preferred_source and source != preferred_source:

                continue

            file_name = str(entry.get("file_name") or "")

            display_name = str(entry.get("display_name") or "")
            family = str(entry.get("family") or "")

            entry_values = [file_name, display_name, family]

            for file_info in entry.get("files") or []:

                if isinstance(file_info, dict):

                    entry_values.append(str(file_info.get("id") or ""))

                    entry_values.append(str(file_info.get("display_name") or ""))

            if any(value in candidates for value in entry_values):

                return entry

            if any(value.casefold() in normalized_candidates for value in entry_values if value):

                return entry



        return None



    @staticmethod

    def _extract_font_display_name(font_file: Path) -> str:

        return str(SubtitleGenerator._extract_font_metadata(font_file).get("display_name") or font_file.stem)



    @staticmethod

    def resolve_font_path(font_name: str) -> Optional[Path]:
        direct_file = SubtitleGenerator.resolve_font_file_path(font_name)

        if direct_file:

            return direct_file

        font_entry = SubtitleGenerator.resolve_font_entry(font_name)

        if font_entry:

            files = [

                item for item in (font_entry.get("files") or [])

                if isinstance(item, dict) and str(item.get("id") or "").strip()

            ]

            if files:

                preferred = sorted(

                    files,

                    key=lambda item: (

                        abs(int(item.get("weight") or 400) - 400),

                        str(item.get("id") or "").casefold(),

                    ),

                )[0]

                return SubtitleGenerator.resolve_font_file_path(str(preferred.get("id") or ""))

        normalized_font_name = str(font_entry.get("file_name") if font_entry else font_name or "").strip()

        _, raw_name = SubtitleGenerator._parse_font_identifier(normalized_font_name)

        font_dir = SubtitleGenerator._get_project_font_dir()

        if not font_dir.exists():

            return None



        # 兼容旧值，例如直接存了 display name 或带扩展名的场景

        candidates = [raw_name]

        raw_path = Path(raw_name)

        if raw_path.suffix.lower() in SubtitleGenerator.FONT_EXTENSIONS:

            candidates.append(raw_path.stem)



        for candidate in candidates:

            for ext in ['.ttf', '.otf', '.ttc', '.TTF', '.OTF', '.TTC']:

                font_file = font_dir / f"{candidate}{ext}"

                if font_file.exists():

                    return font_file.resolve()

            for font_file in font_dir.rglob(f"{candidate}.*"):

                if font_file.is_file() and font_file.suffix.lower() in SubtitleGenerator.FONT_EXTENSIONS:

                    return font_file.resolve()



        return None



    @staticmethod

    def resolve_font_display_name(font_name: str) -> str:

        font_entry = SubtitleGenerator.resolve_font_entry(font_name)

        if font_entry:

            return str(font_entry.get("family") or font_entry.get("display_name") or font_name)

        return str(font_name or "")



    @staticmethod

    def resolve_font_file_path(font_id: str) -> Optional[Path]:

        raw_value = str(font_id or "").strip()

        if not raw_value:

            return None

        _, raw_name = SubtitleGenerator._parse_font_identifier(raw_value)

        raw_name = Path(raw_name).stem if Path(raw_name).suffix.lower() in SubtitleGenerator.FONT_EXTENSIONS else raw_name

        font_dir = SubtitleGenerator._get_project_font_dir()

        if not font_dir.exists():

            return None

        for font_file in SubtitleGenerator._iter_font_files([font_dir]):

            identifier = SubtitleGenerator._build_font_identifier(font_file, "project")

            if identifier.casefold() == raw_name.casefold():

                return font_file.resolve()

        normalized_display_name = raw_name.casefold()

        for entry in SubtitleGenerator.get_available_fonts():

            for file_info in entry.get("files") or []:

                if not isinstance(file_info, dict):

                    continue

                if str(file_info.get("display_name") or "").casefold() != normalized_display_name:

                    continue

                identifier = str(file_info.get("id") or "").strip()

                if identifier and identifier.casefold() != normalized_display_name:

                    return SubtitleGenerator.resolve_font_file_path(identifier)

        return None



    @staticmethod

    def get_font_file_response_entry(font_id: str) -> Optional[dict]:

        path = SubtitleGenerator.resolve_font_file_path(font_id)

        if not path:

            return None

        requested_id = Path(str(font_id or "")).stem if Path(str(font_id or "")).suffix.lower() in SubtitleGenerator.FONT_EXTENSIONS else str(font_id or "").strip()

        normalized_requested_id = requested_id.casefold()

        for entry in SubtitleGenerator.get_available_fonts():

            for file_info in entry.get("files") or []:

                if not isinstance(file_info, dict):

                    continue

                if normalized_requested_id not in {
                    str(file_info.get("id") or "").casefold(),
                    str(file_info.get("display_name") or "").casefold(),
                }:
                    continue

                return {
                    **file_info,
                    "path": path,
                    "family": entry.get("family") or entry.get("display_name") or "",
                }

        return None



    @staticmethod

    def _required_text_codepoints(text: str) -> Set[int]:

        codepoints: Set[int] = set()

        for ch in str(text or ""):

            cp = ord(ch)

            if cp <= 0x7F or ch.isspace():

                continue

            if 0xFE00 <= cp <= 0xFE0F:

                continue

            codepoints.add(cp)

        return codepoints



    @staticmethod

    def _get_font_cmap(font_file: Path) -> Set[int]:

        try:

            stat = font_file.stat()

            cache_key = (str(font_file.resolve()), int(stat.st_mtime_ns), int(stat.st_size))

        except OSError:

            return set()

        cached = SubtitleGenerator._FONT_CMAP_CACHE.get(cache_key)

        if cached is not None:

            return cached

        codepoints: Set[int] = set()

        try:

            from fontTools.ttLib import TTFont



            tt = TTFont(str(font_file), fontNumber=0) if font_file.suffix.lower() == '.ttc' else TTFont(str(font_file))

            cmap = tt.getBestCmap() or {}

            codepoints = set(int(cp) for cp in cmap.keys())

            tt.close()

        except Exception:

            codepoints = set()

        SubtitleGenerator._FONT_CMAP_CACHE[cache_key] = codepoints

        return codepoints



    @staticmethod

    def font_supports_text(font_file: Path, text: str) -> bool:

        required = SubtitleGenerator._required_text_codepoints(text)

        if not required:

            return True

        cmap = SubtitleGenerator._get_font_cmap(font_file)

        return bool(cmap) and required.issubset(cmap)



    @staticmethod

    def _font_entry_supports_text(entry: Optional[dict], text: str) -> bool:

        if not entry:

            return not SubtitleGenerator._required_text_codepoints(text)

        files = entry.get("files") or []

        for file_info in files:

            if not isinstance(file_info, dict):

                continue

            path = SubtitleGenerator.resolve_font_file_path(str(file_info.get("id") or ""))

            if path and SubtitleGenerator.font_supports_text(path, text):

                return True

        return not SubtitleGenerator._required_text_codepoints(text)



    @staticmethod

    def resolve_effective_family(requested_family: str, text: str) -> Tuple[str, bool]:

        fallback_family = SubtitleGenerator._get_subtitle_fallback_font_family()
        requested_value = str(requested_family or "").strip() or fallback_family
        requested_entry = SubtitleGenerator.resolve_font_entry(requested_value)
        requested_file = SubtitleGenerator.resolve_font_file_path(requested_value)
        requested_supports_text = SubtitleGenerator._font_entry_supports_text(requested_entry, text)

        if requested_file:
            requested_supports_text = SubtitleGenerator.font_supports_text(requested_file, text)
            requested_resolved = str(
                SubtitleGenerator._extract_font_metadata(requested_file).get("family")
                or (requested_entry or {}).get("family")
                or requested_value
            )
        else:
            requested_resolved = str(
                (requested_entry or {}).get("family")
                or (requested_entry or {}).get("display_name")
                or requested_value
            )

        if requested_supports_text:
            return requested_resolved, False

        fallback_entry = SubtitleGenerator.resolve_font_entry(fallback_family)
        fallback_resolved = str(
            (fallback_entry or {}).get("family")
            or (fallback_entry or {}).get("display_name")
            or fallback_family
        )
        return fallback_resolved, fallback_resolved.casefold() != requested_resolved.casefold()



    @staticmethod

    def _is_cjk_text(text: str) -> bool:

        """检测文本是否以中日韩字符为主"""

        cjk_count = 0

        latin_count = 0

        for ch in text:

            cp = ord(ch)

            if (0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF or

                0xF900 <= cp <= 0xFAFF or 0x3000 <= cp <= 0x303F or

                0xFF00 <= cp <= 0xFFEF):

                cjk_count += 1

            elif cp < 0x80 and ch.isalpha():

                latin_count += 1

        return cjk_count >= latin_count



    @staticmethod

    def _adapt_max_chars(text: str, max_chars: int) -> int:

        """根据文本语言自动调整 max_chars（中文保持原值，英文按视觉等宽放大）"""

        if SubtitleGenerator._is_cjk_text(text):

            return max_chars

        # 英文字符视觉宽度约为中文的 0.55 倍，等宽换算: max_chars / 0.55 ≈ 1.8x

        return int(max_chars * 1.8)



    @staticmethod

    def get_available_fonts() -> List[dict]:

        """Return project fonts grouped by the browser CSS family rendered by HyperFrames."""

        cache_key = SubtitleGenerator._get_font_cache_key()
        if SubtitleGenerator._FONT_CACHE_KEY == cache_key and SubtitleGenerator._FONT_CACHE_ENTRIES:
            return [dict(entry) for entry in SubtitleGenerator._FONT_CACHE_ENTRIES]

        grouped: Dict[str, dict] = {}
        seen: set[str] = set()
        font_dir = SubtitleGenerator._get_project_font_dir()

        if font_dir.exists():
            for font_file in SubtitleGenerator._iter_font_files([font_dir]):
                identifier = SubtitleGenerator._build_font_identifier(font_file, "project")
                if identifier in seen:
                    continue
                seen.add(identifier)
                metadata = SubtitleGenerator._extract_font_metadata(font_file)
                family = str(metadata.get("family") or font_file.stem).strip() or font_file.stem
                group_key = family.casefold()
                if group_key not in grouped:
                    grouped[group_key] = {
                        "display_name": family,
                        "file_name": family,
                        "family": family,
                        "source": "project",
                        "supports_cjk": False,
                        "files": [],
                        "_paths": [],
                    }
                grouped[group_key]["files"].append({
                    "id": identifier,
                    "display_name": str(metadata.get("display_name") or identifier),
                    "weight": int(metadata.get("weight") or 400),
                    "style": str(metadata.get("style") or "normal"),
                    "url": f"/subtitle/fonts/{quote(identifier, safe='')}/file",
                })
                grouped[group_key]["_paths"].append(font_file.resolve())

        result: List[dict] = []
        for entry in grouped.values():
            entry["files"] = sorted(
                entry["files"],
                key=lambda item: (int(item.get("weight") or 400), str(item.get("id") or "").casefold()),
            )
            entry["supports_cjk"] = any(
                SubtitleGenerator.font_supports_text(path, SubtitleGenerator.CJK_COVERAGE_SAMPLE)
                for path in entry.get("_paths") or []
            )
            entry.pop("_paths", None)
            result.append(entry)

        result = sorted(result, key=lambda item: str(item["display_name"]).casefold())
        SubtitleGenerator._FONT_CACHE_KEY = cache_key
        SubtitleGenerator._FONT_CACHE_ENTRIES = [dict(entry) for entry in result]
        return [dict(entry) for entry in result]



    @staticmethod

    def find_font_file(font_name) -> Optional[str]:

        """

        在项目字体目录与系统字体目录中查找字体文件

        

        Args:

            font_name: 字体文件名（不含扩展名，直接使用下拉菜单中的字体名）

            

        Returns:

            字体文件的完整路径，如果未找到则返回 None

        """

        font_file = SubtitleGenerator.resolve_font_path(font_name)

        if font_file:

            print(f"[+] 找到字体文件: {font_file}")

            return str(font_file)



        print(f"[警告] 未找到字体文件 {font_name}，将使用系统字体")

        return None



    @staticmethod

    def format_srt_time(seconds: float) -> str:

        """

        将秒数转换为 SRT 时间格式

        

        Args:

            seconds: 秒数（支持小数）

            

        Returns:

            SRT 时间格式字符串，如 "00:00:01,500"

        """

        td = timedelta(seconds=seconds)

        hours = int(td.total_seconds() // 3600)

        minutes = int((td.total_seconds() % 3600) // 60)

        secs = int(td.total_seconds() % 60)

        millis = int((td.total_seconds() % 1) * 1000)

        return str(f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}")



    @staticmethod

    def merge_tokens_to_sentences(

        timestamp_data: List[List],

        max_chars: int = 20,

        max_duration: float = 3.0

    ) -> List[Tuple[str, float, float]]:

        """

        将字级时间戳合并为句子级字幕

        

        Args:

            timestamp_data: 原始时间戳数据 [[token, start, end], ...]

                           时间单位为毫秒（ms）

            max_chars: 每行最大字符数

            max_duration: 每行最大时长（秒）

            

        Returns:

            句子级时间戳列表 [(text, start, end), ...]

            时间单位为秒（s）

        """

        if not timestamp_data:

            return []

        

        # 验证时间戳格式

        if len(timestamp_data) > 0:

            first_item = timestamp_data[0]

            if not isinstance(first_item, (list, tuple)) or len(first_item) != 3:

                raise ValueError(

                    f"时间戳格式错误！期望 [[token, start, end], ...]，实际: {first_item}\n"

                    f"可能原因：\n"

                    f"1. 音频内容为空或只有标点符号\n"

                    f"2. 语音识别失败\n"

                    f"3. SenseVoice 模型版本不匹配"

                )

        

        # 根据文本语言自动调整 max_chars（中文保持原值，英文放大）

        all_text = ''.join(token for token, _, _ in timestamp_data if token.strip())

        max_chars = SubtitleGenerator._adapt_max_chars(all_text, max_chars)



        # 将毫秒转换为秒（SenseVoice 返回的时间戳单位是毫秒）

        max_duration_ms = max_duration * 1000



        sentences = []

        current_text = ""

        current_start = None

        current_end = None



        for token, start, end in timestamp_data:

            # 跳过空白字符

            if not token.strip():

                continue

            

            # 初始化第一个句子

            if current_start is None:

                current_start = start

                current_text = token

                current_end = end

                continue

            

            # 检查是否需要断句

            should_break = False

            

            # 条件1：遇到句子结束标点

            if token in ["，", "。", "！", "？", "、", "；", ".", "!", "?", ";"]:

                current_text += token

                current_end = end

                should_break = True

            

            # 条件2：超过最大字符数

            elif len(current_text) + len(token) > max_chars:

                should_break = True

            

            # 条件3：超过最大时长（注意时间单位是毫秒）

            elif (end - current_start) > max_duration_ms:

                should_break = True

            

            # 断句

            if should_break:

                if current_text.strip():

                    sentences.append((current_text.strip(), current_start, current_end))

                current_text = token if token not in ["，", "。", "！", "？", "、", "；", ".", "!", "?", ";"] else ""

                current_start = start if token not in ["，", "。", "！", "？", "、", "；", ".", "!", "?", ";"] else end

                current_end = end

            else:

                current_text += token

                current_end = end

        

        # 添加最后一句

        if current_text.strip():

            sentences.append((current_text.strip(), current_start, current_end))

        

        # 将时间戳从毫秒转换为秒

        sentences = [(text, start / 1000.0, end / 1000.0) for text, start, end in sentences]

        

        # 验证结果：确保至少有一个有效句子

        import re

        

        if not sentences or len(sentences) == 0:

            # 检查是否所有token都是标点符号

            all_tokens = [token for token, _, _ in timestamp_data]

            text_without_punctuation = ''.join([

                re.sub(r'[^\w\s]', '', token, flags=re.UNICODE) 

                for token in all_tokens

            ])

            

            if not text_without_punctuation.strip():

                raise ValueError(

                    f"音频内容只有标点符号，无法生成字幕！\n"

                    f"识别到的内容：{''.join(all_tokens)}\n"

                    f"可能原因：\n"

                    f"1. 音频没有实际语音内容\n"

                    f"2. 语音识别质量差\n"

                    f"3. 音频文件损坏或格式不对"

                )

            else:

                raise ValueError(

                    f"无法从时间戳数据生成有效句子！\n"

                    f"数据项数：{len(timestamp_data)}\n"

                    f"请检查时间戳数据格式"

                )

        

        # 检查生成的句子是否只包含标点符号

        all_sentence_text = ''.join([text for text, _, _ in sentences])

        text_without_punctuation = re.sub(r'[^\w\s]', '', all_sentence_text, flags=re.UNICODE)

        

        if not text_without_punctuation.strip():

            all_tokens = [token for token, _, _ in timestamp_data]

            raise ValueError(

                f"音频内容只有标点符号，无法生成字幕！\n"

                f"识别到的内容：{''.join(all_tokens)}\n"

                f"可能原因：\n"

                f"1. 音频没有实际语音内容\n"

                f"2. 语音识别质量差\n"

                f"3. 音频文件损坏或格式不对"

            )

        

        return sentences



    @staticmethod

    def split_long_sentence(text: str, start_sec: float, end_sec: float, max_chars: int = 30) -> List[Tuple[str, float, float]]:

        """

        将超长句子按标点符号和字数切分成多条字幕



        Args:

            text: 要切分的文本

            start_sec: 起始时间（秒）

            end_sec: 结束时间（秒）

            max_chars: 每条字幕最大字符数（以中文为基准，英文自动放大）



        Returns:

            切分后的字幕列表 [(text, start, end), ...]

        """

        # 根据文本语言自动调整 max_chars

        max_chars = SubtitleGenerator._adapt_max_chars(text, max_chars)



        # 按标点符号切分（优先）

        import re

        # 中文和英文标点符号

        delimiters = r'[，。！？；、,\.!\?;]'

        parts = re.split(f'({delimiters})', text)



        # 重新组合（保留标点）

        chunks = []

        current_chunk = ""

        for i, part in enumerate(parts):

            if not part:

                continue

            if re.match(delimiters, part):

                current_chunk += part

                chunks.append(current_chunk)

                current_chunk = ""

            else:

                current_chunk += part



        if current_chunk:

            chunks.append(current_chunk)



        # 如果没有标点符号且不超长，直接返回

        if (not chunks or len(chunks) == 1) and len(text) <= max_chars:

            return [(text, start_sec, end_sec)]



        # 如果没有标点符号但超长，按字数切分

        if not chunks or len(chunks) == 1:

            raw = chunks[0] if chunks else text

            # 检测是否含空格（英文/拉丁文），英文必须在空格处断开不能劈单词

            if ' ' in raw:

                chunks = []

                words = raw.split(' ')

                current = ""

                for w in words:

                    candidate = (current + " " + w) if current else w

                    if len(candidate) <= max_chars:

                        current = candidate

                    else:

                        if current:

                            chunks.append(current)

                        # 单词本身超长则强制截断

                        while len(w) > max_chars:

                            chunks.append(w[:max_chars])

                            w = w[max_chars:]

                        current = w

                if current:

                    chunks.append(current)

            else:

                # 中文等无空格文本，按字符数切分

                chunks = [raw[i:i+max_chars] for i in range(0, len(raw), max_chars)]



        # 纯标点 chunk 会在 remove_punctuation 模式下变成空字幕，合并到上一条里避免写出空 block
        normalized_chunks = []
        for chunk in chunks:
            stripped_chunk = chunk.strip()
            if not stripped_chunk:
                continue
            if re.fullmatch(delimiters, stripped_chunk):
                if normalized_chunks:
                    normalized_chunks[-1] += stripped_chunk
                continue
            normalized_chunks.append(stripped_chunk)

        chunks = normalized_chunks

        if not chunks:
            return []

        # 为每个chunk分配时间

        total_duration = end_sec - start_sec

        result = []

        total_chars = sum(len(chunk) for chunk in chunks)



        current_time = start_sec

        for i, chunk in enumerate(chunks):

            chunk = chunk.strip()

            if not chunk:

                continue



            # 根据字符数比例分配时间

            chunk_duration = (len(chunk) / total_chars) * total_duration

            chunk_end = current_time + chunk_duration



            # 最后一个chunk使用原始结束时间

            if i == len(chunks) - 1:

                chunk_end = end_sec



            result.append((chunk, current_time, chunk_end))

            current_time = chunk_end



        return result if result else [(text, start_sec, end_sec)]



    @staticmethod

    def _segments_to_sentences(segments: List[Any], max_chars: int = 30) -> List[Tuple[str, float, float]]:

        """

        将句级片段规范化为 (text, start_sec, end_sec) 结构，并切分超长句子。



        Args:

            segments: 输入的片段列表

            max_chars: 每条字幕最大字符数，超过会自动切分

        """

        sentences: List[Tuple[str, float, float]] = []

        last_end = 0.0



        for item in segments:

            text = ""

            start = None

            end = None



            if isinstance(item, dict):

                text = str(item.get("text", "")).strip()

                start = item.get("start")

                end = item.get("end")

            elif isinstance(item, (list, tuple)) and len(item) == 3:

                text = str(item[0]).strip()

                start = item[1]

                end = item[2]



            if not text:

                continue



            try:

                start_sec = float(start) if start is not None else last_end

            except (TypeError, ValueError):

                start_sec = last_end



            try:

                end_sec = float(end) if end is not None else start_sec

            except (TypeError, ValueError):

                end_sec = start_sec



            if end_sec < start_sec:

                end_sec = start_sec



            if start_sec < last_end:

                start_sec = last_end

                if end_sec < start_sec:

                    end_sec = start_sec



            # 去重：检查是否与上一句重复（文本包含或被包含关系）
            # 只在时间重叠时去重，时间上明确分离的相同文本保留（如说话人故意重复同一句话）

            if sentences:

                last_text, last_start, last_end_time = sentences[-1]
                # 只在时间真正重叠时去重（当前段起始在上一段结束之前）
                # 无缝衔接或有间隔的相同文本保留（说话人故意重复）
                has_time_overlap = start_sec < last_end_time - 0.05

                # 如果当前文本包含上一句，或上一句包含当前文本，且时间段有重叠

                if (text in last_text or last_text in text) and has_time_overlap:

                    # 保留文本更长的那一句

                    if len(text) > len(last_text):

                        # 对更长的文本也进行切分

                        split_results = SubtitleGenerator.split_long_sentence(text, last_start, end_sec, max_chars)

                        sentences[-1:] = split_results

                    continue



            # 切分超长句子

            split_results = SubtitleGenerator.split_long_sentence(text, start_sec, end_sec, max_chars)

            sentences.extend(split_results)

            last_end = end_sec



        return sentences

    

    @staticmethod

    def remove_punctuation_from_text(text: str) -> str:

        """

        去除文本中的标点符号



        Args:

            text: 输入文本



        Returns:

            去除标点符号后的文本

        """

        import re

        # 中文标点：，。！？、；：""''【】（）《》…—

        # 英文标点：,.!?;:'"[]()<>

        punctuation_pattern = r"""[，。！？、；："'【】（）《》…—,.!?;:\[\]()<>\"]"""

        return re.sub(punctuation_pattern, '', text)



    @staticmethod

    def remove_trailing_punctuation_from_text(text: str) -> str:

        """仅移除结尾标点，保留句中标点。"""

        import re

        if not text:

            return text

        trailing_punctuation_pattern = r"""[，。！？、；："'【】（）《》…—,.!?;:\[\]()<>\"]+$"""

        return re.sub(trailing_punctuation_pattern, '', text).rstrip()



    def generate_srt_file(

        self,

        timestamp_data: List[Any],

        output_path,

        max_chars: int = 20,

        max_duration: float = 3.0,

        remove_punctuation: bool = False,

        preserve_segment_boundaries: bool = False

    ) -> str:

        """生成 SRT 字幕文件 / Generate SRT subtitle file.



        参数/Args:

            timestamp_data: 词级时间戳 [[token, start_ms, end_ms], ...] 或句级片段 [{"text": str, "start": sec, "end": sec}, ...].

            output_path: 输出 SRT 文件路径 / Output SRT path.

            max_chars: 词级合并时每行的最大字符数 / Max characters per line when merging tokens.

            max_duration: 词级合并时每行的最大持续时间（秒）/ Max duration per line (seconds) when merging tokens.

            remove_punctuation: 是否去除标点符号 / Whether to remove punctuation marks.

            preserve_segment_boundaries: 当输入已经是句级片段时，是否保持现有切分边界，不再二次按 max_chars 切分。



        返回/Returns:

            生成的 SRT 文件路径 / Path to the generated SRT file.

        """

        if not timestamp_data:

            raise ValueError("时间戳数据为空，无法生成字幕")



        # 合并为句级字幕

        sentences: List[Tuple[str, float, float]] = []

        first_item = timestamp_data[0]

        is_segment_dict = isinstance(first_item, dict) and {"text", "start", "end"}.issubset(first_item.keys())

        is_segment_tuple = (

            isinstance(first_item, (list, tuple))

            and len(first_item) == 3

            and isinstance(first_item[0], str)

            and (

                isinstance(first_item[1], float)

                or isinstance(first_item[2], float)

            )

        )



        if is_segment_dict or is_segment_tuple:

            if preserve_segment_boundaries:

                for item in timestamp_data:

                    if isinstance(item, dict):

                        text = str(item.get("text", "")).strip()

                        start = item.get("start")

                        end = item.get("end")

                    elif isinstance(item, (list, tuple)) and len(item) == 3:

                        text = str(item[0]).strip()

                        start = item[1]

                        end = item[2]

                    else:

                        continue



                    if not text:

                        continue



                    try:

                        start_sec = float(start)

                    except (TypeError, ValueError):

                        start_sec = 0.0



                    try:

                        end_sec = float(end)

                    except (TypeError, ValueError):

                        end_sec = start_sec



                    if end_sec < start_sec:

                        end_sec = start_sec



                    sentences.append((text, start_sec, end_sec))

            else:

                sentences = self._segments_to_sentences(timestamp_data, max_chars=max_chars)

        else:

            sentences = self.merge_tokens_to_sentences(

                timestamp_data,

                max_chars=max_chars,

                max_duration=max_duration

            )



        if not sentences:

            raise ValueError("时间戳数据为空或无法生成字幕")



        # 生成 SRT 内容

        srt_content = []

        subtitle_index = 1
        for text, start, end in sentences:

            # 仅去除结尾标点，保留句中标点

            if remove_punctuation:

                text = self.remove_trailing_punctuation_from_text(text)

            if not str(text).strip():

                continue

            srt_content.append(f"{subtitle_index}")

            srt_content.append(

                f"{self.format_srt_time(start)} --> {self.format_srt_time(end)}"

            )

            srt_content.append(text)

            srt_content.append("")

            subtitle_index += 1



        # 写入文件

        output_path = Path(output_path)

        output_path.parent.mkdir(parents=True, exist_ok=True)



        with open(output_path, "w", encoding="utf-8") as f:

            f.write("\n".join(srt_content))



        return str(output_path)

    

    @staticmethod

    def _get_video_resolution(video_path) -> Tuple[int, int]:

        """获取视频分辨率"""

        import json

        ffprobe_path = _find_ffprobe()



        cmd = [

            ffprobe_path, '-v', 'error',

            '-select_streams', 'v:0',

            '-show_entries', 'stream=width,height',

            '-of', 'json', str(video_path)

        ]

        try:

            result = subprocess.run(cmd, capture_output=True, text=True, check=True, encoding='utf-8', errors='ignore')

            data = json.loads(result.stdout)

            stream = data['streams'][0]

            width, height = int(stream['width']), int(stream['height'])

            print(f"[字幕] ffprobe 获取分辨率成功: {width}x{height}")

            return width, height

        except Exception as e:

            print(f"[字幕] ffprobe 获取分辨率失败: {e}, 使用默认值 1920x1080")

            return 1920, 1080  # 默认值



def _find_ffmpeg_binary(binary_name: str) -> str:

    """按仓库常见目录优先查找 ffmpeg/ffprobe，再回退到 PATH。"""

    try:
        from libs.kb_utils.ffmpeg_resolver import resolve_ffmpeg_binary
    except ImportError:
        from kb_utils.ffmpeg_resolver import resolve_ffmpeg_binary

    return resolve_ffmpeg_binary(binary_name)


def _find_ffmpeg() -> str:

    """查找 ffmpeg 可执行文件"""

    return _find_ffmpeg_binary("ffmpeg.exe" if os.name == "nt" else "ffmpeg")


def _find_ffprobe() -> str:

    """查找 ffprobe 可执行文件"""

    return _find_ffmpeg_binary("ffprobe.exe" if os.name == "nt" else "ffprobe")





def extract_audio_from_video(video_path, output_audio_path = None) -> str:

    """

    从视频中提取音频



    Args:

        video_path: 视频文件路径

        output_audio_path: 输出音频路径（可选，默认为临时文件）

        

    Returns:

        提取的音频文件路径

    """

    if output_audio_path is None:

        video_name = Path(video_path).stem

        output_audio_path = str(f"temp_gradio/temp_audio/{video_name}_extracted.wav")



    # 确保输出目录存在

    Path(output_audio_path).parent.mkdir(parents=True, exist_ok=True)

    

    # 查找 ffmpeg

    ffmpeg_path = _find_ffmpeg()

    

    cmd = [

        ffmpeg_path,

        "-y",

        "-i", str(video_path),

        "-vn",  # 禁用视频

        "-ar", "16000",  # 采样率 16kHz（SenseVoice 要求）

        "-ac", "1",  # 单声道

        "-f", "wav",

        str(output_audio_path)

    ]

    

    try:

        subprocess.run(cmd, check=True, capture_output=True)

        return str(output_audio_path)

    except subprocess.CalledProcessError as e:

        raise RuntimeError(f"音频提取失败: {e.stderr}")
