"""Structured logging for the Risk Intake AI Pipeline.

Each pipeline run writes a timestamped log file to logs/. The Rich
console shows a clean live summary; the log file captures everything
(including DEBUG-level audit trail entries regardless of LOG_LEVEL).
"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from pathlib import Path


def setup_logger(log_dir: str | Path = "logs") -> logging.Logger:
    """Create and configure the pipeline logger.

    The file handler always captures DEBUG-level messages (required for the
    compliance audit trail). The console handler respects LOG_LEVEL from .env.

    Args:
        log_dir: Directory to write log files to.

    Returns:
        A configured logging.Logger instance.
    """
    log_path = Path(log_dir)
    log_path.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_file = log_path / f"pipeline_{timestamp}.log"

    logger = logging.getLogger("intake_pipeline")

    # Logger gate must be DEBUG so file handler receives all messages,
    # regardless of the user-configured LOG_LEVEL (which only affects console).
    logger.setLevel(logging.DEBUG)

    # Avoid duplicate handlers on repeated calls
    if logger.handlers:
        return logger

    # File handler — always captures everything (audit trail)
    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_fmt = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler.setFormatter(file_fmt)
    logger.addHandler(file_handler)

    # Console handler — respects LOG_LEVEL from .env
    console_level = os.getenv("LOG_LEVEL", "INFO").upper()
    console_handler = logging.StreamHandler()
    console_handler.setLevel(getattr(logging, console_level, logging.INFO))
    console_fmt = logging.Formatter("%(levelname)-8s | %(message)s")
    console_handler.setFormatter(console_fmt)
    logger.addHandler(console_handler)

    logger.info("Pipeline log started: %s", log_file)
    return logger


def log_stage(
    logger: logging.Logger,
    record_id: str,
    stage: str,
    outcome: str,
    detail: str = "",
) -> None:
    """Log a pipeline stage event with structured fields.

    Args:
        logger: The pipeline logger.
        record_id: The record being processed.
        stage: Pipeline stage name.
        outcome: Result (SUCCESS, SKIPPED, PROCESSING_ERROR).
        detail: Optional additional context.
    """
    msg = f"[{record_id}] {stage} -> {outcome}"
    if detail:
        msg += f" | {detail}"

    if outcome == "PROCESSING_ERROR":
        logger.error(msg)
    elif outcome == "SKIPPED":
        logger.warning(msg)
    else:
        logger.info(msg)


def log_ai_call(
    logger: logging.Logger,
    record_id: str,
    stage: str,
    prompt: str,
    response: str,
) -> None:
    """Log the raw prompt and response for an AI call (audit trail).

    Logged at DEBUG level — always captured by the file handler, hidden
    from the console unless LOG_LEVEL=DEBUG.

    Args:
        logger: The pipeline logger.
        record_id: The record being processed.
        stage: Pipeline stage name.
        prompt: The user prompt sent to the model.
        response: The raw response text from the model.
    """
    logger.debug("[%s] %s PROMPT:\n%s", record_id, stage, prompt)
    logger.debug("[%s] %s RESPONSE:\n%s", record_id, stage, response)
