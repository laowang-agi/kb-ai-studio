"""
方言预设工具
提供方言列表和指令文本的映射
"""
import os
import json

_DIALECT_PRESETS = None
_PRESETS_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "dialect_presets.json"
)


def load_dialect_presets():
    """加载方言预设配置"""
    global _DIALECT_PRESETS
    if _DIALECT_PRESETS is None:
        with open(_PRESETS_FILE, 'r', encoding='utf-8') as f:
            _DIALECT_PRESETS = json.load(f)
    return _DIALECT_PRESETS


def get_dialect_names():
    """获取所有方言名称列表"""
    presets = load_dialect_presets()
    return [d['name'] for d in presets['dialects']]


def get_dialect_instruct(dialect_name):
    """
    根据方言名称获取完整的 instruct 文本

    Args:
        dialect_name: 方言名称，如 "广东话"

    Returns:
        完整的 instruct 文本，如 "You are a helpful assistant. 请用广东话表达。<|endofprompt|>"
        如果找不到则返回 None
    """
    presets = load_dialect_presets()
    for dialect in presets['dialects']:
        if dialect['name'] == dialect_name:
            return dialect['instruct']
    return None


def is_dialect_preset(text):
    """
    判断给定文本是否是方言名称

    Args:
        text: 要判断的文本

    Returns:
        True 如果是方言名称，False 否则
    """
    return text in get_dialect_names()
