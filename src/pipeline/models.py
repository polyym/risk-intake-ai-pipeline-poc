"""Pydantic schemas for the Risk Intake AI Pipeline.

These models define the structured output that the AI produces at
each stage. The default schemas are configured for financial-services
client risk assessment. To adapt the pipeline to a different domain,
edit the models below and update pipeline.yaml accordingly.

Design notes:
- All fields are required (no Optional) because Gemini may omit
  optional fields entirely, causing silent data loss.
- No extra="forbid" because Gemini's JSON output sometimes
  includes extra keys that would cause validation errors.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


# ── Input Record ─────────────────────────────────────────────────────


class ClientApplication(BaseModel):
    """The input record parsed from each CSV row."""

    application_id: str
    client_name: str
    client_type: str
    requested_services: str
    estimated_aum: int
    submission_date: str
    status: str
    description: str


# ── Stage 1: Risk Assessment ────────────────────────────────────────


class RiskFlag(BaseModel):
    """A single compliance concern with a short label and evidence."""

    flag: str
    detail: str


class RiskAssessment(BaseModel):
    """Stage 1 output — risk evaluation with severity and reasoning."""

    application_id: str
    risk_level: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    compliance_flags: list[RiskFlag]
    reasoning: str
    recommended_action: str


# ── Stage 2: Action Summary ─────────────────────────────────────────


class OnboardingSummary(BaseModel):
    """Stage 2 output — actionable onboarding plan for the ops team."""

    application_id: str
    client_name: str
    summary: str
    complexity: Literal["STANDARD", "MODERATE", "COMPLEX"]
    key_requirements: list[str]
    estimated_onboarding_days: int
    next_steps: list[str]
    risk_level: str


# ── Combined Result ──────────────────────────────────────────────────


class EnrichedResult(BaseModel):
    """The full pipeline output for a single record."""

    application: ClientApplication
    risk_assessment: RiskAssessment
    onboarding_summary: OnboardingSummary


# ── Model Registry ──────────────────────────────────────────────────
#
# Maps string names (used in pipeline.yaml) to actual Pydantic classes.
# When adapting to a new domain, add your new model classes here.

MODEL_REGISTRY: dict[str, type[BaseModel]] = {
    "ClientApplication": ClientApplication,
    "RiskAssessment": RiskAssessment,
    "OnboardingSummary": OnboardingSummary,
    "EnrichedResult": EnrichedResult,
}
