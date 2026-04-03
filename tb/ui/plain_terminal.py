"""No-Rich, script-friendly prompts and messages (stdout stays clean for piping)."""

from __future__ import annotations

import sys


def err(msg: str) -> None:
    """Write a line to stderr."""
    print(msg, file=sys.stderr)


def plain_confirm_run() -> bool:
    """True if the user presses Enter to run; False if they type n/no to skip."""
    err("Press Enter to run, or type n then Enter to skip.")
    try:
        line = input().strip().lower()
    except EOFError:
        return False
    return line not in ("n", "no")


def plain_print_execution(stdout: str, stderr: str, exit_code: int) -> None:
    """Print subprocess output without panels or colors."""
    if stdout:
        sys.stdout.write(stdout)
        if not stdout.endswith("\n"):
            sys.stdout.write("\n")
    if stderr:
        sys.stderr.write(stderr)
        if not stderr.endswith("\n"):
            sys.stderr.write("\n")
    if exit_code != 0:
        err(f"(exit {exit_code})")
