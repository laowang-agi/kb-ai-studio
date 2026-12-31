from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services import material_service as material_service_module
from app.services.material_service import MaterialService


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict | None = None, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text

    def json(self) -> dict:
        return self._payload


@pytest.fixture()
def vision_service(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> MaterialService:
    """Build an analysis service with every storage/network boundary mocked."""

    service = MaterialService(tmp_path / "data")
    video_path = tmp_path / "clip.mp4"
    video_path.write_bytes(b"video")
    row = {
        "id": "mat-test",
        "library_id": "library-test",
        "file_path": "ignored-by-test",
        "duration_ms": 2000,
    }
    monkeypatch.setattr(service, "_get_library_by_name", lambda *_args: {"id": "library-test"})
    monkeypatch.setattr(service, "_get_material_row", lambda *_args: row)
    monkeypatch.setattr(service, "_resolve_material_asset_path", lambda *_args: video_path)
    monkeypatch.setattr(service, "_update_material_analysis_state", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(material_service_module.time, "sleep", lambda _seconds: None)

    class _Settings:
        def get_settings(self, _user_id: str) -> dict:
            return {
                "vision_configs": {
                    "youyun": {
                        "api_key": "configured-key",
                        "model": "zai-org/glm-4.6v",
                        "base_url": "https://modelverse.example.test/v1/chat/completions",
                    }
                }
            }

    monkeypatch.setattr(material_service_module, "GeneralSettingsService", _Settings)
    return service


def _success_response() -> _FakeResponse:
    return _FakeResponse(
        200,
        {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "visual_description": "一段测试视频",
                                "keywords": ["测试"],
                            },
                            ensure_ascii=False,
                        )
                    }
                }
            ]
        },
    )


@pytest.fixture()
def analysis_updates(
    vision_service: MaterialService,
    monkeypatch: pytest.MonkeyPatch,
) -> list[dict]:
    updates: list[dict] = []

    def record_update(material_id: str, **fields) -> None:
        updates.append({"material_id": material_id, **fields})

    monkeypatch.setattr(vision_service, "_update_material_analysis_state", record_update)
    return updates


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("baidu/ernie-4.5-turbo-vl-32k", 8192),
        ("zai-org/glm-4.6v", 16384),
        ("Qwen/Qwen3-VL-235B-A22B-Instruct", 16384),
        ("custom/vision", 16384),
    ],
)
def test_vision_output_limit_is_model_specific(model: str, expected: int) -> None:
    assert MaterialService._vision_max_tokens(model) == expected


def test_selected_model_retries_no_node_and_persists_actual_result(
    vision_service: MaterialService,
    monkeypatch: pytest.MonkeyPatch,
    analysis_updates: list[dict],
) -> None:
    calls: list[dict] = []

    def fake_post(_url: str, *, headers: dict, json: dict, timeout: int):
        del headers, timeout
        calls.append(json)
        if len(calls) == 1:
            return _FakeResponse(400, text='{"error":{"code":"model_error","message":"无节点"}}')
        assert json["model"] == "zai-org/glm-4.6v"
        assert json["max_tokens"] == 16384
        assert json["messages"][0]["content"][0]["type"] == "video_url"
        return _success_response()

    monkeypatch.setattr(material_service_module.requests, "post", fake_post)
    ok, message = vision_service.analyze_material(
        "vision-library", "mat-test", "request-key", user_id="user-a",
    )

    assert ok is True
    assert message == "分析完成"
    assert [payload["model"] for payload in calls] == ["zai-org/glm-4.6v", "zai-org/glm-4.6v"]
    final = analysis_updates[-1]
    assert final["material_id"] == "mat-test"
    assert final["status"] == "completed"
    assert final["model"] == "zai-org/glm-4.6v"
    assert final["error"] == ""
    content = json.loads(final["content_json"])
    assert content["visual_description"] == "一段测试视频"
    assert content["keywords"] == ["测试"]
    assert content["duration_sec"] == 2.0


def test_no_node_does_not_try_other_models(
    vision_service: MaterialService,
    monkeypatch: pytest.MonkeyPatch,
    analysis_updates: list[dict],
) -> None:
    calls: list[str] = []

    def fake_post(_url: str, *, headers: dict, json: dict, timeout: int):
        del headers, timeout
        model = str(json["model"])
        calls.append(model)
        return _FakeResponse(400, text='{"error":{"code":"model_error","message":"无节点"}}')

    monkeypatch.setattr(material_service_module.requests, "post", fake_post)
    ok, message = vision_service.analyze_material(
        "vision-library", "mat-test", "request-key", user_id="user-a",
    )

    assert ok is False
    assert calls == ["zai-org/glm-4.6v", "zai-org/glm-4.6v"]
    assert analysis_updates[-1]["status"] == "failed"
    assert analysis_updates[-1]["model"] == "zai-org/glm-4.6v"
    assert "没有可用推理节点" in message


def test_exhausted_models_persist_failure_not_raw_provider_json(
    vision_service: MaterialService,
    monkeypatch: pytest.MonkeyPatch,
    analysis_updates: list[dict],
) -> None:
    calls: list[str] = []

    def fake_post(_url: str, *, headers: dict, json: dict, timeout: int):
        del headers, timeout
        calls.append(str(json["model"]))
        if json["model"] == "zai-org/glm-4.6v":
            return _FakeResponse(400, text='{"error":{"code":"model_error","message":"无节点"}}')
        return _FakeResponse(
            404,
            text='{"error":{"code":"model_not_found","message":"Model not exist.","trace_id":"private-trace"}}',
        )

    monkeypatch.setattr(material_service_module.requests, "post", fake_post)
    ok, message = vision_service.analyze_material(
        "vision-library", "mat-test", "request-key", user_id="user-a",
    )

    assert ok is False
    assert calls == ["zai-org/glm-4.6v", "zai-org/glm-4.6v"]
    assert analysis_updates[-1]["status"] == "failed"
    assert analysis_updates[-1]["model"] == "zai-org/glm-4.6v"
    assert analysis_updates[-1]["error"] == message
    assert all(update["status"] != "completed" for update in analysis_updates)
    assert "没有可用推理节点" in message
    assert "private-trace" not in message
    assert "model_not_found" not in message


@pytest.mark.parametrize(
    "content",
    [
        "", "   ", "null", "[]", "123", '"不是识别结果"',
        "模型没有输出可识别的画面内容", "{}",
        '{"visual_description":"画面","keywords":[]}',
        '{"visual_description":"画面","keywords":[" "]}',
        '{"visual_description":"画面","keywords":[123]}',
        '{"visual_description":"画面","keywords":["测试",null]}',
        '{"visual_description":"画面","keywords":"测试"}',
        '{"visual_description":"画面"}',
        '{"keywords":["测试"]}',
        '{"visual_description":"   ","keywords":["测试"]}',
        '{"visual_description":123,"keywords":["测试"]}',
        '[{"visual_description":"画面","keywords":["测试"]}]',
    ],
)
def test_http_success_with_invalid_analysis_does_not_mark_material_completed(
    vision_service: MaterialService,
    monkeypatch: pytest.MonkeyPatch,
    analysis_updates: list[dict],
    content: str,
) -> None:
    calls: list[dict] = []

    def fake_post(_url: str, *, headers: dict, json: dict, timeout: int):
        del headers, timeout
        calls.append(json)
        return _FakeResponse(200, {"choices": [{"message": {"content": content}}]})

    monkeypatch.setattr(material_service_module.requests, "post", fake_post)
    ok, message = vision_service.analyze_material(
        "vision-library", "mat-test", "request-key", user_id="user-a",
    )

    assert ok is False
    assert message.strip()
    assert len(calls) == 1
    assert analysis_updates[-1]["status"] == "failed"
    assert analysis_updates[-1]["model"] == "zai-org/glm-4.6v"
    assert analysis_updates[-1]["error"].strip()
    assert all(update["status"] != "completed" for update in analysis_updates)


def test_candidate_model_order_is_selected_model_only() -> None:
    assert MaterialService._vision_model_candidates("zai-org/glm-4.6v") == ["zai-org/glm-4.6v"]
    assert MaterialService._vision_model_candidates("zai-org/glm-4.5v") == ["zai-org/glm-4.5v"]
    assert MaterialService._vision_model_candidates("custom/vision") == ["custom/vision"]


def test_no_node_retries_selected_model_and_uses_documented_thinking_flag(
    vision_service: MaterialService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict] = []

    def fake_post(_url: str, *, headers: dict, json: dict, timeout: int):
        del headers, timeout
        calls.append(json)
        if len(calls) == 1:
            return _FakeResponse(
                400,
                text=(
                    '{"error":{"message":"[trace_id: test-trace-1] 无节点",'
                    '"type":"invalid_request_error","code":"model_error"}}'
                ),
            )
        return _success_response()

    monkeypatch.setattr(material_service_module.requests, "post", fake_post)
    ok, message = vision_service.analyze_material(
        "vision-library",
        "mat-test",
        "request-key",
        user_id="user-a",
    )

    assert ok is True
    assert message == "分析完成"
    assert [payload["model"] for payload in calls] == ["zai-org/glm-4.6v", "zai-org/glm-4.6v"]
    assert all(payload.get("thinking_enabled") is True for payload in calls)
    assert all("thinking" not in payload for payload in calls)


def test_no_node_fails_after_retry_without_model_switch(
    vision_service: MaterialService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def fake_post(_url: str, *, headers: dict, json: dict, timeout: int):
        del headers, timeout
        calls.append(str(json["model"]))
        if len(calls) < 3:
            return _FakeResponse(400, text='{"error":{"code":"model_error","message":"无节点"}}')
        return _FakeResponse(400, text='{"error":{"code":"model_error","message":"无节点"}}')

    monkeypatch.setattr(material_service_module.requests, "post", fake_post)
    ok, message = vision_service.analyze_material(
        "vision-library",
        "mat-test",
        "request-key",
        user_id="user-a",
    )

    assert ok is False
    assert "没有可用推理节点" in message
    assert calls == ["zai-org/glm-4.6v", "zai-org/glm-4.6v"]


def test_model_permission_error_does_not_switch_model(
    vision_service: MaterialService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def fake_post(_url: str, *, headers: dict, json: dict, timeout: int):
        del headers, timeout
        calls.append(str(json["model"]))
        if len(calls) == 1:
            return _FakeResponse(
                400,
                text='{"error":{"code":"model_error","message":"没有模型权限"}}',
            )
        return _FakeResponse(400, text='{"error":{"code":"model_error","message":"没有模型权限"}}')

    monkeypatch.setattr(material_service_module.requests, "post", fake_post)
    ok, message = vision_service.analyze_material(
        "vision-library",
        "mat-test",
        "request-key",
        user_id="user-a",
    )

    assert ok is False
    assert "不可用或未授权" in message
    assert calls == ["zai-org/glm-4.6v"]


def test_model_not_found_http_404_does_not_switch_model(
    vision_service: MaterialService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def fake_post(_url: str, *, headers: dict, json: dict, timeout: int):
        del headers, timeout
        calls.append(str(json["model"]))
        if len(calls) == 1:
            return _FakeResponse(
                404,
                text='{"error":{"code":"model_not_found","message":"Model not exist."}}',
            )
        return _FakeResponse(404, text='{"error":{"code":"model_not_found","message":"Model not exist."}}')

    monkeypatch.setattr(material_service_module.requests, "post", fake_post)
    ok, message = vision_service.analyze_material(
        "vision-library",
        "mat-test",
        "request-key",
        user_id="user-a",
    )

    assert ok is False
    assert "不可用或未授权" in message
    assert calls == ["zai-org/glm-4.6v"]


def test_non_node_http_400_is_not_retried_or_fallback(
    vision_service: MaterialService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def fake_post(_url: str, *, headers: dict, json: dict, timeout: int):
        del headers, timeout
        calls.append(str(json["model"]))
        return _FakeResponse(400, text='{"error":{"code":"invalid_request_error","message":"参数错误"}}')

    monkeypatch.setattr(material_service_module.requests, "post", fake_post)
    ok, message = vision_service.analyze_material(
        "vision-library",
        "mat-test",
        "request-key",
        user_id="user-a",
    )

    assert ok is False
    assert calls == ["zai-org/glm-4.6v"]
    assert "HTTP 400" in message


def test_no_node_error_is_user_friendly_and_trace_id_is_extractable() -> None:
    detail = '{"error":{"message":"[trace_id: trace-123] 无节点","code":"model_error"}}'
    assert MaterialService._is_vision_no_node_error(400, detail) is True
    assert MaterialService._extract_vision_trace_id(detail) == "trace-123"
    message = MaterialService._format_vision_api_error(400, detail, "zai-org/glm-4.6v")
    assert "没有可用推理节点" in message
    assert "trace-123" not in message

    invalid_model = '{"error":{"code":"model_error","message":"模型不存在"}}'
    assert MaterialService._is_vision_no_node_error(400, invalid_model) is False
    assert MaterialService._is_vision_model_access_error(400, invalid_model) is True
    model_not_found = '{"error":{"code":"model_not_found","message":"Model not exist."}}'
    assert MaterialService._is_vision_model_access_error(404, model_not_found) is True
    assert MaterialService._is_vision_no_node_error(
        400,
        '{"error":{"code":"model_error","message":"\\u65e0\\u8282\\u70b9"}}',
    ) is True
    assert MaterialService._is_vision_no_node_error(
        400,
        '{"error":{"code":"model_error","message":"没有可用推理节点"}}',
    ) is True
    assert MaterialService._is_vision_no_node_error(
        400,
        '{"error":{"code":"invalid_request_error","message":"参数节点名称格式错误"}}',
    ) is False
    assert "未授权" in MaterialService._format_vision_api_error(400, invalid_model, "zai-org/glm-4.6v")
    scrubbed = MaterialService._format_vision_api_error(
        400,
        '{"error":{"message":"[trace_id: hidden] 参数错误"}}',
        "custom/vision",
    )
    assert "hidden" not in scrubbed
