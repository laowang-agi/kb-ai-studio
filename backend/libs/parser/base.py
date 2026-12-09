"""
基础解析器类
"""

import re
from abc import ABC, abstractmethod
from typing import Dict, Optional
import httpx
from fake_useragent import UserAgent


class BaseParser(ABC):
    """短视频解析器基类"""
    
    def __init__(self):
        self.ua = UserAgent()
        self.timeout = 30
        
    def get_headers(self) -> Dict[str, str]:
        """获取请求头"""
        # 使用 iOS User-Agent，抖音等平台对移动端更友好
        ios_ua = 'Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1'
        
        return {
            'User-Agent': ios_ua,
            'Accept': '*/*',
            'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
            'Accept-Encoding': 'gzip, deflate, br',
            'Connection': 'keep-alive',
        }
    
    def extract_url_from_share_text(self, text: str) -> Optional[str]:
        """从分享文本中提取URL（仅匹配合法 ASCII URI 字符，避免吞入紧邻的中文口令后缀）"""
        url_pattern = r"https?://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]+"
        urls = re.findall(url_pattern, str(text or ""))
        return urls[0] if urls else None
    
    def get_redirect_url(self, url: str) -> str:
        """获取重定向后的真实URL"""
        try:
            with httpx.Client(follow_redirects=True, timeout=self.timeout) as client:
                response = client.get(url, headers=self.get_headers())
                return str(response.url)
        except Exception as e:
            print(f"获取重定向URL失败: {e}")
            return url
    
    @abstractmethod
    def parse(self, share_url: str) -> Dict[str, any]:
        """
        解析分享链接
        
        Args:
            share_url: 分享链接或包含分享链接的文本
            
        Returns:
            包含视频信息的字典，格式为：
            {
                'success': bool,
                'platform': str,  # 平台名称
                'title': str,     # 视频标题
                'author': str,    # 作者
                'video_url': str, # 视频下载地址
                'cover_url': str, # 封面地址
                'desc': str,      # 视频描述
                'error': str      # 错误信息（如果有）
            }
        """
        pass
    
    def download_video(self, video_url: str, save_path: str) -> bool:
        """
        下载视频
        
        Args:
            video_url: 视频URL
            save_path: 保存路径
            
        Returns:
            是否下载成功
        """
        try:
            with httpx.Client(timeout=60) as client:
                response = client.get(video_url, headers=self.get_headers())
                response.raise_for_status()
                
                with open(save_path, 'wb') as f:
                    f.write(response.content)
                    
                return True
        except Exception as e:
            print(f"下载视频失败: {e}")
            return False

