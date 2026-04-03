"""Fix the last failed command using AI and stored stderr."""

from __future__ import annotations

from tb.ai.base import AIProvider, CommandResult
from tb.core.commander import detect_shell_name, get_os_info
from tb.storage import history as history_store
from tb.storage.config import get_setting
from tb.storage.history import get_stderr_from_entry


async def fix_last_command(provider: AIProvider) -> CommandResult | None:
    """Load the last failed command and stderr from history and ask the model for a fix."""
    failed = history_store.get_last_failed()
    if failed is None:
        return None
    err = get_stderr_from_entry(failed.explanation)
    if not err and failed.explanation:
        err = failed.explanation
    if not err:
        err = "(no error output captured)"
    shell = detect_shell_name(str(get_setting("shell")))
    os_info = get_os_info()
    return await provider.fix_command(
        failed_command=failed.command,
        error_output=err,
        shell=shell,
        os_info=os_info,
    )
