"""Thin wrapper around provider command explanation."""

from __future__ import annotations

from tb.ai.base import AIProvider


async def explain(command: str, provider: AIProvider) -> str:
    """Return a formatted markdown explanation for a shell command string."""
    from tb.core.commander import detect_shell_name
    from tb.storage.config import get_setting

    cfg_shell = str(get_setting("shell"))
    shell = detect_shell_name(cfg_shell)
    return await provider.explain_command(command, shell)
