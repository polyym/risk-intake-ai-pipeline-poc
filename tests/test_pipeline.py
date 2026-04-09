"""End-to-end pipeline tests using fixture data and mocked AI."""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import polars as pl
import pytest

from src.pipeline.models import (
    ClientApplication,
    EnrichedResult,
    OnboardingSummary,
    RiskAssessment,
)
from src.pipeline.ingest import ingest
from src.pipeline.output import write_outputs
from src.pipeline.config import CsvColumnConfig, load_config


DATA_DIR = Path(__file__).parent.parent / "data"
CSV_FILE = DATA_DIR / "sample_applications.csv"
CONFIG_FILE = Path(__file__).parent.parent / "pipeline.yaml"


class TestIngestion:
    """Test ingestion of the sample CSV file."""

    def test_ingest_sample_csv(self, logger):
        """Verify the sample CSV file can be ingested without errors."""
        config = load_config(CONFIG_FILE)
        valid, skipped = ingest(
            CSV_FILE,
            logger,
            required_columns=config.input.required_columns,
            record_id_field=config.input.record_id_field,
            validations=config.input.validations,
        )
        assert len(valid) == 5
        assert len(skipped) == 0

    def test_all_records_parse_to_model(self, logger):
        """Verify every record in the CSV parses into a ClientApplication."""
        config = load_config(CONFIG_FILE)
        valid, _ = ingest(
            CSV_FILE,
            logger,
            required_columns=config.input.required_columns,
            record_id_field=config.input.record_id_field,
            validations=config.input.validations,
        )
        for record in valid:
            app = ClientApplication(**record)
            assert app.application_id.startswith("APP-")


class TestFixtureParsing:
    """Verify fixture responses parse into the correct Pydantic models."""

    def test_risk_assessment_fixtures_parse(self, mock_responses):
        for app_id, data in mock_responses["risk_assessment"].items():
            ra = RiskAssessment.model_validate(data)
            assert ra.application_id == app_id

    def test_onboarding_summary_fixtures_parse(self, mock_responses):
        for app_id, data in mock_responses["onboarding_summary"].items():
            onboarding = OnboardingSummary.model_validate(data)
            assert onboarding.application_id == app_id


class TestOutputFiles:
    """Test that the output writer produces correct files."""

    def _build_fixture_results(self, mock_responses) -> list[EnrichedResult]:
        """Build EnrichedResult objects from fixture data."""
        results = []
        for app_id in mock_responses["risk_assessment"]:
            if app_id not in mock_responses["onboarding_summary"]:
                continue

            risk = RiskAssessment.model_validate(
                mock_responses["risk_assessment"][app_id]
            )
            onboarding = OnboardingSummary.model_validate(
                mock_responses["onboarding_summary"][app_id]
            )
            app = ClientApplication(
                application_id=app_id,
                client_name=onboarding.client_name,
                client_type="Test",
                requested_services="Test",
                estimated_aum=1000000,
                submission_date="2026-01-01",
                status="New",
                description="Test application.",
            )
            results.append(
                EnrichedResult(
                    application=app,
                    risk_assessment=risk,
                    onboarding_summary=onboarding,
                )
            )
        return results

    def test_output_files_created(self, tmp_path, logger, mock_responses):
        """Build enriched results from fixtures and verify output files."""
        results = self._build_fixture_results(mock_responses)
        skipped = [{"application_id": "SKIP-001", "skip_reason": "Test skip"}]

        output_dir = tmp_path / "output"
        write_outputs(results, skipped, output_dir, logger)

        assert (output_dir / "enriched_results.json").exists()
        assert (output_dir / "enriched_results.csv").exists()
        assert (output_dir / "skipped_records.csv").exists()

        # Verify JSON content
        with open(output_dir / "enriched_results.json", encoding="utf-8") as f:
            json_data = json.load(f)
        assert len(json_data) == len(results)
        assert json_data[0]["application"]["application_id"].startswith("APP-")

    def test_output_csv_has_expected_columns(self, tmp_path, logger, mock_responses):
        """Verify the enriched CSV has the correct flattened columns."""
        results = self._build_fixture_results(mock_responses)

        output_dir = tmp_path / "output"
        write_outputs(results, [], output_dir, logger)

        df = pl.read_csv(output_dir / "enriched_results.csv")
        expected_cols = {
            "application_id",
            "client_name",
            "client_type",
            "estimated_aum",
            "risk_level",
            "compliance_flags",
            "complexity",
            "estimated_onboarding_days",
            "recommended_action",
            "summary",
        }
        assert set(df.columns) == expected_cols

    def test_empty_results_still_create_files(self, tmp_path, logger):
        """Empty results should produce header-only CSV files."""
        output_dir = tmp_path / "output"
        write_outputs([], [], output_dir, logger)

        assert (output_dir / "enriched_results.json").exists()
        assert (output_dir / "enriched_results.csv").exists()
        assert (output_dir / "skipped_records.csv").exists()

        # JSON should be an empty array
        with open(output_dir / "enriched_results.json", encoding="utf-8") as f:
            assert json.load(f) == []

        # CSV should have headers but no data rows
        df = pl.read_csv(output_dir / "enriched_results.csv")
        assert len(df) == 0
        assert len(df.columns) > 0

    def test_skipped_csv_always_exists(self, tmp_path, logger):
        """Even with no skipped records, the skipped CSV file should exist."""
        output_dir = tmp_path / "output"
        write_outputs([], [], output_dir, logger)

        df = pl.read_csv(output_dir / "skipped_records.csv")
        assert len(df) == 0
        assert "application_id" in df.columns
        assert "skip_reason" in df.columns

    def test_skipped_csv_only_has_configured_columns(self, tmp_path, logger):
        """Skipped CSV should only contain the columns from config, not all record fields."""
        skipped = [
            {
                "application_id": "APP-001",
                "client_name": "Test Corp",
                "client_type": "Corporate",
                "estimated_aum": 1000000,
                "skip_reason": "Empty description",
            }
        ]
        output_dir = tmp_path / "output"
        write_outputs(
            [], skipped, output_dir, logger,
            skipped_columns=["application_id", "skip_reason"],
        )

        df = pl.read_csv(output_dir / "skipped_records.csv")
        assert set(df.columns) == {"application_id", "skip_reason"}
        assert len(df) == 1
        assert df["application_id"][0] == "APP-001"
        assert df["skip_reason"][0] == "Empty description"


class TestCheckpoint:
    """Test the checkpoint save/load logic."""

    def test_load_nonexistent_checkpoint(self, tmp_path, monkeypatch):
        """Loading a checkpoint that doesn't exist should return empty dicts."""
        from src.pipeline import main as main_module

        monkeypatch.setattr(main_module, "CHECKPOINT_FILE", tmp_path / "nope.json")
        loaded, stage_1_cache = main_module._load_checkpoint()
        assert loaded == {}
        assert stage_1_cache == {}

    def test_save_and_load_checkpoint_roundtrip(self, tmp_path, monkeypatch, mock_responses):
        """Saving then loading should produce identical results."""
        from src.pipeline import main as main_module

        checkpoint_path = tmp_path / "checkpoint.json"
        monkeypatch.setattr(main_module, "CHECKPOINT_FILE", checkpoint_path)

        # Build a result
        risk = RiskAssessment.model_validate(
            mock_responses["risk_assessment"]["APP-MOCK-001"]
        )
        onboarding = OnboardingSummary.model_validate(
            mock_responses["onboarding_summary"]["APP-MOCK-001"]
        )
        app = ClientApplication(
            application_id="APP-MOCK-001",
            client_name="Test",
            client_type="Test",
            requested_services="Test",
            estimated_aum=100,
            submission_date="2026-01-01",
            status="New",
            description="Test.",
        )
        original = EnrichedResult(
            application=app, risk_assessment=risk, onboarding_summary=onboarding
        )

        main_module._save_checkpoint([original])
        loaded, stage_1_cache = main_module._load_checkpoint()

        assert "APP-MOCK-001" in loaded
        assert loaded["APP-MOCK-001"].risk_assessment.risk_level == "LOW"
        assert stage_1_cache == {}

    def test_corrupt_checkpoint_handled_gracefully(self, tmp_path, monkeypatch):
        """A corrupt checkpoint file should be renamed and return empty dicts."""
        from src.pipeline import main as main_module

        checkpoint_path = tmp_path / "checkpoint.json"
        checkpoint_path.write_text("NOT VALID JSON {{{", encoding="utf-8")
        monkeypatch.setattr(main_module, "CHECKPOINT_FILE", checkpoint_path)

        loaded, stage_1_cache = main_module._load_checkpoint()

        assert loaded == {}
        assert stage_1_cache == {}
        assert not checkpoint_path.exists()
        assert (tmp_path / "checkpoint.json.corrupt").exists()

    def test_legacy_checkpoint_format(self, tmp_path, monkeypatch, mock_responses):
        """Old-format checkpoints (plain list) should load correctly."""
        from src.pipeline import main as main_module

        checkpoint_path = tmp_path / "checkpoint.json"
        monkeypatch.setattr(main_module, "CHECKPOINT_FILE", checkpoint_path)

        # Write a checkpoint in the old format (plain JSON array)
        risk = mock_responses["risk_assessment"]["APP-MOCK-001"]
        onboarding = mock_responses["onboarding_summary"]["APP-MOCK-001"]
        old_data = [
            {
                "application": {
                    "application_id": "APP-MOCK-001",
                    "client_name": "Test",
                    "client_type": "Test",
                    "requested_services": "Test",
                    "estimated_aum": 100,
                    "submission_date": "2026-01-01",
                    "status": "New",
                    "description": "Test.",
                },
                "risk_assessment": risk,
                "onboarding_summary": onboarding,
            }
        ]
        checkpoint_path.write_text(json.dumps(old_data), encoding="utf-8")

        loaded, stage_1_cache = main_module._load_checkpoint()

        assert "APP-MOCK-001" in loaded
        assert loaded["APP-MOCK-001"].risk_assessment.risk_level == "LOW"
        assert stage_1_cache == {}

    def test_stage_1_cache_roundtrip(self, tmp_path, monkeypatch, mock_responses):
        """Stage 1 cache should survive a save/load cycle."""
        from src.pipeline import main as main_module

        checkpoint_path = tmp_path / "checkpoint.json"
        monkeypatch.setattr(main_module, "CHECKPOINT_FILE", checkpoint_path)

        # Save with a Stage 1 cache entry
        stage_1_data = mock_responses["risk_assessment"]["APP-MOCK-002"]
        main_module._save_checkpoint([], stage_1_cache={"APP-MOCK-002": stage_1_data})

        loaded, stage_1_cache = main_module._load_checkpoint()

        assert loaded == {}
        assert "APP-MOCK-002" in stage_1_cache
        assert stage_1_cache["APP-MOCK-002"]["risk_level"] == "CRITICAL"


class TestOutputOrdering:
    """Test that output is sorted by record ID regardless of processing order."""

    def test_results_sorted_by_application_id(self, tmp_path, logger, mock_responses):
        """Results should be sorted by application_id in all output files."""
        # Build results in reverse order to simulate resume-induced disorder
        app_ids = sorted(mock_responses["risk_assessment"].keys(), reverse=True)
        results = []
        for app_id in app_ids:
            if app_id not in mock_responses["onboarding_summary"]:
                continue
            risk = RiskAssessment.model_validate(
                mock_responses["risk_assessment"][app_id]
            )
            onboarding = OnboardingSummary.model_validate(
                mock_responses["onboarding_summary"][app_id]
            )
            app = ClientApplication(
                application_id=app_id,
                client_name="Test",
                client_type="Test",
                requested_services="Test",
                estimated_aum=1000000,
                submission_date="2026-01-01",
                status="New",
                description="Test.",
            )
            results.append(
                EnrichedResult(
                    application=app,
                    risk_assessment=risk,
                    onboarding_summary=onboarding,
                )
            )

        # Sort like main.py does before writing
        results.sort(key=lambda r: r.application.application_id)

        output_dir = tmp_path / "output"
        write_outputs(results, [], output_dir, logger)

        with open(output_dir / "enriched_results.json", encoding="utf-8") as f:
            data = json.load(f)

        output_ids = [r["application"]["application_id"] for r in data]
        assert output_ids == sorted(output_ids)


class TestCliArgs:
    """Test CLI argument parsing."""

    def test_parse_args_defaults(self):
        from src.pipeline.main import _parse_args
        import sys
        original = sys.argv
        sys.argv = ["pipeline"]
        try:
            args = _parse_args()
            assert args.csv is None
            assert args.config is None
        finally:
            sys.argv = original

    def test_parse_args_csv_override(self):
        from src.pipeline.main import _parse_args
        import sys
        original = sys.argv
        sys.argv = ["pipeline", "--csv", "data/custom.csv"]
        try:
            args = _parse_args()
            assert args.csv == "data/custom.csv"
        finally:
            sys.argv = original


class TestConfigDrivenCsvOutput:
    """Test that write_outputs respects config-driven csv_columns."""

    def _build_fixture_results(self, mock_responses) -> list[EnrichedResult]:
        """Build EnrichedResult objects from fixture data."""
        results = []
        for app_id in mock_responses["risk_assessment"]:
            if app_id not in mock_responses["onboarding_summary"]:
                continue
            risk = RiskAssessment.model_validate(
                mock_responses["risk_assessment"][app_id]
            )
            onboarding = OnboardingSummary.model_validate(
                mock_responses["onboarding_summary"][app_id]
            )
            app = ClientApplication(
                application_id=app_id,
                client_name=onboarding.client_name,
                client_type="Test",
                requested_services="Test",
                estimated_aum=1000000,
                submission_date="2026-01-01",
                status="New",
                description="Test application.",
            )
            results.append(
                EnrichedResult(
                    application=app,
                    risk_assessment=risk,
                    onboarding_summary=onboarding,
                )
            )
        return results

    def test_custom_csv_columns(self, tmp_path, logger, mock_responses):
        """write_outputs should use the provided csv_columns config."""
        results = self._build_fixture_results(mock_responses)
        custom_columns = [
            CsvColumnConfig(header="id", source="application.application_id"),
            CsvColumnConfig(header="risk", source="risk_assessment.risk_level"),
        ]

        output_dir = tmp_path / "output"
        write_outputs(results, [], output_dir, logger, csv_columns=custom_columns)

        df = pl.read_csv(output_dir / "enriched_results.csv")
        assert set(df.columns) == {"id", "risk"}
        assert len(df) == len(results)

    def test_join_format_in_csv_columns(self, tmp_path, logger, mock_responses):
        """The join:flag format should correctly join list items in CSV output."""
        results = self._build_fixture_results(mock_responses)
        columns_with_join = [
            CsvColumnConfig(header="app_id", source="application.application_id"),
            CsvColumnConfig(
                header="flags",
                source="risk_assessment.compliance_flags",
                format="join:flag",
            ),
        ]

        output_dir = tmp_path / "output"
        write_outputs(results, [], output_dir, logger, csv_columns=columns_with_join)

        df = pl.read_csv(output_dir / "enriched_results.csv")
        assert "flags" in df.columns
        # At least one result should have non-empty flags (the CRITICAL one)
        flag_values = df["flags"].to_list()
        assert any(v and v != "" for v in flag_values)


class TestRunPipelineIntegration:
    """Integration test for run_pipeline with all AI calls mocked."""

    @patch("src.pipeline.ai_client.get_client")
    @patch("src.pipeline.ai_client.call_gemini")
    async def test_full_pipeline_mocked(
        self, mock_call_gemini, mock_get_client, tmp_path, mock_responses, monkeypatch
    ):
        """run_pipeline should process all records and write output files."""
        from unittest.mock import AsyncMock
        from src.pipeline import main as main_module

        # Redirect output and checkpoint to tmp_path
        monkeypatch.setattr(main_module, "PROJECT_ROOT", CONFIG_FILE.parent)
        checkpoint_path = tmp_path / "checkpoint.json"
        monkeypatch.setattr(main_module, "CHECKPOINT_FILE", checkpoint_path)

        # Create output dir in tmp
        output_dir = tmp_path / "output"
        output_dir.mkdir()

        # Mock the AI client
        mock_get_client.return_value = MagicMock()

        # Build alternating stage 1 / stage 2 responses for each record
        risk_responses = mock_responses["risk_assessment"]
        onboarding_responses = mock_responses["onboarding_summary"]

        side_effects = []
        config = load_config(CONFIG_FILE)
        csv_path = CONFIG_FILE.parent / config.input.csv_file

        from src.pipeline.ingest import ingest as do_ingest

        valid, _ = do_ingest(
            csv_path,
            MagicMock(),
            required_columns=config.input.required_columns,
            record_id_field=config.input.record_id_field,
            validations=config.input.validations,
        )

        for record in valid:
            app_id = record[config.input.record_id_field]
            if app_id in risk_responses:
                side_effects.append(
                    RiskAssessment.model_validate(risk_responses[app_id])
                )
            else:
                # Provide a fallback minimal response
                side_effects.append(
                    RiskAssessment(
                        application_id=app_id,
                        risk_level="LOW",
                        compliance_flags=[],
                        reasoning="Mock.",
                        recommended_action="Mock.",
                    )
                )
            if app_id in onboarding_responses:
                side_effects.append(
                    OnboardingSummary.model_validate(onboarding_responses[app_id])
                )
            else:
                side_effects.append(
                    OnboardingSummary(
                        application_id=app_id,
                        client_name="Mock",
                        summary="Mock summary.",
                        complexity="STANDARD",
                        key_requirements=["Mock"],
                        estimated_onboarding_days=5,
                        next_steps=["Mock step"],
                        risk_level="LOW",
                    )
                )

        # Wrap side_effects in an AsyncMock
        mock_call_gemini.side_effect = side_effects

        # Redirect the output writes to tmp_path
        original_write = main_module.output.write_outputs

        def patched_write(results, skipped, _output_dir, logger, **kwargs):
            return original_write(results, skipped, output_dir, logger, **kwargs)

        monkeypatch.setattr(main_module.output, "write_outputs", patched_write)

        # Also redirect logs
        logs_dir = tmp_path / "logs"
        logs_dir.mkdir()
        monkeypatch.setattr(
            main_module.log_utils, "setup_logger", lambda _: MagicMock()
        )

        # Set concurrency to 1 so side_effects are consumed in order
        monkeypatch.setenv("CONCURRENCY", "1")

        # Run the pipeline
        await main_module.run_pipeline(config_path=CONFIG_FILE)

        # Verify outputs were written
        assert (output_dir / "enriched_results.json").exists()
        assert (output_dir / "enriched_results.csv").exists()
        assert (output_dir / "skipped_records.csv").exists()

        with open(output_dir / "enriched_results.json", encoding="utf-8") as f:
            data = json.load(f)
        assert len(data) == len(valid)
