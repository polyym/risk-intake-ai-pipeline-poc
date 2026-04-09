# Risk Intake AI Pipeline

A configurable, two-stage AI pipeline that processes intake records through Google Gemini for risk assessment and action summary generation. It ships with a financial-services example (AML/KYC client risk assessment and onboarding action summary) but can be adapted to any domain by editing the YAML config, prompt files, and Pydantic schemas.

## Features

- **YAML-driven configuration** -- `pipeline.yaml` controls input columns, prompts, output format, and display settings
- **Concurrent two-stage AI processing** -- Stage 1 (risk assessment) feeds into Stage 2 (action summary); multiple records processed in parallel
- **Gemini API integration** with structured JSON output via `response_json_schema`
- **Checkpoint and resume** -- survives interruptions; re-run to pick up where you left off
- **Atomic checkpoint writes** (temp file + rename) with graceful Ctrl+C handling
- **Structured logging** -- file handler captures a full audit trail at DEBUG; console respects `LOG_LEVEL`
- **Retry with exponential backoff** for 429/5xx/504 errors and daily quota exhaustion detection
- **Stage 1 caching** -- on resume, only Stage 2 is retried for records where Stage 1 already succeeded
- **Deterministic output ordering** -- results sorted by record ID regardless of processing order
- **Config-driven CSV output** with dot-path column mapping
- **Rich terminal output** with color-coded severity table
- **90 offline tests** -- all AI calls mocked, no API key required

## Tech Stack

- Python 3.13+, managed with [uv](https://github.com/astral-sh/uv)
- google-genai SDK, Pydantic, Polars, Rich, PyYAML, python-dotenv
- Gemini 3 Flash (configurable via `pipeline.yaml` or `GEMINI_MODEL` env var)

## Project Structure

```
risk-intake-ai-pipeline-poc/
├── pipeline.yaml              # All domain-specific configuration
├── pyproject.toml
├── .env.example
├── prompts/
│   ├── risk_assessment_system.md    # Stage 1 system prompt
│   └── action_summary_system.md     # Stage 2 system prompt
├── data/
│   └── sample_applications.csv      # 5 synthetic sample records
├── src/pipeline/
│   ├── __init__.py
│   ├── main.py         # Entry point -- orchestrates the full pipeline
│   ├── config.py       # YAML config loader with Pydantic validation
│   ├── ingest.py       # CSV ingestion and validation
│   ├── models.py       # Pydantic schemas for input/output
│   ├── ai_client.py    # Gemini API wrapper with retry + rate limiting
│   ├── prompts.py      # Prompt file loader
│   ├── logger.py       # Structured logging (audit trail)
│   └── output.py       # JSON + CSV output writer
├── tests/
│   ├── conftest.py
│   ├── fixtures/mock_ai_responses.json
│   ├── test_config.py
│   ├── test_ingest.py
│   ├── test_models.py
│   ├── test_ai_client.py
│   ├── test_logger.py
│   ├── test_prompts.py
│   └── test_pipeline.py
├── logs/                # Runtime logs (gitignored)
└── output/              # Pipeline output (gitignored)
```

## Pipeline Flow

```
CSV --> ingest --> models --> ai_client (Stage 1 + 2) --> output
```

1. **Ingest** -- Read CSV via Polars, validate columns and fields per config
2. **Risk Assessment (Stage 1)** -- Gemini evaluates each record and assigns a severity level
3. **Action Summary (Stage 2)** -- Gemini produces an actionable plan using Stage 1 context
4. **Output** -- Write enriched JSON, flattened CSV, and skipped records

Each record's two stages run sequentially (Stage 2 receives Stage 1 output as context), but multiple records are processed concurrently, bounded by the `CONCURRENCY` env var.

## Setup

### Install uv

```bash
# Mac / Linux
curl -Lsf https://astral.sh/uv/install.sh | sh

# Windows
powershell -c "irm https://astral.sh/uv/install.ps1 | iex"
```

### Install dependencies and configure

```bash
cd risk-intake-ai-pipeline-poc
uv sync --extra dev
cp .env.example .env
# Add your GEMINI_API_KEY to .env
```

## Usage

```bash
# Run the pipeline
uv run risk-intake-pipeline

# Use a different input CSV (overrides pipeline.yaml)
uv run risk-intake-pipeline --csv data/my_dataset.csv

# Use a different config file
uv run risk-intake-pipeline --config path/to/custom.yaml

# Resume after interruption -- just run the same command again
uv run risk-intake-pipeline

# Run the test suite (no API key required)
uv run python -m pytest tests/ -v
```

## Configuration

All secrets and runtime knobs are managed via `.env`:

| Variable | Default | Description |
|---|---|---|
| `GEMINI_API_KEY` | *(required)* | Google AI Studio API key |
| `LOG_LEVEL` | `INFO` | Console logging verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `RATE_LIMIT_SECONDS` | `0.1` | Delay between API calls |
| `MAX_RETRIES` | `5` | Max retry attempts per transient API error |
| `GEMINI_TIMEOUT_SECONDS` | `60` | Request timeout in seconds |
| `CONCURRENCY` | `5` | Max records processed in parallel |
| `GEMINI_MODEL` | *(set in pipeline.yaml)* | Optional override for the Gemini model |

Domain-specific settings -- input columns, validations, prompt paths, output columns, and display options -- are all defined in `pipeline.yaml`.

The log file always captures DEBUG-level messages regardless of `LOG_LEVEL`, providing a full audit trail of every prompt sent and response received.

## Checkpoint and Resume

The pipeline saves a checkpoint after each successfully processed record. If it is interrupted -- by rate limits, a crash, Ctrl+C, or any other reason -- re-run the same command and it will skip completed records and continue from where it left off.

- Checkpoints are stored in `output/checkpoint.json`
- Writes are atomic (temp file + rename) so a crash mid-write cannot corrupt the checkpoint
- Stage 1 results are cached separately -- on resume, only Stage 2 is retried for records where Stage 1 already succeeded
- Ctrl+C is handled gracefully -- the checkpoint is saved before exit
- Corrupt checkpoints are detected and recovered automatically
- The checkpoint is deleted once all records are processed

## Output

Three files are written to `output/` on each run:

| File | Format | Description |
|---|---|---|
| `enriched_results.json` | JSON array | Full structured output -- original record, risk assessment with reasoning and flags, and action summary |
| `enriched_results.csv` | Flat CSV | Flattened summary with config-driven dot-path column mapping |
| `skipped_records.csv` | CSV | Records that failed input validation, with a reason column |

All three files are always created (header-only if empty) so downstream consumers can rely on their existence.

## Testing

The test suite contains 90 tests and runs entirely offline -- all AI calls are mocked using fixtures. No API key is required.

```bash
uv run python -m pytest tests/ -v
```

| Test File | Coverage |
|---|---|
| `test_config.py` | Config loading, validation, dot-path resolver, format helpers |
| `test_ingest.py` | CSV parsing, BOM handling, missing columns, empty fields, non-numeric values, duplicates, multi-field validation |
| `test_models.py` | Schema validation, type coercion, invalid literals |
| `test_ai_client.py` | Retry on 429/5xx/504, no retry on 400, JSON/Pydantic failures, quota exhaustion, client init, timeout config, blocked responses, regex false-positive prevention |
| `test_logger.py` | Log file creation, handler deduplication, level gating, audit trail |
| `test_prompts.py` | Prompt loading, missing files, whitespace stripping, BOM stripping, empty files |
| `test_pipeline.py` | End-to-end ingestion, output files, empty results, checkpoint save/load/corruption, legacy checkpoint format, Stage 1 cache roundtrip, output ordering, CLI args, config-driven CSV columns, full pipeline integration |

## How to Adapt to a New Domain

The pipeline is designed to be domain-agnostic. Three customization touchpoints are all you need to repurpose it for a different use case:

### 1. Edit `pipeline.yaml`

Define the input columns, field validations, prompt file paths, output column mappings, and display settings. This single file controls how data flows through the pipeline without touching any Python code.

### 2. Write new prompts in `prompts/`

Create domain-specific system prompts for each stage. Stage 1 handles the primary assessment; Stage 2 produces an action plan informed by Stage 1 results. Prompts are plain Markdown files referenced by path in `pipeline.yaml`.

### 3. Edit `src/pipeline/models.py`

Update the Pydantic schemas to match the structure you want the AI to return. The schemas enforce type safety and are passed directly to Gemini as `response_json_schema`, ensuring structured and predictable output.

---

**Example:** To adapt from financial risk assessment to, say, medical triage intake -- update `pipeline.yaml` with patient fields, write clinical assessment prompts, and define Pydantic models for triage severity and care plan output. The pipeline orchestration, checkpointing, logging, and retry logic all remain unchanged.

## AI Usage

This project was built with assistance from Claude Sonnet 4.6 (Anthropic). Specifically:

- **Test suite** -- All 90 tests were written by Sonnet 4.6
- **Code documentation** -- Sonnet 4.6 helped improve docstrings and inline documentation across the codebase
