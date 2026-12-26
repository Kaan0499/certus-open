"""Features endpoint response model (self-describing API contract).

Makes ``GET /api/v1/features`` self-describing in the OpenAPI schema instead of
an undocumented ``{}``: the effective flag map plus the instance's demo mode.
Mirrors the frontend ``FeaturesResponse`` in ``app/web/src/api/types.ts``.
"""

from __future__ import annotations

from pydantic import BaseModel


class FeatureFlagState(BaseModel):
    """Effective value of one flag for the requesting viewer."""

    enabled: bool
    description: str | None = None


class FeaturesResponse(BaseModel):
    """Effective flags for the caller plus the app-level demo-mode marker."""

    flags: dict[str, FeatureFlagState]
    demo_mode: bool = False
