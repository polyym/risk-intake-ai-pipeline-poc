"""Entry point for the Risk Intake AI Pipeline.

Orchestrates: CSV ingestion -> Stage 1 (risk assessment) ->
Stage 2 (action summary) -> output. All domain-specific behavior
is driven by pipeline.yaml. Supports resume mode: re-run to pick
up records that failed due to rate limits.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

from dotenv import load_dotenv
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table

from src.pipeline import ai_client
from src.pipeline import config as config_mod
from src.pipeline import ingest as ingest_mod
from src.pipeline import logger as log_utils
from src.pipeline import models
from src.pipeline import output
from src.pipeline import prompts

# Resolve project root relative to this file
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CHECKPOINT_FILE = PROJECT_ROOT / "output" / "checkpoint.json"


def _load_checkpoint(
) -> tuple[dict[str, models.EnrichedResult], dict[str, dict]]:
    """Load completed results and Stage 1 cache from checkpoint.

    Handles both the current format (dict with version key) and
    the legacy format (plain list of enriched results). Corrupted
    checkpoint files are renamed for debugging rather than deleted.

    Returns:
        A tuple of (completed_results_dict, stage_1_cache_dict).
        Returns empty dicts if the file is missing or corrupted.
    """
    if not CHECKPOINT_FILE.exists():
        return {}, {}

    try:
        with open(CHECKPOINT_FILE, encoding="utf-8") as f:
            data = json.load(f)

        # Legacy format: plain list of models.EnrichedResult dicts
        if isinstance(data, list):
            results = {}
            for item in data:
                enriched = models.EnrichedResult.model_validate(item)
                results[enriched.application.application_id] = enriched
            return results, {}

        # Current format: dict with completed + stage_1_cache
        results = {}
        for item in data.get("completed", []):
            enriched = models.EnrichedResult.model_validate(item)
            results[enriched.application.application_id] = enriched

        stage_1_cache = data.get("stage_1_cache", {})
        return results, stage_1_cache

    except (json.JSONDecodeError, ValidationError, KeyError) as e:
        # Rename corrupted file for debugging, start fresh
        backup = CHECKPOINT_FILE.with_suffix(".json.corrupt")
        CHECKPOINT_FILE.replace(backup)
        return {}, {}


def _save_checkpoint(
    results: list[models.EnrichedResult],
    stage_1_cache: dict[str, dict] | None = None,
) -> None:
    """Atomically save results and Stage 1 cache to checkpoint.

    Writes to a temporary file first, then renames so a crash
    mid-write cannot corrupt the checkpoint.

    Args:
        results: Fully completed enriched results.
        stage_1_cache: Cached Stage 1 outputs keyed by record
            ID, preserving successful Stage 1 results so only
            Stage 2 needs to be retried on resume.
    """
    CHECKPOINT_FILE.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "version": 2,
        "completed": [r.model_dump() for r in results],
        "stage_1_cache": stage_1_cache or {},
    }

    # Write to temp file in the same directory, then rename.
    # Path.replace() maps to the rename syscall on POSIX (atomic).
    # On Windows it is NOT atomic, but it is the closest available
    # primitive — a crash mid-rename could lose the checkpoint.
    fd, tmp_path = tempfile.mkstemp(
        dir=CHECKPOINT_FILE.parent, suffix=".tmp", prefix="checkpoint_"
    )
    try:
        with open(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        Path(tmp_path).replace(CHECKPOINT_FILE)
    except BaseException:
        # If open(fd) failed, the fd is still open; close it to avoid a leak.
        # If open(fd) succeeded, the with block already closed it and
        # os.close() will harmlessly raise OSError.
        try:
            os.close(fd)
        except OSError:
            pass
        Path(tmp_path).unlink(missing_ok=True)
        raise


async def run_pipeline(
    config_path: str | Path | None = None,
    csv_override: str | Path | None = None,
) -> None:
    """Execute the full pipeline end-to-end with resume support.

    Records are processed concurrently through two sequential AI
    stages (bounded by the CONCURRENCY env var):

    1. Stage 1 — Risk assessment across configurable dimensions
    2. Stage 2 — Action summary incorporating the Stage 1 output

    Each record's two stages run sequentially, but multiple records
    are processed in parallel. Results are checkpointed after each
    record so the pipeline can resume on re-run.

    Args:
        config_path: Path to the pipeline.yaml config file. Defaults to
                     pipeline.yaml in the project root.
        csv_override: Optional path to an input CSV, overriding the config.
    """
    load_dotenv(PROJECT_ROOT / ".env")

    # ── Load configuration ──────────────────────────
    if config_path is None:
        config_path = PROJECT_ROOT / "pipeline.yaml"
    config = config_mod.load_config(config_path)

    logger = log_utils.setup_logger(PROJECT_ROOT / "logs")
    console = Console()

    console.print(f"\n[bold]{config.pipeline.name}[/bold]\n")

    # ── Resolve config paths relative to project root ──
    if csv_override:
        csv_path = Path(csv_override).resolve()
    else:
        csv_path = PROJECT_ROOT / config.input.csv_file
    stage_1_prompt_path = PROJECT_ROOT / config.stages.stage_1.system_prompt
    stage_2_prompt_path = PROJECT_ROOT / config.stages.stage_2.system_prompt

    # Load system prompts from external files
    stage_1_system = prompts.load_prompt(stage_1_prompt_path)
    stage_2_system = prompts.load_prompt(stage_2_prompt_path)

    # Resolve output model classes from config
    stage_1_model = models.MODEL_REGISTRY[config.stages.stage_1.output_model]
    stage_2_model = models.MODEL_REGISTRY[config.stages.stage_2.output_model]

    # Config shortcuts
    id_field = config.input.record_id_field
    name_field = config.input.display_name_field
    severity_colors = config.display.severity_colors
    suppress_days = config.display.severity_suppress_days

    # ── Load checkpoint (resume support) ────────────
    completed, stage_1_cache = _load_checkpoint()
    if completed:
        console.print(
            f"[cyan]Resuming: {len(completed)} records "
            "already processed[/cyan]\n"
        )

    # ── Stage 0: Ingest ─────────────────────────────
    try:
        valid_records, skipped_records = ingest_mod.ingest(
            csv_path,
            logger,
            required_columns=config.input.required_columns,
            record_id_field=id_field,
            validations=config.input.validations,
        )
    except (FileNotFoundError, ValueError) as e:
        console.print(f"[red]Ingestion failed: {e}[/red]")
        logger.critical("Pipeline halted during ingestion: %s", e)
        sys.exit(1)

    if not valid_records:
        console.print("[yellow]No valid records to process.[/yellow]")
        output.write_outputs(
            [],
            skipped_records,
            PROJECT_ROOT / "output",
            logger,
            csv_columns=config.output.csv_columns,
            skipped_columns=config.output.skipped_columns,
        )
        return

    # ── Connect to Gemini ───────────────────────────
    pending = [r for r in valid_records if r[id_field] not in completed]
    client = None
    concurrency = int(os.getenv("CONCURRENCY", "5"))
    if pending:
        try:
            client = ai_client.get_client()
        except RuntimeError as e:
            console.print(f"[red]{e}[/red]")
            logger.critical("API client setup failed: %s", e)
            sys.exit(1)
        console.print(
            f"[dim]Processing {len(pending)} remaining "
            f"records (concurrency: {concurrency})...[/dim]\n"
        )
    else:
        console.print("[green]All records already processed![/green]\n")

    # ── Build results table ─────────────────────────
    table = Table(show_header=True, header_style="bold")
    for col_cfg in config.display.table_columns:
        kwargs = {}
        if col_cfg.style:
            kwargs["style"] = col_cfg.style
        if col_cfg.width:
            kwargs["width"] = col_cfg.width
        if col_cfg.justify:
            kwargs["justify"] = col_cfg.justify
        table.add_column(col_cfg.header, **kwargs)

    enriched_results: list[models.EnrichedResult] = list(
        completed.values()
    )
    error_count = 0
    new_count = 0
    quota_exhausted = False

    # Hoist stage name computation out of the loop
    stage_1_name = config.stages.stage_1.name.upper().replace(" ", "_")
    stage_2_name = config.stages.stage_2.name.upper().replace(" ", "_")

    # Add cached rows to table first
    for record in valid_records:
        rec_id = record[id_field]
        if rec_id in completed:
            rec_name = str(record.get(name_field, rec_id))
            _add_table_row(
                table, config, completed[rec_id],
                rec_id, rec_name,
                severity_colors, suppress_days, cached=True,
            )

    # ── Concurrent processing ──────────────────────
    semaphore = asyncio.Semaphore(concurrency)
    checkpoint_lock = asyncio.Lock()
    quota_event = asyncio.Event()

    async def _process_one(record: dict) -> None:
        """Process a single record through Stage 1 and Stage 2."""
        nonlocal error_count, new_count

        rec_id = record[id_field]
        rec_name = str(record.get(name_field, rec_id))

        async with semaphore:
            if quota_event.is_set():
                _add_error_row(
                    table, config, rec_id, rec_name, "QUOTA",
                )
                return

            # Parse into Pydantic model
            try:
                application = models.ClientApplication(**record)
            except ValidationError as e:
                log_utils.log_stage(
                    logger, rec_id, "MODEL_PARSE",
                    "PROCESSING_ERROR", str(e),
                )
                error_count += 1
                return

            record_json = application.model_dump_json(indent=2)

            # ── Stage 1 ───────────────────────
            risk_result = None
            if rec_id in stage_1_cache:
                try:
                    risk_result = stage_1_model.model_validate(
                        stage_1_cache[rec_id]
                    )
                    risk_result.application_id = rec_id
                    log_utils.log_stage(
                        logger, rec_id, stage_1_name,
                        "SUCCESS", "(cached)",
                    )
                except ValidationError:
                    logger.warning(
                        "[%s] %s | Cached Stage 1 invalid,"
                        " re-calling API",
                        rec_id, stage_1_name,
                    )
                    del stage_1_cache[rec_id]

            if risk_result is None:
                try:
                    stage_1_prompt = (
                        config.stages.stage_1
                        .user_prompt_template.format(
                            record_json=record_json,
                        )
                    )
                    risk_result = await ai_client.call_gemini(
                        client=client,
                        system_prompt=stage_1_system,
                        user_prompt=stage_1_prompt,
                        schema=stage_1_model,
                        application_id=rec_id,
                        stage=stage_1_name,
                        logger=logger,
                        model=config.pipeline.model,
                    )
                except ai_client.DailyQuotaExhausted:
                    quota_event.set()
                    _add_error_row(
                        table, config,
                        rec_id, rec_name, "QUOTA",
                    )
                    return

                if isinstance(
                    risk_result, ai_client.ProcessingError,
                ):
                    error_count += 1
                    _add_error_row(
                        table, config,
                        rec_id, rec_name, "ERROR",
                    )
                    return

                risk_result.application_id = rec_id

                async with checkpoint_lock:
                    stage_1_cache[rec_id] = (
                        risk_result.model_dump()
                    )
                    _save_checkpoint(
                        enriched_results, stage_1_cache,
                    )

            # ── Stage 2 ───────────────────────
            try:
                stage_1_json = risk_result.model_dump_json(
                    indent=2,
                )
                stage_2_prompt = (
                    config.stages.stage_2
                    .user_prompt_template.format(
                        record_json=record_json,
                        stage_1_json=stage_1_json,
                    )
                )
                onboarding_result = await ai_client.call_gemini(
                    client=client,
                    system_prompt=stage_2_system,
                    user_prompt=stage_2_prompt,
                    schema=stage_2_model,
                    application_id=rec_id,
                    stage=stage_2_name,
                    logger=logger,
                    model=config.pipeline.model,
                )
            except ai_client.DailyQuotaExhausted:
                quota_event.set()
                _add_error_row(
                    table, config,
                    rec_id, rec_name, "QUOTA",
                )
                return

            if isinstance(
                onboarding_result, ai_client.ProcessingError,
            ):
                error_count += 1
                _add_error_row(
                    table, config,
                    rec_id, rec_name, "ERROR",
                )
                return

            onboarding_result.application_id = rec_id
            onboarding_result.client_name = rec_name
            onboarding_result.risk_level = (
                risk_result.risk_level
            )

            # ── Combine ───────────────────────
            enriched = models.EnrichedResult(
                application=application,
                risk_assessment=risk_result,
                onboarding_summary=onboarding_result,
            )

            async with checkpoint_lock:
                enriched_results.append(enriched)
                stage_1_cache.pop(rec_id, None)
                _save_checkpoint(
                    enriched_results, stage_1_cache,
                )

            new_count += 1
            _add_table_row(
                table, config, enriched, rec_id, rec_name,
                severity_colors, suppress_days, cached=False,
            )

    # Run all pending records concurrently
    if pending:
        await asyncio.gather(
            *[_process_one(r) for r in pending]
        )

    quota_exhausted = quota_event.is_set()

    # ── Display results ─────────────────────────────
    console.print(table)
    console.print()

    processed = len(enriched_results)
    cached = len(completed)
    skipped_count = len(skipped_records)
    remaining = len(valid_records) - processed

    status_parts = [f"[green]{processed} processed[/green]"]
    if cached:
        status_parts.append(f"[cyan]{cached} cached[/cyan]")
    if new_count:
        status_parts.append(f"[green]{new_count} new[/green]")
    status_parts.append(f"[yellow]{skipped_count} skipped[/yellow]")
    status_parts.append(f"[red]{error_count} errors[/red]")

    console.print(f"Pipeline complete: {', '.join(status_parts)}")

    if quota_exhausted and remaining > 0:
        console.print(
            "\n[yellow bold]API quota exhausted."
            "[/yellow bold]"
        )
        console.print(
            f"[yellow]{remaining} records remaining "
            "— run again when quota resets "
            "(checkpoint saved automatically).[/yellow]"
        )
    elif error_count > 0 and remaining > 0:
        console.print(
            f"\n[yellow]Tip: Run again to retry "
            f"{remaining} failed records "
            "(checkpoint saved)[/yellow]"
        )
    elif remaining == 0:
        console.print(
            "\n[green bold]All records processed "
            "successfully![/green bold]"
        )
        # Clean up checkpoint file when pipeline is fully complete
        if CHECKPOINT_FILE.exists():
            CHECKPOINT_FILE.unlink()

    # ── Write outputs ──────────────────────────────
    # Sort by record ID so output order is deterministic regardless of
    # processing order or checkpoint resume sequence.
    enriched_results.sort(key=lambda r: r.application.application_id)

    output.write_outputs(
        enriched_results,
        skipped_records,
        PROJECT_ROOT / "output",
        logger,
        csv_columns=config.output.csv_columns,
        skipped_columns=config.output.skipped_columns,
    )

    # Report log location
    log_files = sorted((PROJECT_ROOT / "logs").glob("pipeline_*.log"))
    if log_files:
        console.print(f"Log written to: {log_files[-1]}")


# ── Table Helpers ─────────────────────────────────────


def _add_table_row(
    table: Table,
    config: config_mod.PipelineConfig,
    result: models.EnrichedResult,
    rec_id: str,
    rec_name: str,
    severity_colors: dict[str, str],
    suppress_days: list[str],
    cached: bool = False,
) -> None:
    """Add a processed record to the Rich console table.

    Args:
        table: The Rich Table to append a row to.
        config: Pipeline configuration.
        result: The enriched result for this record.
        rec_id: Record identifier.
        rec_name: Display name for the record.
        severity_colors: Map of severity level to color name.
        suppress_days: Severity levels where days should
            show "—" instead of a number.
        cached: Whether this result was loaded from cache.
    """
    cells = []
    for col_cfg in config.display.table_columns:
        field = col_cfg.field

        # Special virtual fields
        if field == "record_id":
            cells.append(rec_id)
            continue
        if field == "display_name":
            cells.append(rec_name)
            continue

        # Resolve dot-path on the models.EnrichedResult
        value = str(config_mod.resolve_dotpath(result, field))

        # Apply severity coloring
        if field == config.display.severity_field:
            color = severity_colors.get(value, "white")
            cells.append(f"[{color}]{value}[/]")
            continue

        # Suppress days for critical severity levels
        if col_cfg.header == "Days":
            severity = str(config_mod.resolve_dotpath(
                result, config.display.severity_field,
            ))
            if severity in suppress_days:
                cells.append("—")
                continue

        # Append "(cached)" suffix for complexity column on resumed records
        if cached and "complexity" in field.lower():
            cells.append(f"{value} [dim](cached)[/dim]")
            continue

        cells.append(value)

    table.add_row(*cells)


def _add_error_row(
    table: Table,
    config: config_mod.PipelineConfig,
    rec_id: str,
    rec_name: str,
    error_type: str,
) -> None:
    """Add an error or quota row to the Rich console table.

    Args:
        table: The Rich Table to append a row to.
        config: Pipeline configuration.
        rec_id: Record identifier.
        rec_name: Display name for the record.
        error_type: Label to show ("ERROR" or "QUOTA").
    """
    color = "yellow" if error_type == "QUOTA" else "red"
    cells = []
    for col_cfg in config.display.table_columns:
        if col_cfg.field == "record_id":
            cells.append(rec_id)
        elif col_cfg.field == "display_name":
            cells.append(rec_name)
        else:
            cells.append(f"[{color}]{error_type}[/{color}]")
    table.add_row(*cells)


def _parse_args() -> argparse.Namespace:
    """Parse command-line arguments.

    Returns:
        Parsed arguments with optional csv and config paths.
    """
    parser = argparse.ArgumentParser(
        description="Risk Intake AI Pipeline",
    )
    parser.add_argument(
        "--csv",
        help="Path to the input CSV file (overrides pipeline.yaml)",
    )
    parser.add_argument(
        "--config",
        help="Path to pipeline.yaml (default: project root)",
    )
    return parser.parse_args()


def main() -> None:
    """CLI entry point — parses args and runs the pipeline."""
    args = _parse_args()
    try:
        asyncio.run(run_pipeline(
            config_path=args.config,
            csv_override=args.csv,
        ))
    except KeyboardInterrupt:
        Console().print(
            "\n[yellow]Interrupted — progress preserved"
            " up to last completed record."
            " Run again to resume.[/yellow]"
        )
        sys.exit(130)


if __name__ == "__main__":
    main()
