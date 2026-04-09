"""Gemini API wrapper with retry logic and rate limiting.

Uses google-genai SDK with response_json_schema for structured output.
Retries on transient errors only; schema/validation failures are not
retried. The model name can be set in pipeline.yaml or overridden via
the GEMINI_MODEL env var.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import logging
import os
import re

from google import genai
from google.genai import types
from pydantic import BaseModel, ValidationError

from src.pipeline import logger as log_utils

DEFAULT_MODEL = "gemini-3-flash-preview"


@dataclass(frozen=True)
class ProcessingError:
    """Represents a failed AI processing attempt for a record."""

    application_id: str
    stage: str
    error: str


class DailyQuotaExhausted(Exception):
    """Raised when the API quota is exhausted.

    Signals the pipeline to stop processing and save checkpoint
    rather than burning retries against a hard cap.
    """


def get_client() -> genai.Client:
    """Create a Gemini API client from the environment variable.

    Returns:
        A configured genai.Client instance with a request timeout.

    Raises:
        RuntimeError: If GEMINI_API_KEY is not set or is the placeholder value.
    """
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key or api_key == "your_api_key_here":
        raise RuntimeError(
            "GEMINI_API_KEY not set. "
            "Copy .env.example to .env and add your key."
        )
    timeout_ms = int(os.getenv("GEMINI_TIMEOUT_SECONDS", "60")) * 1000
    return genai.Client(api_key=api_key, http_options={"timeout": timeout_ms})


# Patterns match HTTP status codes that are NOT embedded inside identifiers
# like "APP-429" or numbers like "50000000". The code must be preceded by
# a non-alphanumeric/non-hyphen character (or start of string) and followed
# by a non-digit (or end of string).
_STATUS_429_RE = re.compile(r"(?<![A-Za-z0-9\-])429(?![0-9])")
_STATUS_5XX_RE = re.compile(r"(?<![A-Za-z0-9\-])(?:500|502|503|504)(?![0-9])")


def _is_rate_limit_error(error_str: str) -> bool:
    """Check if an error string indicates a rate limit (429) response."""
    return bool(_STATUS_429_RE.search(error_str))


def _is_quota_exhausted_error(error_str: str) -> bool:
    """Check if a 429 is specifically a RESOURCE_EXHAUSTED error."""
    return (
        bool(_STATUS_429_RE.search(error_str))
        and "RESOURCE_EXHAUSTED" in error_str
    )


def _is_server_error(error_str: str) -> bool:
    """Check if an error string indicates a transient 5xx error."""
    return bool(_STATUS_5XX_RE.search(error_str))


async def call_gemini(
    client: genai.Client,
    system_prompt: str,
    user_prompt: str,
    schema: type[BaseModel],
    application_id: str,
    stage: str,
    logger: logging.Logger,
    model: str | None = None,
) -> BaseModel | ProcessingError:
    """Call Gemini with structured JSON output and retry on transient errors.

    Args:
        client: The Gemini API client.
        system_prompt: The system instruction for the model.
        user_prompt: The per-record user content.
        schema: The Pydantic model class to validate the response against.
        application_id: The current record's ID (for logging).
        stage: The pipeline stage name (for logging).
        logger: The pipeline logger.
        model: Gemini model name (from config). Falls back to GEMINI_MODEL
               env var, then DEFAULT_MODEL.

    Returns:
        The validated Pydantic model instance on success,
        or a ProcessingError.

    Raises:
        DailyQuotaExhausted: If the API quota appears exhausted
            (3+ consecutive RESOURCE_EXHAUSTED 429s).
    """
    max_retries = int(os.getenv("MAX_RETRIES", "5"))
    rate_limit = float(os.getenv("RATE_LIMIT_SECONDS", "0.1"))
    model_name = model or os.getenv("GEMINI_MODEL", DEFAULT_MODEL)

    consecutive_429s = 0

    for attempt in range(1, max_retries + 1):
        # Rate limit between API calls (retries use their own backoff)
        if attempt == 1:
            await asyncio.sleep(rate_limit)

        try:
            response = await client.aio.models.generate_content(
                model=model_name,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    response_mime_type="application/json",
                    response_json_schema=schema.model_json_schema(),
                ),
            )

            # Guard against blocked or empty responses — Gemini may return
            # None text when safety filters trigger or the response is empty.
            raw_text = response.text
            if raw_text is None:
                error_msg = (
                    "Gemini returned empty/blocked response"
                    " (text is None)"
                )
                log_utils.log_stage(
                    logger, application_id, stage,
                    "PROCESSING_ERROR", error_msg,
                )
                return ProcessingError(
                    application_id, stage, error_msg,
                )

            log_utils.log_ai_call(
                logger, application_id, stage,
                user_prompt, raw_text,
            )

            # Parse and validate with Pydantic
            result = schema.model_validate_json(raw_text)
            log_utils.log_stage(logger, application_id, stage, "SUCCESS")
            return result

        except ValidationError as e:
            # Pydantic validation failure — do not retry
            error_msg = f"Pydantic validation failed: {e}"
            log_utils.log_stage(
                logger, application_id, stage,
                "PROCESSING_ERROR", error_msg,
            )
            return ProcessingError(
                application_id, stage, error_msg,
            )

        except json.JSONDecodeError as e:
            # JSON parse failure — do not retry
            error_msg = f"JSON parse failed: {e}"
            log_utils.log_stage(
                logger, application_id, stage,
                "PROCESSING_ERROR", error_msg,
            )
            return ProcessingError(
                application_id, stage, error_msg,
            )

        except Exception as e:
            error_str = str(e)
            is_rate = _is_rate_limit_error(error_str)
            is_server = _is_server_error(error_str)

            if _is_quota_exhausted_error(error_str):
                consecutive_429s += 1
            else:
                consecutive_429s = 0

            # If we've seen 3+ consecutive 429s, the quota is likely exhausted.
            # Stop the pipeline so it can checkpoint and resume later.
            if consecutive_429s >= 3:
                logger.error(
                    "[%s] %s | Quota appears exhausted — "
                    "stopping pipeline to save progress.",
                    application_id,
                    stage,
                )
                raise DailyQuotaExhausted(
                    f"Quota exhausted at {application_id} {stage}"
                )

            if (is_rate or is_server) and attempt < max_retries:
                backoff = 2 * attempt if is_rate else 2 ** (attempt - 1)
                logger.warning(
                    "[%s] %s | Attempt %d failed (%s), retrying in %ds...",
                    application_id,
                    stage,
                    attempt,
                    error_str[:100],
                    backoff,
                )
                await asyncio.sleep(backoff)
                continue

            # Non-retryable error or all retries exhausted
            error_msg = (
                f"API error (attempt {attempt}/{max_retries})"
                f": {error_str[:200]}"
            )
            log_utils.log_stage(
                logger, application_id, stage,
                "PROCESSING_ERROR", error_msg,
            )
            return ProcessingError(
                application_id, stage, error_msg,
            )

    # Should not reach here, but just in case
    return ProcessingError(application_id, stage, "All retries exhausted")
