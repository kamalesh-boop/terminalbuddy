"""Run shell commands with timeouts and classify risky command strings."""

from __future__ import annotations

import base64
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Sequence

EXEC_TIMEOUT_SEC = 30

# Known catastrophic patterns (substring match, case-insensitive where noted).
DANGEROUS_SUBSTRINGS: Sequence[str] = (
    "rm -rf /",
    "rm -rf /*",
    "format c:",
    "format c :",
    "mkfs",
    "dd if=/dev/zero",
    ":(){:|:&};:",
    "del /f /s /q c:\\",
)

# Single ">" overwrite (not ">=", "2>&1", ">>", etc.).
_REDIRECT_OVERWRITE = re.compile(r"(?<![><=&])\s>(?!=)\s*[^\s&|]+")
_SUDO_DESTRUCTIVE = re.compile(
    r"sudo\s+.*\b(rm|mkfs|dd|chmod|chown|fdisk|parted)\b",
    re.IGNORECASE,
)


@dataclass
class ExecutionResult:
    """Captured output and timing from a subprocess run."""

    stdout: str
    stderr: str
    exit_code: int
    duration: float
    command: str


def is_dangerous_command(command: str) -> bool:
    """Return True if the command matches known destructive patterns."""
    c = command.strip()
    low = c.lower()
    for sub in DANGEROUS_SUBSTRINGS:
        if sub.lower() in low:
            return True
    if "rm" in low and re.search(r"rm\s+(-[a-z]*r[a-z]*f|-[a-z]*f[a-z]*r)\s+", low):
        if re.search(r"\s/(?:\s|$)|/\*", c):
            return True
    if _REDIRECT_OVERWRITE.search(c) and not re.search(r">>", c):
        return True
    if _SUDO_DESTRUCTIVE.search(c):
        return True
    if re.search(r"\bformat\b", low) and ("c:" in low or "/dev/" in low):
        return True
    return False


def classify_shell_for_run(shell_hint: str) -> str:
    """Map detected or configured shell to powershell | cmd | bash | zsh."""
    s = (shell_hint or "").lower()
    if "pwsh" in s or "powershell" in s:
        return "powershell"
    if "cmd" in s and ("cmd.exe" in s or s.endswith("cmd")):
        return "cmd"
    if "zsh" in s:
        return "zsh"
    if "bash" in s or "sh" in s:
        return "bash"
    return "bash"


def _powershell_exe() -> str:
    """Resolve path to powershell.exe or pwsh.exe."""
    return str(shutil.which("pwsh") or shutil.which("powershell") or "powershell")


def infer_powershell_for_windows(command: str, shell_kind: str) -> str:
    """Use PowerShell to run snippets that are clearly PS even if the user shell is cmd."""
    if shell_kind == "powershell":
        return shell_kind
    low = command.lower()
    markers_lower = (
        "get-childitem",
        "where-object",
        "select-object",
        "remove-item",
        "set-location",
        "get-process",
        "stop-process",
        "invoke-webrequest",
        "write-host",
        "foreach-object",
        "measure-object",
        "sort-object",
        "get-content",
        "set-content",
        "add-content",
    )
    if "$_" in command or any(m in low for m in markers_lower):
        return "powershell"
    if re.search(r"\bgci\b", low):
        return "powershell"
    return shell_kind


def _is_full_powershell_invocation(command: str) -> bool:
    """True if the line starts with powershell/pwsh (nested invocation)."""
    low = command.strip().lower()
    return low.startswith("powershell") or low.startswith("pwsh ")


def _normalize_cmd_escaping(command: str) -> str:
    """Remove JSON-style \\" sequences so cmd.exe sees normal quotes (fixes \\"delims=\\")."""
    c = command.strip()
    while '\\"' in c:
        c = c.replace('\\"', '"')
    return c


def normalize_windows_command_line(command: str) -> str:
    """Apply Windows quote cleanup before showing or saving a generated command."""
    if sys.platform == "win32":
        return _normalize_cmd_escaping(command)
    return command


def build_argv(command: str, shell_kind: str) -> list[str]:
    """Build subprocess argv for the given shell kind."""
    if shell_kind == "powershell":
        ps = _powershell_exe()
        if sys.platform == "win32":
            # -EncodedCommand avoids cmd.exe and argv mangling eating $_ and quotes.
            enc = base64.b64encode(command.encode("utf-16-le")).decode("ascii")
            return [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc]
        return [ps, "-NoProfile", "-Command", command]
    if shell_kind == "cmd":
        return [os_cmd_exe(), "/c", command]
    sh = shutil.which(shell_kind) or shutil.which("bash") or "/bin/bash"
    return [sh, "-c", command]


def os_cmd_exe() -> str:
    """Return path to cmd.exe on Windows or 'cmd' as fallback."""
    if sys.platform == "win32":
        return str(shutil.which("cmd") or "cmd.exe")
    return "cmd"


def execute_command(command: str, shell_kind: str) -> ExecutionResult:
    """Run a command in the given shell kind with a 30-second timeout."""
    if sys.platform == "win32":
        command = _normalize_cmd_escaping(command)
        shell_kind = infer_powershell_for_windows(command, shell_kind)
    # Full `powershell -Command "..."` line: run through default shell (same as pasting in CMD).
    if sys.platform == "win32" and _is_full_powershell_invocation(command):
        return _run_windows_cmd_shell_line(command)
    # CMD batch: subprocess [cmd,/c,...] mangles quotes in FOR /F; shell=True matches manual paste.
    if sys.platform == "win32" and shell_kind == "cmd":
        return _run_windows_cmd_shell_line(command)
    argv = build_argv(command, shell_kind)
    start = time.perf_counter()
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=EXEC_TIMEOUT_SEC,
            encoding="utf-8",
            errors="replace",
        )
        duration = time.perf_counter() - start
        return ExecutionResult(
            stdout=proc.stdout or "",
            stderr=proc.stderr or "",
            exit_code=int(proc.returncode),
            duration=duration,
            command=command,
        )
    except subprocess.TimeoutExpired as e:
        duration = time.perf_counter() - start
        out = (e.stdout or b"").decode("utf-8", errors="replace") if e.stdout else ""
        err = (e.stderr or b"").decode("utf-8", errors="replace") if e.stderr else ""
        err = (err + "\nCommand timed out after 30 seconds.").strip()
        return ExecutionResult(
            stdout=out,
            stderr=err,
            exit_code=124,
            duration=duration,
            command=command,
        )
    except OSError as e:
        duration = time.perf_counter() - start
        return ExecutionResult(
            stdout="",
            stderr=str(e),
            exit_code=1,
            duration=duration,
            command=command,
        )


def _run_windows_cmd_shell_line(command: str) -> ExecutionResult:
    """Run a one-liner through cmd.exe via shell=True (correct quoting for FOR /F and powershell -Command)."""
    start = time.perf_counter()
    try:
        proc = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            timeout=EXEC_TIMEOUT_SEC,
            encoding="utf-8",
            errors="replace",
        )
        duration = time.perf_counter() - start
        return ExecutionResult(
            stdout=proc.stdout or "",
            stderr=proc.stderr or "",
            exit_code=int(proc.returncode),
            duration=duration,
            command=command,
        )
    except subprocess.TimeoutExpired as e:
        duration = time.perf_counter() - start
        out = (e.stdout or b"").decode("utf-8", errors="replace") if e.stdout else ""
        err = (e.stderr or b"").decode("utf-8", errors="replace") if e.stderr else ""
        err = (err + "\nCommand timed out after 30 seconds.").strip()
        return ExecutionResult(
            stdout=out,
            stderr=err,
            exit_code=124,
            duration=duration,
            command=command,
        )
    except OSError as e:
        duration = time.perf_counter() - start
        return ExecutionResult(
            stdout="",
            stderr=str(e),
            exit_code=1,
            duration=duration,
            command=command,
        )
