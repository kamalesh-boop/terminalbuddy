"""Interactive confirmation and selection prompts."""

from __future__ import annotations

import pyperclip
from rich.panel import Panel
from tb.ui.display import C_PRIMARY, C_WARN, get_console


def confirm_execution(command: str) -> bool:
    """Show the command and ask to run, cancel, or copy to clipboard."""
    console = get_console()
    console.print(
        Panel(command, title="Run this command?", border_style=C_PRIMARY),
    )
    console.print("[y] yes  [n] no  [c] copy only", style=C_WARN)
    while True:
        choice = input("Choose (y/n/c): ").strip().lower()
        if choice in ("c", "copy"):
            pyperclip.copy(command)
            console.print("Copied to clipboard.")
            return False
        if choice in ("y", "yes", "run"):
            return True
        if choice in ("n", "no", "cancel", ""):
            return False
        console.print("Please enter y, n, or c.", style=C_WARN)


def choose_from_alternatives(alternatives: list[str]) -> str:
    """Let the user pick one alternative by number; returns empty string if cancelled."""
    console = get_console()
    if not alternatives:
        return ""
    for i, alt in enumerate(alternatives, start=1):
        console.print(f"  [{i}] {alt}", style=C_PRIMARY)
    raw = input("Enter number (or Enter to skip): ").strip()
    if not raw.isdigit():
        return ""
    idx = int(raw)
    if 1 <= idx <= len(alternatives):
        return alternatives[idx - 1]
    return ""
