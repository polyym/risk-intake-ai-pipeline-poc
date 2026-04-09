"""Structured output writer for the Risk Intake AI Pipeline.

Writes enriched results to JSON and CSV, and skipped records to
CSV. Output columns are driven by the pipeline configuration.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import polars as pl

from src.pipeline import config
from src.pipeline import models


def write_outputs(
    results: list[models.EnrichedResult],
    skipped: list[dict],
    output_dir: str | Path = "output",
    logger: logging.Logger | None = None,
    csv_columns: list[config.CsvColumnConfig] | None = None,
    skipped_columns: list[str] | None = None,
) -> None:
    """Write enriched JSON, enriched CSV, and skipped CSV.

    Args:
        results: Fully enriched pipeline results.
        skipped: Records that failed input validation.
        output_dir: Directory to write output files to.
        logger: The pipeline logger.
        csv_columns: Column definitions from config for the
            enriched CSV.
        skipped_columns: Column names for the skipped CSV.
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    _write_json(
        results, out / "enriched_results.json", logger,
    )
    _write_csv(
        results, out / "enriched_results.csv",
        logger, csv_columns,
    )
    _write_skipped(
        skipped, out / "skipped_records.csv",
        logger, skipped_columns,
    )


def _write_json(
    results: list[models.EnrichedResult],
    path: Path,
    logger: logging.Logger | None,
) -> None:
    """Write the full enriched results as a JSON array.

    Args:
        results: The enriched result objects.
        path: Output file path.
        logger: The pipeline logger.
    """
    data = [r.model_dump() for r in results]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    if logger:
        logger.info("OUTPUT | Wrote %d records to %s", len(data), path.name)


def _write_csv(
    results: list[models.EnrichedResult],
    path: Path,
    logger: logging.Logger | None,
    csv_columns: list[config.CsvColumnConfig] | None = None,
) -> None:
    """Write a flattened CSV with key fields for quick review.

    Column definitions are driven by pipeline.yaml. Falls back to
    a default set if no config is provided. Always writes the file
    (header-only if no results) so downstream consumers can rely
    on its existence.

    Args:
        results: The enriched result objects.
        path: Output file path.
        logger: The pipeline logger.
        csv_columns: Column definitions from config, or None to
            use defaults.
    """
    if csv_columns is None:
        csv_columns = _default_csv_columns()

    headers = [col.header for col in csv_columns]

    rows = []
    for r in results:
        row = {}
        for col in csv_columns:
            value = config.resolve_dotpath(r, col.source)
            row[col.header] = config.format_value(value, col.format)
        rows.append(row)

    if rows:
        df = pl.DataFrame(rows)
    else:
        # Write header-only CSV so the file always exists
        df = pl.DataFrame(schema={h: pl.Utf8 for h in headers})

    df.write_csv(path)

    if logger:
        logger.info("OUTPUT | Wrote %d records to %s", len(rows), path.name)


def _write_skipped(
    skipped: list[dict],
    path: Path,
    logger: logging.Logger | None,
    skipped_columns: list[str] | None = None,
) -> None:
    """Write skipped records with reason column.

    Always writes the file (header-only if no skipped records) so
    downstream consumers can rely on its existence.

    Args:
        skipped: Records that failed validation.
        path: Output file path.
        logger: The pipeline logger.
        skipped_columns: Column names for the output, or None
            to use defaults.
    """
    if skipped_columns is None:
        skipped_columns = ["application_id", "skip_reason"]

    if skipped:
        rows = [
            {col: str(record.get(col, "")) for col in skipped_columns}
            for record in skipped
        ]
        df = pl.DataFrame(rows)
    else:
        # Write header-only CSV so the file always exists
        df = pl.DataFrame(
            schema={col: pl.Utf8 for col in skipped_columns}
        )

    df.write_csv(path)

    if logger:
        logger.info(
            "OUTPUT | Wrote %d skipped records to %s", len(skipped), path.name
        )


def _default_csv_columns() -> list[config.CsvColumnConfig]:
    """Fallback CSV column definitions when no config is provided."""
    return [
        config.CsvColumnConfig(
            header="application_id",
            source="application.application_id",
        ),
        config.CsvColumnConfig(
            header="client_name",
            source="application.client_name",
        ),
        config.CsvColumnConfig(
            header="client_type",
            source="application.client_type",
        ),
        config.CsvColumnConfig(
            header="estimated_aum",
            source="application.estimated_aum",
        ),
        config.CsvColumnConfig(
            header="risk_level",
            source="risk_assessment.risk_level",
        ),
        config.CsvColumnConfig(
            header="compliance_flags",
            source="risk_assessment.compliance_flags",
            format="join:flag",
        ),
        config.CsvColumnConfig(
            header="complexity",
            source="onboarding_summary.complexity",
        ),
        config.CsvColumnConfig(
            header="estimated_onboarding_days",
            source="onboarding_summary.estimated_onboarding_days",
        ),
        config.CsvColumnConfig(
            header="recommended_action",
            source="risk_assessment.recommended_action",
        ),
        config.CsvColumnConfig(
            header="summary",
            source="onboarding_summary.summary",
        ),
    ]
