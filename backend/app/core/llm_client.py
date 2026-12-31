"""
LLM API 统一调用客户端
来源: app_kb.py 中 3 处 LLM API 调用
  - 文案仿写 (_rewrite_text_handler)
  - 标题话题生成 (_generate_title_topic_handler)
  - 素材匹配 (_match_materials_with_llm)
"""
import json
from typing import Generator, Optional

import requests
from app.config import AppConfig
from app.core.user_context import get_current_user_id as get_context_user_id, normalize_user_id
from app.settings import settings


class LLMClientError(RuntimeError):
    """User-facing LLM request error."""


class LLMClient:
    """DeepSeek-compatible LLM API 客户端"""

    def __init__(self, api_key: Optional[str] = None,
                 base_url: Optional[str] = None):
        """
        初始��LLM客户端

        Args:
            api_key: API密钥（可选，默认使用配置文件中的密钥）
            base_url: API基础URL（可选，默认使用配置文件中的URL）
        """
        self.api_key = api_key or settings.DEEPSEEK_API_KEY
        self.base_url = (base_url or settings.DEEPSEEK_BASE_URL).rstrip("/")

    def chat(self, messages: list, model: Optional[str] = None,
             stream: bool = False,
             temperature: float = 0.7,
             max_tokens: int = 4096) -> str | Generator[str, None, None]:
        """
        调用 LLM chat completion。
        stream=True 时返回 Generator，逐块产出文本。
        stream=False 时返回完整文本。

        Args:
            messages: 消息列表
            model: 模型名称（可选，默认使用配置文件中的模型）
            stream: 是否流式输出
            temperature: 温度参数
            max_tokens: 最大token数

        Returns:
            完整文本或生成器
        """
        # 如果没有指定模型，使用默认模型
        if not model:
            model = get_selected_text_model()

        self._validate_config()
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": stream,
        }
        if self._should_disable_thinking(model):
            payload["thinking"] = {"type": "disabled"}

        try:
            resp = requests.post(url, headers=headers, json=payload,
                                 stream=stream, timeout=120)
            self._raise_for_status(resp)
        except requests.RequestException as exc:
            raise LLMClientError(self._format_request_error(exc)) from exc

        if stream:
            return self._iter_stream(resp)
        else:
            data = resp.json()
            return data["choices"][0]["message"]["content"]

    def _iter_stream(self, resp) -> Generator[str, None, None]:
        """解析 SSE 流式响应"""
        for line in resp.iter_lines():
            if not line:
                continue
            text = line.decode("utf-8") if isinstance(line, bytes) else line
            if text.startswith("data: "):
                data_str = text[6:]
                if data_str.strip() == "[DONE]":
                    break
                try:
                    data = json.loads(data_str)
                    delta = data["choices"][0].get("delta", {})
                    content = delta.get("content", "")
                    if content:
                        yield content
                except (json.JSONDecodeError, KeyError, IndexError):
                    continue

    def get_available_models(self) -> list[str]:
        """获取可用模型列表"""
        self._validate_config()
        url = f"{self.base_url}/models"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            resp = requests.get(url, headers=headers, timeout=30)
            self._raise_for_status(resp)
        except requests.RequestException as exc:
            raise LLMClientError(self._format_request_error(exc)) from exc
        data = resp.json()
        return [m["id"] for m in data.get("data", [])]

    def _validate_config(self) -> None:
        if not str(self.api_key or "").strip():
            raise LLMClientError("当前未配置 DeepSeek API Key。请到“模型设置”填写后再生成文案。")
        if not str(self.base_url or "").strip():
            raise LLMClientError("当前未配置模型服务 Base URL。请到“模型设置”检查 Base URL。")

    @staticmethod
    def _raise_for_status(resp: requests.Response) -> None:
        try:
            resp.raise_for_status()
        except requests.HTTPError as exc:
            raise LLMClientError(LLMClient._format_http_error(resp)) from exc

    @staticmethod
    def _format_http_error(resp: requests.Response) -> str:
        status = resp.status_code
        if status == 401:
            return "模型服务认证失败：API Key 无效、过期或未填写。请到“模型设置”检查 DeepSeek API Key。"
        if status == 403:
            return "模型服务拒绝访问：当前 API Key 没有调用权限，请检查账号权限或模型权限。"
        if status == 429:
            return "模型服务请求过于频繁或额度不足，请稍后重试，或检查 DeepSeek 账号额度。"
        if 500 <= status <= 599:
            return "模型服务暂时不可用，请稍后重试。"

        detail = LLMClient._extract_error_detail(resp)
        if detail:
            return f"模型服务返回错误（HTTP {status}）：{detail}"
        return f"模型服务返回错误（HTTP {status}），请检查模型设置后重试。"

    @staticmethod
    def _format_request_error(exc: requests.RequestException) -> str:
        if isinstance(exc, LLMClientError):
            return str(exc)
        if isinstance(exc, requests.Timeout):
            return "模型服务连接超时，请检查网络或稍后重试。"
        if isinstance(exc, requests.ConnectionError):
            return "无法连接模型服务，请检查网络、Base URL 或代理设置。"
        return "模型服务请求失败，请检查网络和模型设置后重试。"

    @staticmethod
    def _extract_error_detail(resp: requests.Response) -> str:
        try:
            payload = resp.json()
        except ValueError:
            payload = None

        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                detail = error.get("message") or error.get("detail") or error.get("code")
                return str(detail or "").strip()
            if isinstance(error, str):
                return error.strip()
            for key in ("message", "detail", "msg"):
                if payload.get(key):
                    return str(payload[key]).strip()

        return str(resp.text or "").strip()[:200]

    @staticmethod
    def _should_disable_thinking(model: Optional[str]) -> bool:
        return str(model or "").strip().lower().startswith("deepseek-v4")


# 全局单例
_llm_clients: dict[str, LLMClient] = {}


def _resolve_user_id(user_id: Optional[str] = None) -> str:
    return normalize_user_id(user_id or get_context_user_id())


def get_selected_text_model(user_id: Optional[str] = None) -> str:
    resolved_user_id = _resolve_user_id(user_id)
    configured = str(AppConfig(user_id=resolved_user_id).get_selected_model() or "").strip()
    return configured or settings.DEFAULT_TEXT_MODEL


def get_llm_client(user_id: Optional[str] = None) -> LLMClient:
    """获取LLM客户端单例"""
    resolved_user_id = _resolve_user_id(user_id)
    client = _llm_clients.get(resolved_user_id)
    if client is None:
        config = AppConfig(user_id=resolved_user_id)
        api_key = config.get_llm_api_key()
        base_url = str(config.get("llm_base_url", "") or "").strip() or None
        client = LLMClient(api_key=api_key, base_url=base_url)
        _llm_clients[resolved_user_id] = client
    return client


def reset_llm_client(user_id: Optional[str] = None) -> None:
    """Clear cached LLM client so saved model settings take effect."""
    if user_id:
        _llm_clients.pop(_resolve_user_id(user_id), None)
        return
    _llm_clients.clear()
