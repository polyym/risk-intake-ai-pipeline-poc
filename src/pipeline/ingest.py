"""CSV ingestion and input validation for the Risk Intake AI Pipeline.

Reads the input CSV, validates structure and field types based on the
pipeline configuration, and returns clean records. Invalid records are
collected for the skipped output file.
"""

from __future__ import annotations

import io
import logging
from pathlib import Path
from typing import Any

import polars as pl


def read_csv(file_path: str | Path, logger: logging.Logger) -> pl.DataFrame:
    """Read a CSV file with BOM stripping and return a Polars DataFrame.

    Python's open() with utf-8-sig strips the BOM before handing content
    to Polars via io.StringIO — Polars only supports utf8 natively.

    Args:
        file_path: Path to the CSV file.
        logger: The pipeline logger.

    Returns:
        A Polars DataFrame with the CSV contents.

    Raises:
        FileNotFoundError: If the CSV file does not exist.
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"CSV file not found: {path}")

    with open(path, encoding="utf-8-sig") as f:
        content = f.read()

    df = pl.read_csv(io.StringIO(content))
    logger.info("INGEST | Read %d rows from %s", len(df), path.name)
    return df


def validate_columns(
    df: pl.DataFrame,
    required_columns: list[str],
) -> None:
    """Assert all required columns are present.

    Args:
        df: The DataFrame to validate.
        required_columns: List of column names that must exist.

    Raises:
        ValueError: If any required columns are missing.
    """
    missing = set(required_columns) - set(df.columns)
    if missing:
        raise ValueError(
            f"Missing required columns: {sorted(missing)}. "
            f"Expected: {required_columns}"
        )


def validate_records(
    df: pl.DataFrame,
    logger: logging.Logger,
    record_id_field: str = "application_id",
    validations: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate each record and split into valid/skipped lists.

    Applies config-driven validation rules to each row:
    - "not_empty": field must be non-null and non-blank after stripping
    - "numeric": field must be convertible to int

    Also detects duplicate record IDs (warns but keeps first occurrence).

    Args:
        df: The DataFrame to validate.
        logger: The pipeline logger.
        record_id_field: The column used as the unique record identifier.
        validations: Dict mapping column names to validation types.

    Returns:
        A tuple of (valid_records, skipped_records).
    """
    if validations is None:
        validations = {}

    valid: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    # Detect duplicate IDs
    id_counts: dict[str, int] = {}
    for row in df.iter_rows(named=True):
        rec_id = str(row.get(record_id_field, ""))
        id_counts[rec_id] = id_counts.get(rec_id, 0) + 1

    duplicates = {k for k, v in id_counts.items() if v > 1}
    if duplicates:
        logger.warning(
            "INGEST | Duplicate %s values detected: %s",
            record_id_field,
            sorted(duplicates),
        )

    seen_ids: set[str] = set()

    for row in df.iter_rows(named=True):
        record = dict(row)
        rec_id = str(record.get(record_id_field, ""))

        # Skip duplicate occurrences (keep first)
        if rec_id in seen_ids and rec_id in duplicates:
            skipped.append({
                **record,
                "skip_reason": (
                    f"Duplicate {record_id_field}: {rec_id}"
                ),
            })
            logger.warning(
                "INGEST | Skipping duplicate record: %s",
                rec_id,
            )
            continue
        seen_ids.add(rec_id)

        # Apply config-driven validation rules
        skip_reason = _check_validations(record, validations)
        if skip_reason:
            skipped.append(
                {**record, "skip_reason": skip_reason},
            )
            logger.warning(
                "INGEST | Skipping record %s: %s",
                rec_id, skip_reason,
            )
            continue

        valid.append(record)

    logger.info(
        "INGEST | Validation complete: %d valid, %d skipped",
        len(valid),
        len(skipped),
    )
    return valid, skipped


def _check_validations(
    record: dict,
    validations: dict[str, str],
) -> str | None:
    """Apply validation rules to a single record.

    The "numeric" rule mutates ``record`` in place, replacing
    the raw string value with its ``int()`` conversion. This is
    intentional: downstream Pydantic models expect numeric fields
    to already be ints.

    Collects all failures so the user can fix every issue in one
    pass.

    Args:
        record: A single CSV row as a dict. May be mutated
            in place for numeric coercion.
        validations: Mapping of column names to validation
            rule strings ("not_empty" or "numeric").

    Returns:
        A skip reason string listing all failures joined with
        "; ", or None if the record is valid.
    """
    failures: list[str] = []

    for field, rule in validations.items():
        raw_value = record.get(field)

        if rule == "not_empty":
            value = str(raw_value).strip() if raw_value is not None else ""
            if not value:
                failures.append(f"Empty {field}")

        elif rule == "numeric":
            try:
                record[field] = int(raw_value)
            except (ValueError, TypeError):
                failures.append(f"Non-numeric {field}: {raw_value}")

    return "; ".join(failures) if failures else None


def ingest(
    file_path: str | Path,
    logger: logging.Logger,
    required_columns: list[str] | None = None,
    record_id_field: str = "application_id",
    validations: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Full ingestion pipeline: read CSV, validate columns, validate records.

    Args:
        file_path: Path to the CSV file.
        logger: The pipeline logger.
        required_columns: Columns that must exist (from config).
        record_id_field: The unique ID column name (from config).
        validations: Per-field validation rules (from config).

    Returns:
        A tuple of (valid_records, skipped_records).

    Raises:
        FileNotFoundError: If the CSV file does not exist.
        ValueError: If required columns are missing.
    """
    # Default columns for backward compatibility
    if required_columns is None:
        required_columns = [
            "application_id",
            "client_name",
            "client_type",
            "requested_services",
            "estimated_aum",
            "submission_date",
            "status",
            "description",
        ]

    df = read_csv(file_path, logger)
    validate_columns(df, required_columns)
    return validate_records(df, logger, record_id_field, validations)
