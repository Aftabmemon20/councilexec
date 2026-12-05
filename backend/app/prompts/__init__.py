"""Versioned prompt registry package for CouncilExec."""

from app.prompts.registry import (
    PROMPT_VERSION,
    PromptTemplate,
    get_prompt,
)

__all__ = ["PROMPT_VERSION", "PromptTemplate", "get_prompt"]
