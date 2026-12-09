from __future__ import annotations

import json

import pytest

from app.api.task_manager import TaskManager
from app.api.task_registry import register_task_handler
from app.core import local_db
from app.services.extract_service import ExtractLinkError, ExtractService


_UPSTREAM_MARKER = "UPSTREAM_ERROR_DETAIL_DO_NOT_ECHO"


class _FailingDownloader:
    def __init__(self, error_code: str) -> None:
        self.error_code = error_code

    @staticmethod
    def detect_platform(_share_url: str) -> str:
        return "douyin"

    def download_video(self, *, share_text: str, save_dir: str):
        assert share_text
        assert save_dir
        return False, "", {
            "success": False,
            "error": _UPSTREAM_MARKER,
            "error_code": self.error_code,
        }


@register_task_handler("extract_link_error_mapping_test_task", queue_name="cpu")
def _extract_link_error_mapping_test_task(payload: dict) -> dict:
    service = ExtractService(
        downloader=_FailingDownloader(str(payload.get("error_code") or ""))
    )
    return service.extract_from_link("https://v.douyin.com/example/")


@pytest.mark.parametrize(
    ("error_code", "expected_message"),
    [
        (
            "content_unavailable",
            "该抖音作品暂时无法访问，可能已删除、设为私密或限制分享",
        ),
        (
            "verification_required",
            "抖音要求进行安全验证，暂时无法自动解析，请稍后重试",
        ),
        ("browser_unavailable", "服务器抖音解析组件暂不可用，请稍后重试"),
        ("browser_timeout", "抖音页面加载超时，请稍后重试"),
    ],
)
def test_extract_service_preserves_safe_error_code_without_upstream_text(
    error_code: str,
    expected_message: str,
) -> None:
    service = ExtractService(downloader=_FailingDownloader(error_code))

    with pytest.raises(ExtractLinkError) as failure:
        service.extract_from_link("https://v.douyin.com/example/")

    assert failure.value.error_code == error_code.upper()
    assert expected_message in str(failure.value)
    assert _UPSTREAM_MARKER not in str(failure.value)


def test_async_task_persists_specific_safe_extract_error_code(
    tmp_path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_TASK_EXECUTION_MODE", "worker")
    monkeypatch.setenv("APP_TASK_RESET_INCOMPLETE_ON_START", "false")
    monkeypatch.setenv("APP_TASK_SUBMISSION_PAUSED", "false")
    local_db._db_initialized_path = None  # noqa: SLF001
    local_db._storage_dirs_ready = False  # noqa: SLF001
    local_db.init_local_db()
    manager = TaskManager()

    try:
        task_id = manager.submit(
            "extract_link",
            _extract_link_error_mapping_test_task,
            {"error_code": "verification_required"},
            task_context={"user_id": "extract-link-error-user", "max_attempts": 1},
        )
        claimed = manager.claim_next(["cpu"], "cpu-extract-link-error:1")
        assert claimed is not None and claimed.task_id == task_id

        manager.execute_claimed(claimed)

        failed = manager.get(task_id)
        assert failed is not None
        assert failed.status.value == "failed"
        assert failed.context["error_code"] == "VERIFICATION_REQUIRED"
        assert failed.error == (
            "视频下载失败: 抖音要求进行安全验证，暂时无法自动解析，请稍后重试"
        )
        persisted = json.dumps(
            {
                "message": failed.message,
                "error": failed.error,
                "context": failed.context,
                "result": failed.result,
            },
            ensure_ascii=False,
        )
        assert _UPSTREAM_MARKER not in persisted

        task_log_path = manager._task_console_log_path(task_id)  # noqa: SLF001
        if task_log_path.exists():
            assert _UPSTREAM_MARKER not in task_log_path.read_text(
                encoding="utf-8", errors="replace"
            )
    finally:
        manager._executor.shutdown(wait=True)  # noqa: SLF001
        local_db._db_initialized_path = None  # noqa: SLF001
        local_db._storage_dirs_ready = False  # noqa: SLF001
