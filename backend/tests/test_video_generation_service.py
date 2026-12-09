"""
数字人视频生成服务测试
"""

import pytest
from pathlib import Path
from app.services.video_generation_service import get_video_generation_service


def test_video_generation_service_init():
    """测试服务初始化"""
    service = get_video_generation_service()
    assert service is not None
    assert service._models_loaded == False


def test_video_generation_service_singleton():
    """测试单例模式"""
    service1 = get_video_generation_service()
    service2 = get_video_generation_service()
    assert service1 is service2


# 注意：实际的视频生成测试需要真实的模型文件和GPU环境
# 这里只测试基本的服务结构
