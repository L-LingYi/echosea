"""Externalized prompt template loader (safe around literal JSON braces)."""

import re
from pathlib import Path
from typing import Any

_VAR_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


class PromptLoader:
    """Loads markdown prompt templates from config/prompts/."""

    def __init__(self, prompts_dir: Path | str | None = None) -> None:
        if prompts_dir is None:
            # Default: <repo_root>/config/prompts
            prompts_dir = Path(__file__).resolve().parents[3] / "config" / "prompts"
        self._dir = Path(prompts_dir)

    def load(self, name: str, **variables: Any) -> str:
        filename = name if name.endswith(".md") else f"{name}.md"
        path = self._dir / filename
        raw = path.read_text(encoding="utf-8")
        if not variables:
            return raw

        def _replace(match: re.Match[str]) -> str:
            key = match.group(1)
            return str(variables[key]) if key in variables else match.group(0)

        return _VAR_RE.sub(_replace, raw)
