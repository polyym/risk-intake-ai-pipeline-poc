"""Tests for the prompt loader."""

import pytest

from src.pipeline.prompts import load_prompt


class TestLoadPrompt:
    def test_loads_existing_prompt(self, tmp_path):
        """load_prompt should return the stripped content of a prompt file."""
        prompt_file = tmp_path / "test_prompt.md"
        prompt_file.write_text("  You are a helpful assistant.  \n\n", encoding="utf-8")

        result = load_prompt(prompt_file)
        assert result == "You are a helpful assistant."

    def test_missing_file_raises(self, tmp_path):
        """load_prompt should raise FileNotFoundError for missing files."""
        with pytest.raises(FileNotFoundError, match="Prompt file not found"):
            load_prompt(tmp_path / "nonexistent.md")

    def test_preserves_internal_whitespace(self, tmp_path):
        """Internal newlines and formatting should be preserved."""
        content = "Line one.\n\nLine two.\n  - Bullet point."
        prompt_file = tmp_path / "multi.md"
        prompt_file.write_text(content, encoding="utf-8")

        result = load_prompt(prompt_file)
        assert "Line one.\n\nLine two." in result
        assert "- Bullet point." in result

    def test_empty_file_returns_empty_string(self, tmp_path):
        """An empty prompt file should return an empty string."""
        prompt_file = tmp_path / "empty.md"
        prompt_file.write_text("", encoding="utf-8")

        result = load_prompt(prompt_file)
        assert result == ""

    def test_strips_bom(self, tmp_path):
        """UTF-8 BOM should be stripped via utf-8-sig encoding."""
        prompt_file = tmp_path / "bom.md"
        prompt_file.write_bytes(b"\xef\xbb\xbfHello, world!")

        result = load_prompt(prompt_file)
        assert result == "Hello, world!"
        assert "\ufeff" not in result
