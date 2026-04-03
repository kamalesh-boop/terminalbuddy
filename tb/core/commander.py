"""Orchestrate natural-language to shell command generation."""

from __future__ import annotations

import os
import platform

import shellingham

from tb.ai.base import AIProvider, CommandResult
from tb.storage import history as history_store


def detect_shell_name(config_shell: str) -> str:
    """Resolve shell label: use config when not 'auto', else shellingham."""
    if config_shell and config_shell != "auto":
        return config_shell
    detected = shellingham.detect_shell()
    if detected:
        return detected[0]
    if platform.system() == "Windows":
        return "powershell"
    return "bash"


def get_os_info() -> str:
    """Return a short OS description including current working directory."""
    sys_name = platform.system()
    rel = platform.release()
    cwd = os.getcwd()
    return f"{sys_name} {rel} (cwd: {cwd})"


async def get_command(user_input: str, provider: AIProvider) -> CommandResult:
    """Build context (shell, OS, recent commands) and call the AI provider."""
    from tb.storage.config import get_setting

    cfg_shell = str(get_setting("shell"))
    shell = detect_shell_name(cfg_shell)
    os_info = get_os_info()
    recent = history_store.get_recent(limit=5)
    recent_cmds = [e.command for e in reversed(recent)]
    return await provider.generate_command(
        user_input=user_input,
        shell=shell,
        os_info=os_info,
        recent_history=recent_cmds,
    )
