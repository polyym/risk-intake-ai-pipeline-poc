"""Tests for structured logging."""

import logging
from pathlib import Path
from unittest.mock import patch

from src.pipeline.logger import log_ai_call, log_stage, setup_logger


class TestSetupLogger:
    def test_creates_log_file(self, tmp_path):
        """setup_logger should create a timestamped log file."""
        logger = setup_logger(tmp_path)
        log_files = list(tmp_path.glob("pipeline_*.log"))
        assert len(log_files) == 1

    def test_returns_logger_with_handlers(self, tmp_path):
        """The logger should have both file and console handlers."""
        logger = setup_logger(tmp_path)
        assert len(logger.handlers) >= 2
        handler_types = {type(h) for h in logger.handlers}
        assert logging.FileHandler in handler_types
        assert logging.StreamHandler in handler_types

    def test_logger_level_always_debug(self, tmp_path):
        """The logger's own level should always be DEBUG to pass messages to file handler."""
        logger = setup_logger(tmp_path)
        assert logger.level == logging.DEBUG

    @patch.dict("os.environ", {"LOG_LEVEL": "WARNING"})
    def test_console_respects_log_level_env(self, tmp_path):
        """Console handler should use LOG_LEVEL from env, but file stays DEBUG."""
        # Reset handlers so a fresh logger is created
        logging.getLogger("intake_pipeline").handlers.clear()
        logger = setup_logger(tmp_path)

        file_handler = next(
            h for h in logger.handlers if isinstance(h, logging.FileHandler)
        )
        console_handler = next(
            h
            for h in logger.handlers
            if isinstance(h, logging.StreamHandler)
            and not isinstance(h, logging.FileHandler)
        )

        assert file_handler.level == logging.DEBUG
        assert console_handler.level == logging.WARNING

    def test_no_duplicate_handlers_on_repeated_calls(self, tmp_path):
        """Calling setup_logger twice should not add duplicate handlers."""
        logger1 = setup_logger(tmp_path)
        count1 = len(logger1.handlers)
        logger2 = setup_logger(tmp_path)
        count2 = len(logger2.handlers)
        assert logger1 is logger2
        assert count1 == count2


class TestLogStage:
    def test_success_logs_info(self, tmp_path):
        logger = setup_logger(tmp_path)
        # Should not raise
        log_stage(logger, "APP-001", "RISK_ASSESSMENT", "SUCCESS")

    def test_error_logs_error(self, tmp_path):
        logger = setup_logger(tmp_path)
        log_stage(logger, "APP-001", "RISK_ASSESSMENT", "PROCESSING_ERROR", "test detail")

    def test_skipped_logs_warning(self, tmp_path):
        logger = setup_logger(tmp_path)
        log_stage(logger, "APP-001", "INGEST", "SKIPPED", "empty description")


class TestLogAiCall:
    def test_logs_prompt_and_response(self, tmp_path):
        """AI call logs should be written at DEBUG level to the log file."""
        # Reset handlers
        logging.getLogger("intake_pipeline").handlers.clear()
        logger = setup_logger(tmp_path)
        log_ai_call(logger, "APP-001", "RISK_ASSESSMENT", "test prompt", "test response")

        log_file = list(tmp_path.glob("pipeline_*.log"))[0]
        content = log_file.read_text(encoding="utf-8")
        assert "test prompt" in content
        assert "test response" in content
