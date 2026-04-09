"""Configuration loader for the Risk Intake AI Pipeline.

Loads pipeline.yaml and exposes a validated PipelineConfig object
that all modules reference for domain-specific settings.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


# ── Config Schema ──────────────────────────────────────────────


class InputConfig(BaseModel):
    """Input CSV configuration and field validations."""

    csv_file: str
    record_id_field: str
    display_name_field: str
    required_columns: list[str]
    validations: dict[str, str] = Field(default_factory=dict)


class StageConfig(BaseModel):
    """Configuration for a single AI processing stage."""

    name: str
    system_prompt: str
    user_prompt_template: str
    output_model: str


class CsvColumnConfig(BaseModel):
    """Column mapping for the flattened output CSV."""

    header: str
    source: str
    format: str | None = None


class OutputConfig(BaseModel):
    """Output file configuration."""

    csv_columns: list[CsvColumnConfig]
    skipped_columns: list[str] = Field(
        default_factory=lambda: [
            "application_id", "skip_reason",
        ]
    )


class TableColumnConfig(BaseModel):
    """Column definition for the Rich console table."""

    header: str
    field: str
    style: str | None = None
    width: int | None = None
    justify: str | None = None


class DisplayConfig(BaseModel):
    """Console display and severity coloring settings."""

    severity_field: str
    severity_colors: dict[str, str] = Field(
        default_factory=dict,
    )
    severity_suppress_days: list[str] = Field(
        default_factory=list,
    )
    table_columns: list[TableColumnConfig] = Field(
        default_factory=list,
    )


class StagesConfig(BaseModel):
    """Container for the two sequential AI stages."""

    stage_1: StageConfig
    stage_2: StageConfig


class PipelineMetaConfig(BaseModel):
    """Top-level pipeline metadata (name and model)."""

    name: str = "Risk Intake AI Pipeline"
    model: str = "gemini-3-flash-preview"


class PipelineConfig(BaseModel):
    """Top-level configuration for the pipeline."""

    pipeline: PipelineMetaConfig = Field(
        default_factory=PipelineMetaConfig,
    )
    input: InputConfig
    stages: StagesConfig
    output: OutputConfig
    display: DisplayConfig = Field(
        default_factory=DisplayConfig,
    )


# ── Loader ───────────────────────────────────────────────────────────


def load_config(config_path: Path) -> PipelineConfig:
    """Load and validate the pipeline configuration from a YAML file.

    Args:
        config_path: Absolute or relative path to the YAML config file.

    Returns:
        A validated PipelineConfig instance.

    Raises:
        FileNotFoundError: If the config file does not exist.
        ValueError: If the YAML is malformed or fails validation.
    """
    path = Path(config_path)
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")

    with open(path, encoding="utf-8") as f:
        raw: dict[str, Any] = yaml.safe_load(f)

    if not raw:
        raise ValueError(f"Config file is empty: {path}")

    return PipelineConfig.model_validate(raw)


# ── Dot-Path Resolver ────────────────────────────────────────────────


def resolve_dotpath(obj: Any, dotpath: str) -> Any:
    """Resolve a dot-separated attribute path on a nested object.

    Example: resolve_dotpath(result, "application.client_name")
    navigates to result.application.client_name.

    Args:
        obj: The root object to traverse.
        dotpath: A dot-separated path like "application.client_name".

    Returns:
        The value at the resolved path.

    Raises:
        AttributeError: If any segment of the path does not exist.
    """
    current = obj
    for segment in dotpath.split("."):
        current = getattr(current, segment)
    return current


def format_value(value: Any, fmt: str | None) -> str:
    """Apply a format transformation to a resolved value.

    Supported formats:
        "join:<attr>" — For list[BaseModel] fields, extract <attr> from
                        each item and join with "; ".

    Args:
        value: The raw value from the model.
        fmt: The format string from config, or None for default str().

    Returns:
        The formatted string value.
    """
    if fmt is None:
        return str(value) if value is not None else ""

    if fmt.startswith("join:"):
        attr = fmt.split(":", 1)[1]
        if isinstance(value, list):
            return "; ".join(str(getattr(item, attr, item)) for item in value)
        return str(value)

    return str(value) if value is not None else ""
