"""
Schemas for publish/account management APIs.
"""

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class AccountCreate(BaseModel):
    """Request payload for adding a publish account."""

    platform: str = Field(..., description="Platform name")
    account_name: str = Field(..., description="User-defined account label")


class AccountInfo(BaseModel):
    """Stored publish account info."""

    id: str
    platform: str
    account_name: str
    cookie_file: str
    status: str
    create_time: str


class AccountListItem(BaseModel):
    """Lightweight account item returned to frontend."""

    id: str
    platform: str
    account_name: str
    status: str


class AccountListResponse(BaseModel):
    """Response payload for account list."""

    accounts: List[AccountListItem] = Field(default_factory=list, description="Publish accounts")


class PublishRequest(BaseModel):
    """Request payload for publishing one video."""

    video_path: str = Field(..., description="Video file path")
    title: str = Field(..., description="Video title")
    tags: List[str] = Field(default_factory=list, description="Topic tags")
    account_ids: List[str] = Field(..., description="Target account IDs")
    cover_path: Optional[str] = Field(None, description="Optional cover file path")
    enable_cover: bool = Field(False, description="Whether to replace first frame with cover")
    publish_at: Optional[str] = Field(
        None,
        description="Optional scheduled publish time in local time, e.g. 2026-04-16 09:30",
    )
    declaration_type: Optional[str] = Field(
        None,
        description="Optional author declaration type, e.g. ai_generated",
    )


class PublishResult(BaseModel):
    """Per-account publish result."""

    platform: str
    status: str
    message: str


class PublishResponse(BaseModel):
    """Response payload for publish action."""

    results: Dict[str, PublishResult] = Field(..., description="Publish results by account name")


class ProjectPublishAssetResponse(BaseModel):
    """Project-scoped uploaded publish asset."""

    success: bool
    message: str
    path: str
    url: str
    filename: str = ""


class ProjectPublishTaskRequest(BaseModel):
    """Request payload for workflow step-8 async publish."""

    video_path: Optional[str] = Field(None, description="Optional explicit video path to publish")
    selected_video_label: Optional[str] = Field(None, description="Frontend display label for the selected video")
    cover_path: Optional[str] = Field(None, description="Optional explicit cover image path")
    title: str = Field(..., description="Video title")
    tags: List[str] = Field(default_factory=list, description="Topic tags")
    account_ids: List[str] = Field(..., description="Target account IDs")
    selected_platforms: List[str] = Field(default_factory=list, description="Selected platform keys")
    publish_mode: str = Field("now", description="Publish mode: now or scheduled")
    publish_at: Optional[str] = Field(None, description="Optional scheduled publish time")
    declaration_type: Optional[str] = Field(None, description="Optional declaration type")
    use_custom_video: bool = Field(False, description="Whether the selected video comes from a custom upload")
    custom_video_path: Optional[str] = Field(None, description="Persisted custom uploaded video path")
    custom_video_url: Optional[str] = Field(None, description="Persisted custom uploaded video url")
    custom_video_name: Optional[str] = Field(None, description="Original custom uploaded video filename")


class ProjectPublishTaskResult(BaseModel):
    """Persisted workflow publish result."""

    project_name: str
    step_key: str
    video_path: str
    cover_path: str = ""
    title: str
    tags: List[str] = Field(default_factory=list)
    publish_at: Optional[str] = None
    selected_video_label: Optional[str] = None
    declaration_type: Optional[str] = None
    completed_at: Optional[int] = None
    results: Dict[str, PublishResult] = Field(default_factory=dict)


class ValidateAccountRequest(BaseModel):
    """Request payload for validating account cookies."""

    account_ids: List[str] = Field(..., description="Account IDs to validate")


class DesktopAccountExportRequest(BaseModel):
    """Request payload for exporting selected account sessions to the desktop app."""

    account_ids: List[str] = Field(
        ...,
        max_length=100,
        description="Account IDs to export for local desktop publishing",
    )


class DesktopAccountSession(BaseModel):
    """Decrypted publish account session for the authenticated desktop app."""

    id: str
    platform_key: str
    platform: str
    account_name: str
    storage_state_json: str


class DesktopAccountExportResponse(BaseModel):
    """Response payload for selected desktop publish account sessions."""

    accounts: List[DesktopAccountSession] = Field(default_factory=list)


class ProjectDesktopPublishPrepareResponse(BaseModel):
    """Resolved publish assets for a desktop-local publish run."""

    project_name: str
    step_key: str
    video_path: str
    video_url: str
    cover_path: str = ""
    cover_url: str = ""
    selected_video_label: str = ""
    title: str
    tags: List[str] = Field(default_factory=list)
    account_ids: List[str] = Field(default_factory=list)
    selected_platforms: List[str] = Field(default_factory=list)
    publish_at: Optional[str] = None
    declaration_type: Optional[str] = None


class ProjectDesktopPublishResultRequest(ProjectPublishTaskRequest):
    """Desktop-local publish result payload for updating project state on the server."""

    results: Dict[str, PublishResult] = Field(default_factory=dict)
    completed_at: Optional[int] = None
    error: Optional[str] = None


class DesktopAccountStateSyncRequest(BaseModel):
    """Post-publish refreshed storage_state map from the Electron main process."""

    states: Dict[str, Dict[str, Any]] = Field(default_factory=dict)


class ValidateResult(BaseModel):
    """Per-account validation result."""

    account_name: str
    platform: str
    status: str
    message: str


class ValidateResponse(BaseModel):
    """Response payload for account validation."""

    results: List[ValidateResult]


class AccountLoginSessionCreate(BaseModel):
    """Request payload for starting an account login session."""

    platform: str = Field(..., description="Platform name")
    account_name: str = Field(..., description="User-defined account label")
    account_id: Optional[str] = Field(None, description="Existing account ID when reauthorizing")
    login_mode: Literal["embedded", "desktop"] = Field(
        "embedded",
        description="Use the server QR browser or hand off directly to the desktop browser",
    )


class AccountLoginSessionResponse(BaseModel):
    """Embedded QR login session payload."""

    session_id: str
    platform: str
    account_name: str
    status: str
    message: str
    qr_image_data_url: str = ""
    supported_embedded: bool = False
    poll_interval_ms: int = 2000
    account_id: Optional[str] = None


class AccountLoginSessionCancelResponse(BaseModel):
    """Response payload for cancelling an embedded QR login session."""

    success: bool
    message: str


class DesktopLoginHandoffResponse(BaseModel):
    """Short-lived one-time handoff used by the trusted desktop bridge."""

    session_id: str
    platform_key: str
    account_name: str
    handoff_token: str
    expires_in_seconds: int


class DesktopLoginCompleteRequest(BaseModel):
    """Storage state produced by the browser running on the user's PC."""

    handoff_token: str = Field(..., min_length=32, max_length=256)
    storage_state: Dict[str, Any]
