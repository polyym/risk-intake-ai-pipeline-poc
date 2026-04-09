"""Tests for CSV ingestion and validation."""

from pathlib import Path

import pytest

from src.pipeline.ingest import ingest, read_csv, validate_columns, validate_records


# ── Default config values for tests ──────────────────────────────────

REQUIRED_COLUMNS = [
    "application_id",
    "client_name",
    "client_type",
    "requested_services",
    "estimated_aum",
    "submission_date",
    "status",
    "description",
]

VALIDATIONS = {
    "client_name": "not_empty",
    "description": "not_empty",
    "estimated_aum": "numeric",
}


def _write_csv(content: str, tmp_path: Path, filename: str = "test.csv") -> Path:
    """Helper to write CSV content to a temp file."""
    path = tmp_path / filename
    path.write_text(content, encoding="utf-8")
    return path


VALID_CSV = """\
application_id,client_name,client_type,requested_services,estimated_aum,submission_date,status,description
APP-001,Test Corp,Corporate,Wealth Management,1000000,2026-01-01,New,A test client application.
APP-002,Jane Doe,Individual,Portfolio Management,500000,2026-01-02,New,Another test application.
"""

MISSING_COLUMNS_CSV = """\
application_id,client_name,client_type
APP-001,Test Corp,Corporate
"""

BOM_CSV = "\ufeff" + VALID_CSV

EMPTY_NAME_CSV = """\
application_id,client_name,client_type,requested_services,estimated_aum,submission_date,status,description
APP-001,,Corporate,Wealth Management,1000000,2026-01-01,New,A test client.
APP-002,Jane Doe,Individual,Portfolio Management,500000,2026-01-02,New,Another test.
"""

EMPTY_DESCRIPTION_CSV = """\
application_id,client_name,client_type,requested_services,estimated_aum,submission_date,status,description
APP-001,Test Corp,Corporate,Wealth Management,1000000,2026-01-01,New,
APP-002,Jane Doe,Individual,Portfolio Management,500000,2026-01-02,New,Valid description.
"""

BAD_AUM_CSV = """\
application_id,client_name,client_type,requested_services,estimated_aum,submission_date,status,description
APP-001,Test Corp,Corporate,Wealth Management,not_a_number,2026-01-01,New,A test client.
APP-002,Jane Doe,Individual,Portfolio Management,500000,2026-01-02,New,Another test.
"""

DUPLICATE_ID_CSV = """\
application_id,client_name,client_type,requested_services,estimated_aum,submission_date,status,description
APP-001,Test Corp,Corporate,Wealth Management,1000000,2026-01-01,New,First record.
APP-001,Duplicate Corp,Corporate,Wealth Management,2000000,2026-01-02,New,Duplicate record.
APP-002,Jane Doe,Individual,Portfolio Management,500000,2026-01-03,New,Unique record.
"""


class TestReadCsv:
    def test_reads_valid_csv(self, tmp_path, logger):
        path = _write_csv(VALID_CSV, tmp_path)
        df = read_csv(path, logger)
        assert len(df) == 2
        assert "application_id" in df.columns

    def test_handles_bom(self, tmp_path, logger):
        path = _write_csv(BOM_CSV, tmp_path)
        df = read_csv(path, logger)
        assert len(df) == 2
        assert "application_id" in df.columns

    def test_file_not_found(self, logger):
        with pytest.raises(FileNotFoundError):
            read_csv("/nonexistent/path.csv", logger)


class TestValidateColumns:
    def test_valid_columns_pass(self, tmp_path, logger):
        path = _write_csv(VALID_CSV, tmp_path)
        df = read_csv(path, logger)
        validate_columns(df, REQUIRED_COLUMNS)  # Should not raise

    def test_missing_columns_raise(self, tmp_path, logger):
        path = _write_csv(MISSING_COLUMNS_CSV, tmp_path)
        df = read_csv(path, logger)
        with pytest.raises(ValueError, match="Missing required columns"):
            validate_columns(df, REQUIRED_COLUMNS)


class TestValidateRecords:
    def test_valid_records(self, tmp_path, logger):
        path = _write_csv(VALID_CSV, tmp_path)
        df = read_csv(path, logger)
        valid, skipped = validate_records(
            df, logger, validations=VALIDATIONS
        )
        assert len(valid) == 2
        assert len(skipped) == 0

    def test_empty_client_name_skipped(self, tmp_path, logger):
        path = _write_csv(EMPTY_NAME_CSV, tmp_path)
        df = read_csv(path, logger)
        valid, skipped = validate_records(
            df, logger, validations=VALIDATIONS
        )
        assert len(valid) == 1
        assert len(skipped) == 1
        assert "Empty client_name" in skipped[0]["skip_reason"]

    def test_empty_description_skipped(self, tmp_path, logger):
        path = _write_csv(EMPTY_DESCRIPTION_CSV, tmp_path)
        df = read_csv(path, logger)
        valid, skipped = validate_records(
            df, logger, validations=VALIDATIONS
        )
        assert len(valid) == 1
        assert len(skipped) == 1
        assert "Empty description" in skipped[0]["skip_reason"]

    def test_non_numeric_aum_skipped(self, tmp_path, logger):
        path = _write_csv(BAD_AUM_CSV, tmp_path)
        df = read_csv(path, logger)
        valid, skipped = validate_records(
            df, logger, validations=VALIDATIONS
        )
        assert len(valid) == 1
        assert len(skipped) == 1
        assert "Non-numeric estimated_aum" in skipped[0]["skip_reason"]

    def test_duplicate_ids_warned_and_second_skipped(self, tmp_path, logger):
        path = _write_csv(DUPLICATE_ID_CSV, tmp_path)
        df = read_csv(path, logger)
        valid, skipped = validate_records(
            df, logger, validations=VALIDATIONS
        )
        assert len(valid) == 2  # First APP-001 + APP-002
        assert len(skipped) == 1  # Second APP-001
        assert "Duplicate" in skipped[0]["skip_reason"]


MULTIPLE_FAILURES_CSV = """\
application_id,client_name,client_type,requested_services,estimated_aum,submission_date,status,description
APP-001,,Corporate,Wealth Management,not_a_number,2026-01-01,New,A test client.
APP-002,Jane Doe,Individual,Portfolio Management,500000,2026-01-02,New,Another test.
"""


class TestMultipleValidationFailures:
    def test_all_failures_collected(self, tmp_path, logger):
        """All validation failures should be reported, not just the first."""
        path = _write_csv(MULTIPLE_FAILURES_CSV, tmp_path)
        df = read_csv(path, logger)
        valid, skipped = validate_records(
            df, logger, validations=VALIDATIONS
        )
        assert len(valid) == 1
        assert len(skipped) == 1
        reason = skipped[0]["skip_reason"]
        assert "Empty client_name" in reason
        assert "Non-numeric estimated_aum" in reason


class TestIngest:
    def test_full_ingest(self, tmp_path, logger):
        path = _write_csv(VALID_CSV, tmp_path)
        valid, skipped = ingest(
            path, logger,
            required_columns=REQUIRED_COLUMNS,
            validations=VALIDATIONS,
        )
        assert len(valid) == 2
        assert len(skipped) == 0
        assert valid[0]["estimated_aum"] == 1000000
