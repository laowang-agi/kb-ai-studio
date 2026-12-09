"""Schemas for the administrator model-provider balance overview."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ModelBalanceAmount(BaseModel):
    """One currency balance returned by a provider.

    Amounts intentionally remain strings so the API never introduces floating
    point rounding while relaying the provider's billing values.
    """

    model_config = ConfigDict(extra="forbid")

    currency: str
    total_balance: str
    granted_balance: str
    topped_up_balance: str


class ModelBalanceProvider(BaseModel):
    """Secret-free balance state for one server-side model provider."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    provider_name: str
    kind: Literal["text", "vision"]
    model: str
    configured: bool
    balance_query_supported: bool
    status: Literal["ok", "unconfigured", "unsupported", "error"]
    is_available: bool | None = None
    balances: list[ModelBalanceAmount] = Field(default_factory=list)
    message: str = ""
    checked_at: str
    console_url: str


class ModelBalancesResponse(BaseModel):
    """Administrator-only aggregate that tolerates per-provider failures."""

    model_config = ConfigDict(extra="forbid")

    checked_at: str
    cached: bool
    providers: list[ModelBalanceProvider] = Field(default_factory=list)
