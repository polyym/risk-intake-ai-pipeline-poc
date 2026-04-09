"""Prompt loader for the Risk Intake AI Pipeline.

System prompts live in external files under the prompts/ directory,
making them easy to review, version-control, and swap for different
domains.
"""

from __future__ import annotations

from pathlib import Path


def load_prompt(file_path: str | Path) -> str:
    """Read a prompt file and return its contents as a string.

    Args:
        file_path: Path to the prompt file (absolute or
            relative to project root).

    Returns:
        The full text content of the prompt file.

    Raises:
        FileNotFoundError: If the prompt file does not exist.
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(
            f"Prompt file not found: {path}"
        )
    return path.read_text(encoding="utf-8-sig").strip()
