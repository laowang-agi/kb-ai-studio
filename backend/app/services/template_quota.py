from __future__ import annotations

from dataclasses import dataclass
from typing import Any


CUSTOM_TEMPLATE_LIMIT = 40


@dataclass
class TemplateQuotaExceededError(RuntimeError):
    """Raised when a user attempts to exceed a custom-template quota."""

    resource: str
    label: str
    custom_count: int
    requested: int = 1
    custom_limit: int = CUSTOM_TEMPLATE_LIMIT

    def __str__(self) -> str:
        return (
            f"自定义{self.label}最多可添加 {self.custom_limit} 个，"
            "系统模板不计入上限。"
        )

    @property
    def remaining(self) -> int:
        return max(0, self.custom_limit - self.custom_count)

    def to_detail(self) -> dict[str, Any]:
        return {
            "code": "template_quota_exceeded",
            "message": str(self),
            "resource": self.resource,
            "customCount": self.custom_count,
            "customLimit": self.custom_limit,
            "remaining": self.remaining,
            "requested": self.requested,
        }


def build_template_quota(custom_count: int) -> dict[str, int]:
    normalized_count = max(0, int(custom_count))
    return {
        "customCount": normalized_count,
        "customLimit": CUSTOM_TEMPLATE_LIMIT,
        "remaining": max(0, CUSTOM_TEMPLATE_LIMIT - normalized_count),
    }


def assert_custom_template_capacity(
    conn: Any,
    *,
    table_name: str,
    user_id: str,
    resource: str,
    label: str,
    additional: int = 1,
) -> int:
    """Check capacity using a trusted table name inside a write transaction."""

    requested = max(0, int(additional))
    row = conn.execute(
        f"SELECT COUNT(1) AS total FROM {table_name} "
        "WHERE user_id = ? AND is_system = 0",
        (user_id,),
    ).fetchone()
    custom_count = int(row["total"] or 0) if row else 0
    if custom_count + requested > CUSTOM_TEMPLATE_LIMIT:
        raise TemplateQuotaExceededError(
            resource=resource,
            label=label,
            custom_count=custom_count,
            requested=requested,
        )
    return custom_count
