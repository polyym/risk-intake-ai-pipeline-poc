"""Tests for the Gemini AI client wrapper — all calls mocked."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.pipeline.ai_client import (
    DailyQuotaExhausted,
    ProcessingError,
    call_gemini,
    get_client,
)
from src.pipeline.models import OnboardingSummary, RiskAssessment


@pytest.fixture
def mock_client():
    client = MagicMock()
    client.aio.models.generate_content = AsyncMock()
    return client


def _make_response(text: str) -> MagicMock:
    """Create a mock Gemini response object."""
    resp = MagicMock()
    resp.text = text
    return resp


class TestCallGeminiRiskAssessment:
    """Tests using RiskAssessment as the output schema."""

    @patch.dict("os.environ", {"MAX_RETRIES": "3", "RATE_LIMIT_SECONDS": "0"})
    async def test_successful_call(self, mock_client, mock_responses, logger):
        response_data = mock_responses["risk_assessment"]["APP-MOCK-001"]
        mock_client.aio.models.generate_content.return_value = (
            _make_response(json.dumps(response_data))
        )

        result = await call_gemini(
            client=mock_client,
            system_prompt="test system",
            user_prompt="test user",
            schema=RiskAssessment,
            application_id="APP-MOCK-001",
            stage="RISK_ASSESSMENT",
            logger=logger,
        )

        assert isinstance(result, RiskAssessment)
        assert result.risk_level == "LOW"
        assert result.application_id == "APP-MOCK-001"

    @patch.dict("os.environ", {"MAX_RETRIES": "3", "RATE_LIMIT_SECONDS": "0"})
    async def test_critical_risk_response(self, mock_client, mock_responses, logger):
        response_data = mock_responses["risk_assessment"]["APP-MOCK-002"]
        mock_client.aio.models.generate_content.return_value = (
            _make_response(json.dumps(response_data))
        )

        result = await call_gemini(
            client=mock_client,
            system_prompt="test system",
            user_prompt="test user",
            schema=RiskAssessment,
            application_id="APP-MOCK-002",
            stage="RISK_ASSESSMENT",
            logger=logger,
        )

        assert isinstance(result, RiskAssessment)
        assert result.risk_level == "CRITICAL"
        assert len(result.compliance_flags) == 6


class TestCallGeminiOnboardingSummary:
    """Tests using OnboardingSummary as the output schema."""

    @patch.dict("os.environ", {"MAX_RETRIES": "3", "RATE_LIMIT_SECONDS": "0"})
    async def test_successful_onboarding_call(self, mock_client, mock_responses, logger):
        response_data = mock_responses["onboarding_summary"]["APP-MOCK-001"]
        mock_client.aio.models.generate_content.return_value = (
            _make_response(json.dumps(response_data))
        )

        result = await call_gemini(
            client=mock_client,
            system_prompt="test system",
            user_prompt="test user",
            schema=OnboardingSummary,
            application_id="APP-MOCK-001",
            stage="ONBOARDING_SUMMARY",
            logger=logger,
        )

        assert isinstance(result, OnboardingSummary)
        assert result.complexity == "STANDARD"
        assert result.estimated_onboarding_days == 5
        assert result.client_name == "Northstar County Teachers Pension"


class TestRetryLogic:
    """Tests for the retry and error handling logic."""

    @patch.dict("os.environ", {"MAX_RETRIES": "3", "RATE_LIMIT_SECONDS": "0"})
    async def test_retry_on_429(self, mock_client, logger):
        response_data = {
            "application_id": "APP-001",
            "risk_level": "LOW",
            "compliance_flags": [],
            "reasoning": "No flags.",
            "recommended_action": "Standard CDD.",
        }
        mock_client.aio.models.generate_content.side_effect = [
            Exception("429 RESOURCE_EXHAUSTED"),
            _make_response(json.dumps(response_data)),
        ]

        result = await call_gemini(
            client=mock_client,
            system_prompt="test",
            user_prompt="test",
            schema=RiskAssessment,
            application_id="APP-001",
            stage="RISK_ASSESSMENT",
            logger=logger,
        )

        assert isinstance(result, RiskAssessment)
        assert mock_client.aio.models.generate_content.call_count == 2

    @patch.dict("os.environ", {"MAX_RETRIES": "3", "RATE_LIMIT_SECONDS": "0"})
    async def test_retry_on_500(self, mock_client, logger):
        response_data = {
            "application_id": "APP-001",
            "risk_level": "LOW",
            "compliance_flags": [],
            "reasoning": "No flags.",
            "recommended_action": "Standard CDD.",
        }
        mock_client.aio.models.generate_content.side_effect = [
            Exception("500 Internal Server Error"),
            Exception("503 Service Unavailable"),
            _make_response(json.dumps(response_data)),
        ]

        result = await call_gemini(
            client=mock_client,
            system_prompt="test",
            user_prompt="test",
            schema=RiskAssessment,
            application_id="APP-001",
            stage="RISK_ASSESSMENT",
            logger=logger,
        )

        assert isinstance(result, RiskAssessment)
        assert mock_client.aio.models.generate_content.call_count == 3

    @patch.dict("os.environ", {"MAX_RETRIES": "3", "RATE_LIMIT_SECONDS": "0"})
    async def test_retry_on_504(self, mock_client, logger):
        response_data = {
            "application_id": "APP-001",
            "risk_level": "LOW",
            "compliance_flags": [],
            "reasoning": "No flags.",
            "recommended_action": "Standard CDD.",
        }
        mock_client.aio.models.generate_content.side_effect = [
            Exception("504 DEADLINE_EXCEEDED"),
            _make_response(json.dumps(response_data)),
        ]

        result = await call_gemini(
            client=mock_client,
            system_prompt="test",
            user_prompt="test",
            schema=RiskAssessment,
            application_id="APP-001",
            stage="RISK_ASSESSMENT",
            logger=logger,
        )

        assert isinstance(result, RiskAssessment)
        assert mock_client.aio.models.generate_content.call_count == 2

    @patch.dict("os.environ", {"MAX_RETRIES": "3", "RATE_LIMIT_SECONDS": "0"})
    async def test_no_retry_on_400(self, mock_client, logger):
        mock_client.aio.models.generate_content.side_effect = Exception(
            "400 Bad Request: invalid schema"
        )

        result = await call_gemini(
            client=mock_client,
            system_prompt="test",
            user_prompt="test",
            schema=RiskAssessment,
            application_id="APP-001",
            stage="RISK_ASSESSMENT",
            logger=logger,
        )

        assert isinstance(result, ProcessingError)
        assert mock_client.aio.models.generate_content.call_count == 1

    @patch.dict("os.environ", {"MAX_RETRIES": "3", "RATE_LIMIT_SECONDS": "0"})
    async def test_all_retries_exhausted(self, mock_client, logger):
        mock_client.aio.models.generate_content.side_effect = Exception(
            "500 Internal Server Error"
        )

        result = await call_gemini(
            client=mock_client,
            system_prompt="test",
            user_prompt="test",
            schema=RiskAssessment,
            application_id="APP-001",
            stage="RISK_ASSESSMENT",
            logger=logger,
        )

        assert isinstance(result, ProcessingError)
        assert mock_client.aio.models.generate_content.call_count == 3

    @patch.dict("os.environ", {"MAX_RETRIES": "3", "RATE_LIMIT_SECONDS": "0"})
    async def test_json_parse_failure(self, mock_client, logger):
        mock_client.aio.models.generate_content.return_value = (
            _make_response("this is not json")
        )

        result = await call_gemini(
            client=mock_client,
            system_prompt="test",
            user_prompt="test",
            schema=RiskAssessment,
            application_id="APP-001",
            stage="RISK_ASSESSMENT",
            logger=logger,
        )

        assert isinstance(result, ProcessingError)
        assert mock_client.aio.models.generate_content.call_count == 1

    @patch.dict("os.environ", {"MAX_RETRIES": "3", "RATE_LIMIT_SECONDS": "0"})
    async def test_pydantic_validation_failure(self, mock_client, logger):
        invalid_data = {
            "application_id": "APP-001",
            "risk_level": "INVALID_LEVEL",
            "compliance_flags": [],
            "reasoning": "Test.",
            "recommended_action": "Test.",
        }
        mock_client.aio.models.generate_content.return_value = (
            _make_response(json.dumps(invalid_data))
        )

        result = await call_gemini(
            client=mock_client,
            system_prompt="test",
            user_prompt="test",
            schema=RiskAssessment,
            application_id="APP-001",
            stage="RISK_ASSESSMENT",
            logger=logger,
        )

        assert isinstance(result, ProcessingError)
        assert "Pydantic validation failed" in result.error
        assert mock_client.aio.models.generate_content.call_count == 1


class TestDailyQuotaExhausted:
    """Tests for the daily quota detection and early-exit logic."""

    @patch.dict("os.environ", {"MAX_RETRIES": "5", "RATE_LIMIT_SECONDS": "0"})
    async def test_three_consecutive_429s_raises_quota_exhausted(self, mock_client, logger):
        """3+ consecutive 429 RESOURCE_EXHAUSTED errors should raise DailyQuotaExhausted."""
        mock_client.aio.models.generate_content.side_effect = Exception(
            "429 RESOURCE_EXHAUSTED"
        )

        with pytest.raises(DailyQuotaExhausted):
            await call_gemini(
                client=mock_client,
                system_prompt="test",
                user_prompt="test",
                schema=RiskAssessment,
                application_id="APP-001",
                stage="RISK_ASSESSMENT",
                logger=logger,
            )

    @patch.dict("os.environ", {"MAX_RETRIES": "5", "RATE_LIMIT_SECONDS": "0"})
    async def test_non_consecutive_429s_do_not_raise(self, mock_client, logger):
        """429s interleaved with other errors should not trigger quota exhaustion."""
        response_data = {
            "application_id": "APP-001",
            "risk_level": "LOW",
            "compliance_flags": [],
            "reasoning": "No flags.",
            "recommended_action": "Standard CDD.",
        }
        mock_client.aio.models.generate_content.side_effect = [
            Exception("429 RESOURCE_EXHAUSTED"),
            Exception("503 Service Unavailable"),  # Resets consecutive counter
            Exception("429 RESOURCE_EXHAUSTED"),
            _make_response(json.dumps(response_data)),
        ]

        result = await call_gemini(
            client=mock_client,
            system_prompt="test",
            user_prompt="test",
            schema=RiskAssessment,
            application_id="APP-001",
            stage="RISK_ASSESSMENT",
            logger=logger,
        )

        assert isinstance(result, RiskAssessment)

    @patch.dict("os.environ", {"MAX_RETRIES": "5", "RATE_LIMIT_SECONDS": "0"})
    async def test_429_without_resource_exhausted_does_not_trigger_quota(self, mock_client, logger):
        """429 errors without RESOURCE_EXHAUSTED text should not count towards quota detection."""
        response_data = {
            "application_id": "APP-001",
            "risk_level": "LOW",
            "compliance_flags": [],
            "reasoning": "No flags.",
            "recommended_action": "Standard CDD.",
        }
        mock_client.aio.models.generate_content.side_effect = [
            Exception("429 Too Many Requests"),
            Exception("429 Too Many Requests"),
            Exception("429 Too Many Requests"),
            _make_response(json.dumps(response_data)),
        ]

        result = await call_gemini(
            client=mock_client,
            system_prompt="test",
            user_prompt="test",
            schema=RiskAssessment,
            application_id="APP-001",
            stage="RISK_ASSESSMENT",
            logger=logger,
        )

        # Should NOT raise DailyQuotaExhausted — these are plain rate limit 429s
        assert isinstance(result, RiskAssessment)


class TestGetClient:
    """Tests for API client initialization."""

    @patch.dict("os.environ", {"GEMINI_API_KEY": "test-key-123"})
    @patch("src.pipeline.ai_client.genai.Client")
    def test_get_client_with_valid_key(self, mock_genai_client):
        """get_client should create a Client with API key and timeout."""
        client = get_client()
        mock_genai_client.assert_called_once_with(
            api_key="test-key-123",
            http_options={"timeout": 60000},
        )

    @patch.dict("os.environ", {"GEMINI_API_KEY": "test-key-123", "GEMINI_TIMEOUT_SECONDS": "30"})
    @patch("src.pipeline.ai_client.genai.Client")
    def test_get_client_custom_timeout(self, mock_genai_client):
        """get_client should respect GEMINI_TIMEOUT_SECONDS env var."""
        client = get_client()
        mock_genai_client.assert_called_once_with(
            api_key="test-key-123",
            http_options={"timeout": 30000},
        )

    @patch.dict("os.environ", {}, clear=True)
    def test_get_client_missing_key_raises(self):
        """get_client should raise RuntimeError when GEMINI_API_KEY is unset."""
        # Remove the key entirely
        import os
        os.environ.pop("GEMINI_API_KEY", None)
        with pytest.raises(RuntimeError, match="GEMINI_API_KEY not set"):
            get_client()

    @patch.dict("os.environ", {"GEMINI_API_KEY": "your_api_key_here"})
    def test_get_client_placeholder_key_raises(self):
        """get_client should reject the placeholder value from .env.example."""
        with pytest.raises(RuntimeError, match="GEMINI_API_KEY not set"):
            get_client()


class TestErrorDetection:
    """Tests for the regex-based HTTP error detection."""

    def test_429_in_standard_error_message(self):
        from src.pipeline.ai_client import _is_rate_limit_error
        assert _is_rate_limit_error("429 RESOURCE_EXHAUSTED")
        assert _is_rate_limit_error("429 Too Many Requests")
        assert _is_rate_limit_error("Error: 429 rate limit exceeded")

    def test_429_in_application_id_is_not_rate_limit(self):
        from src.pipeline.ai_client import _is_rate_limit_error
        assert not _is_rate_limit_error("Processing APP-429 failed")
        assert not _is_rate_limit_error("Record APP-2025-429 error")

    def test_500_in_standard_error_message(self):
        from src.pipeline.ai_client import _is_server_error
        assert _is_server_error("500 Internal Server Error")
        assert _is_server_error("503 Service Unavailable")
        assert _is_server_error("502 Bad Gateway")
        assert _is_server_error("504 DEADLINE_EXCEEDED")

    def test_500_in_large_number_is_not_server_error(self):
        from src.pipeline.ai_client import _is_server_error
        assert not _is_server_error("AUM is 50000000")
        assert not _is_server_error("Processing APP-500 failed")

    def test_quota_exhausted_detection(self):
        from src.pipeline.ai_client import _is_quota_exhausted_error
        assert _is_quota_exhausted_error("429 RESOURCE_EXHAUSTED")
        assert not _is_quota_exhausted_error("429 Too Many Requests")
        assert not _is_quota_exhausted_error("RESOURCE_EXHAUSTED without status")


class TestBlockedResponse:
    """Tests for blocked/empty Gemini response handling."""

    @patch.dict("os.environ", {"MAX_RETRIES": "3", "RATE_LIMIT_SECONDS": "0"})
    async def test_none_response_text_returns_processing_error(self, mock_client, logger):
        """When response.text is None (blocked by safety), should return ProcessingError."""
        resp = MagicMock()
        resp.text = None
        mock_client.aio.models.generate_content.return_value = resp

        result = await call_gemini(
            client=mock_client,
            system_prompt="test",
            user_prompt="test",
            schema=RiskAssessment,
            application_id="APP-001",
            stage="RISK_ASSESSMENT",
            logger=logger,
        )

        assert isinstance(result, ProcessingError)
        assert "empty/blocked" in result.error
        assert mock_client.aio.models.generate_content.call_count == 1
