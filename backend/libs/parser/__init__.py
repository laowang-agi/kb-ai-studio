"""
短视频解析器包
支持抖音、快手、小红书等平台的视频解析
"""

from .base import BaseParser
from .douyin import DouyinParser
from .kuaishou import KuaishouParser
from .redbook import RedbookParser

__all__ = ['BaseParser', 'DouyinParser', 'KuaishouParser', 'RedbookParser']

