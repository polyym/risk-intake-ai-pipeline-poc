"""Tests for Pydantic schema validation."""

import pytest
from pydantic import ValidationError

from src.pipeline.models import (
    ClientApplication,
    EnrichedResult,
    OnboardingSummary,
    RiskAssessment,
    RiskFlag,
)


class TestClientApplication:
    def test_valid_application(self):
        app = ClientApplication(
            application_id="APP-001",
            client_name="Test Corp",
            client_type="Corporate",
            requested_services="Wealth Management",
            estimated_aum=1000000,
            submission_date="2026-01-01",
            status="New",
            description="A test application.",
        )
        assert app.application_id == "APP-001"
        assert app.estimated_aum == 1000000

    def test_missing_required_field(self):
        with pytest.raises(ValidationError):
            ClientApplication(
                application_id="APP-001",
                client_name="Test Corp",
                # missing client_type and other fields
            )

    def test_aum_coercion_from_string(self):
        app = ClientApplication(
            application_id="APP-001",
            client_name="Test Corp",
            client_type="Corporate",
            requested_services="Wealth Management",
            estimated_aum="1000000",  # String should coerce to int
            submission_date="2026-01-01",
            status="New",
            description="A test application.",
        )
        assert app.estimated_aum == 1000000


class TestRiskAssessment:
    def test_valid_risk_assessment(self):
        ra = RiskAssessment(
            application_id="APP-001",
            risk_level="LOW",
            compliance_flags=[],
            reasoning="No flags identified.",
            recommended_action="Proceed with standard CDD.",
        )
        assert ra.risk_level == "LOW"

    def test_with_flags(self):
        ra = RiskAssessment(
            application_id="APP-001",
            risk_level="CRITICAL",
            compliance_flags=[
                RiskFlag(flag="Opaque ownership", detail="BVI entity with nominee director."),
                RiskFlag(flag="Undocumented source of funds", detail="No financials provided."),
            ],
            reasoning="Multiple red flags across dimensions.",
            recommended_action="Escalate to CCO.",
        )
        assert len(ra.compliance_flags) == 2
        assert ra.compliance_flags[0].flag == "Opaque ownership"

    def test_invalid_risk_level(self):
        with pytest.raises(ValidationError):
            RiskAssessment(
                application_id="APP-001",
                risk_level="UNKNOWN",  # Not in Literal
                compliance_flags=[],
                reasoning="Test.",
                recommended_action="Test.",
            )


class TestOnboardingSummary:
    def test_valid_summary(self):
        summary = OnboardingSummary(
            application_id="APP-001",
            client_name="Test Corp",
            summary="A standard onboarding.",
            complexity="STANDARD",
            key_requirements=["Verify signatory list", "Prepare IMA"],
            estimated_onboarding_days=5,
            next_steps=["Schedule intro call", "Prepare agreement"],
            risk_level="LOW",
        )
        assert summary.complexity == "STANDARD"
        assert summary.estimated_onboarding_days == 5

    def test_invalid_complexity(self):
        with pytest.raises(ValidationError):
            OnboardingSummary(
                application_id="APP-001",
                client_name="Test Corp",
                summary="A test.",
                complexity="EASY",  # Not in Literal
                key_requirements=[],
                estimated_onboarding_days=5,
                next_steps=[],
                risk_level="LOW",
            )


class TestEnrichedResult:
    def test_valid_enriched_result(self):
        app = ClientApplication(
            application_id="APP-001",
            client_name="Test Corp",
            client_type="Corporate",
            requested_services="Wealth Management",
            estimated_aum=1000000,
            submission_date="2026-01-01",
            status="New",
            description="A test application.",
        )
        risk = RiskAssessment(
            application_id="APP-001",
            risk_level="LOW",
            compliance_flags=[],
            reasoning="No flags.",
            recommended_action="Standard CDD.",
        )
        onboarding = OnboardingSummary(
            application_id="APP-001",
            client_name="Test Corp",
            summary="Standard onboarding.",
            complexity="STANDARD",
            key_requirements=["Verify signatories"],
            estimated_onboarding_days=5,
            next_steps=["Schedule call"],
            risk_level="LOW",
        )
        result = EnrichedResult(
            application=app,
            risk_assessment=risk,
            onboarding_summary=onboarding,
        )
        assert result.application.application_id == "APP-001"
        assert result.risk_assessment.risk_level == "LOW"
