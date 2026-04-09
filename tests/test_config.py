"""Tests for the pipeline configuration loader."""

from pathlib import Path

import pytest

from src.pipeline.config import (
    PipelineConfig,
    load_config,
    resolve_dotpath,
    format_value,
)
from src.pipeline.models import MODEL_REGISTRY


CONFIG_FILE = Path(__file__).parent.parent / "pipeline.yaml"


class TestLoadConfig:
    def test_loads_default_config(self):
        """The shipped pipeline.yaml should load without errors."""
        config = load_config(CONFIG_FILE)
        assert config.pipeline.name == "Risk Intake AI Pipeline"

    def test_config_has_required_sections(self):
        config = load_config(CONFIG_FILE)
        assert config.input.csv_file
        assert config.stages.stage_1.name
        assert config.stages.stage_2.name
        assert len(config.output.csv_columns) > 0

    def test_prompt_files_exist(self):
        """All prompt files referenced in config must exist on disk."""
        config = load_config(CONFIG_FILE)
        project_root = CONFIG_FILE.parent
        for stage in [config.stages.stage_1, config.stages.stage_2]:
            prompt_path = project_root / stage.system_prompt
            assert prompt_path.exists(), f"Missing prompt file: {prompt_path}"

    def test_model_names_resolve(self):
        """All output_model names in config must exist in MODEL_REGISTRY."""
        config = load_config(CONFIG_FILE)
        for stage in [config.stages.stage_1, config.stages.stage_2]:
            assert stage.output_model in MODEL_REGISTRY, (
                f"Model '{stage.output_model}' not in MODEL_REGISTRY"
            )

    def test_sample_csv_exists(self):
        """The CSV file referenced in config must exist."""
        config = load_config(CONFIG_FILE)
        csv_path = CONFIG_FILE.parent / config.input.csv_file
        assert csv_path.exists(), f"Sample CSV not found: {csv_path}"

    def test_missing_config_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_config(tmp_path / "nonexistent.yaml")

    def test_empty_config_raises(self, tmp_path):
        empty = tmp_path / "empty.yaml"
        empty.write_text("", encoding="utf-8")
        with pytest.raises(ValueError, match="empty"):
            load_config(empty)


class TestResolveDotpath:
    def test_simple_path(self):
        class Inner:
            value = 42

        class Outer:
            inner = Inner()

        assert resolve_dotpath(Outer(), "inner.value") == 42

    def test_single_segment(self):
        class Obj:
            name = "test"

        assert resolve_dotpath(Obj(), "name") == "test"


class TestFormatValue:
    def test_none_format_returns_str(self):
        assert format_value(42, None) == "42"
        assert format_value(None, None) == ""

    def test_join_format(self):
        class Flag:
            def __init__(self, flag):
                self.flag = flag

        flags = [Flag("A"), Flag("B"), Flag("C")]
        assert format_value(flags, "join:flag") == "A; B; C"

    def test_join_empty_list(self):
        assert format_value([], "join:flag") == ""
