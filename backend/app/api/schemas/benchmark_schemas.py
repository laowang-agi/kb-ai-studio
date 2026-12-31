"""
Benchmark API schemas
"""

from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class AccountVideosRequest(BaseModel):
    """Request for fetching account videos."""

    url: str = Field(..., description="Homepage URL")
    cookie: Optional[str] = Field("", description="Douyin cookie string")
    max_pages: Optional[int] = Field(5, ge=1, le=20, description="Max pages, range 1-20")
    earliest_date: Optional[str] = Field(
        None,
        pattern=r"^\d{4}[-/]\d{2}[-/]\d{2}$",
        description="Earliest date (YYYY/MM/DD or YYYY-MM-DD)",
    )
    latest_date: Optional[str] = Field(
        None,
        pattern=r"^\d{4}[-/]\d{2}[-/]\d{2}$",
        description="Latest date (YYYY/MM/DD or YYYY-MM-DD)",
    )
    tab: Optional[Literal["post", "favorite"]] = Field(
        "post",
        description="Tab type: post or favorite",
    )


class VideoStatistics(BaseModel):
    digg_count: int = Field(0, description="Like count")
    comment_count: int = Field(0, description="Comment count")
    share_count: int = Field(0, description="Share count")
    play_count: int = Field(0, description="Play count")
    collect_count: int = Field(0, description="Collect count")


class AuthorInfo(BaseModel):
    sec_uid: str = Field("", description="Author sec_uid")
    nickname: str = Field("", description="Nickname")
    unique_id: str = Field("", description="Unique ID")
    avatar: str = Field("", description="Avatar URL")
    follower_count: int = Field(0, description="Follower count")


class VideoMediaInfo(BaseModel):
    duration: int = Field(0, description="Duration in ms")
    width: int = Field(0, description="Width")
    height: int = Field(0, description="Height")
    video_url: str = Field("", description="Video URL")
    cover_url: str = Field("", description="Cover URL")
    dynamic_cover_url: str = Field("", description="Dynamic cover URL")


class MusicInfo(BaseModel):
    id: str | int = Field("", description="Music ID")
    title: str = Field("", description="Music title")
    author: str = Field("", description="Music author")
    duration: int = Field(0, description="Duration in ms")
    play_url: str = Field("", description="Music play URL")


class VideoInfo(BaseModel):
    aweme_id: str = Field(..., description="Video ID")
    desc: str = Field("", description="Video description")
    create_time: int = Field(0, description="Create timestamp")
    create_date: str = Field("", description="Create date")
    statistics: VideoStatistics = Field(..., description="Statistics")
    author: AuthorInfo = Field(..., description="Author info")
    video: VideoMediaInfo = Field(..., description="Video media info")
    music: MusicInfo = Field(..., description="Music info")
    is_ads: bool = Field(False, description="Is ad")
    is_cloud_brand: bool = Field(False, description="Is cloud brand")


class AccountInfo(BaseModel):
    nickname: str = Field("", description="Nickname")
    unique_id: str = Field("", description="Unique ID")
    avatar: str = Field("", description="Avatar URL")
    follower_count: int = Field(0, description="Follower count")
    following_count: int = Field(0, description="Following count")
    total_favorited: int = Field(0, description="Total favorited")
    aweme_count: int = Field(0, description="Aweme count")


class AccountVideosResponse(BaseModel):
    success: bool = Field(..., description="Whether request is successful")
    account: Optional[AccountInfo] = Field(None, description="Account info")
    sec_user_id: str = Field("", description="Account sec_user_id")
    total_videos: int = Field(0, description="Total videos")
    videos: List[VideoInfo] = Field(default_factory=list, description="Video list")
    error: Optional[str] = Field(None, description="Error message")


class BenchmarkLibrary(BaseModel):
    id: str = Field(..., description="Library ID")
    name: str = Field(..., description="Library name")
    platform: str = Field("抖音", description="Platform name")
    sourceCreatorUrl: str = Field("", description="Source creator homepage URL")
    titles: List[str] = Field(default_factory=list, description="Collected video titles")
    updatedAt: str = Field("", description="Last update time string")


class BenchmarkLibraryListResponse(BaseModel):
    libraries: List[BenchmarkLibrary] = Field(default_factory=list, description="Benchmark library list")


class SaveBenchmarkLibraryRequest(BaseModel):
    library: BenchmarkLibrary = Field(..., description="Benchmark library payload")


class SaveBenchmarkLibraryResponse(BaseModel):
    success: bool = Field(..., description="Whether save succeeded")
    message: str = Field(..., description="Save result message")
    library: BenchmarkLibrary = Field(..., description="Saved library")


class DeleteBenchmarkLibraryResponse(BaseModel):
    success: bool = Field(..., description="Whether delete succeeded")
    message: str = Field(..., description="Delete result message")
