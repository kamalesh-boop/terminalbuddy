"""Rich-based terminal output helpers for terminalbuddy."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from rich.console import Console, Group
from rich.markdown import Markdown
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.table import Table
from rich.text import Text

from tb.ai.base import CommandResult
from tb.core.executor import ExecutionResult
from tb.storage.history import HistoryEntry

# Dark theme palette (per spec).
C_PRIMARY = "bright_cyan"
C_SUCCESS = "bright_green"
C_ERROR = "bright_red"
C_WARN = "bright_yellow"
C_MUTED = "grey70"
C_ACCENT = "bright_magenta"


def get_console(theme: str = "dark") -> Console:
    """Return a Console; theme is reserved for future light-mode tweaks."""
    return Console(highlight=False, legacy_windows=False)


def show_welcome(console: Console, config: dict[str, Any]) -> None:
    """Render the splash panel with provider, model, and safety badges."""
    ascii_title = Text()
    ascii_title.append(">> ", style=C_PRIMARY)
    ascii_title.append("terminalbuddy\n", style=f"bold {C_ACCENT}")
    ascii_title.append(
        "+------------------------------+\n"
        "|  T E R M I N A L B U D D Y   |\n"
        "+------------------------------+\n",
        style=C_MUTED,
    )
    subtitle = Text("Your AI-powered terminal companion\n", style=C_MUTED)
    prov = config.get("ai_provider", "groq")
    model = (
        config.get("groq_model")
        if prov == "groq"
        else config.get("ollama_model")
    )
    safety = config.get("safety_mode", "confirm")
    badges = Text()
    badges.append(f" Provider: {prov} ", style=f"bold {C_PRIMARY}")
    badges.append(f" Model: {model} ", style=C_MUTED)
    badges.append(
        f" Safety: {safety} ",
        style=C_WARN if safety == "confirm" else C_SUCCESS,
    )
    if safety == "auto":
        badges.append(" [auto] ", style=f"bold {C_WARN}")
    body = Group(ascii_title, subtitle, badges)
    console.print(Panel(body, border_style=C_PRIMARY, title="[bold]welcome[/bold]"))


def _truncate(s: str, max_len: int) -> str:
    """Shorten long text for compact terminal output."""
    s = s.strip()
    if len(s) <= max_len:
        return s
    return s[: max_len - 3] + "..."


def show_command_result(
    console: Console,
    result: CommandResult,
    *,
    include_explanation: bool = True,
) -> None:
    """Show a short suggested command and optional explanation (no confidence bar)."""
    cmd_line = Text(result.command, style=f"bold {C_PRIMARY}")
    console.print(
        Panel(
            cmd_line,
            title="Suggested command (copy or run below)",
            border_style=C_ACCENT,
        ),
    )
    if include_explanation:
        console.print(
            Text("Why: ", style=C_MUTED),
            end="",
        )
        console.print(_truncate(result.explanation, 320), style=C_MUTED)
    if result.warnings:
        console.print(Text("[!] ", style=C_WARN), end="")
        console.print(" ".join(result.warnings), style=C_WARN)
    if result.alternatives:
        console.print(
            Text(
                "Other options: " + " | ".join(_truncate(a, 80) for a in result.alternatives[:2]),
                style=C_MUTED,
            ),
        )


def show_execution_result(console: Console, result: ExecutionResult) -> None:
    """Show command output in one clear block; on failure, hint at tb fix."""
    ok = result.exit_code == 0
    title = "Done" if ok else "Command failed"
    style = C_SUCCESS if ok else C_ERROR
    out = (result.stdout or "").strip()
    err = (result.stderr or "").strip()
    if ok:
        main_text = out if out else "(no output from command)"
        body_text = Text("OUTPUT\n", style=C_MUTED)
        body_text.append(main_text + "\n", style=C_SUCCESS)
    else:
        combined = err or out or "(no error text)"
        body_text = Text("OUTPUT / ERROR\n", style=C_MUTED)
        body_text.append(combined + "\n", style=C_ERROR)
    body_text.append(
        Text(
            f"\nExit: {result.exit_code}   Time: {result.duration:.2f}s",
            style=C_MUTED,
        ),
    )
    console.print(Panel(body_text, title=title, border_style=style))
    if not ok:
        console.print(
            Text("Tip: run tb fix to try a corrected command.", style=C_WARN),
        )


def show_explanation(console: Console, explanation: str) -> None:
    """Render markdown explanation inside a panel."""
    md = Markdown(explanation)
    console.print(Panel(md, title="Explanation", border_style=C_PRIMARY))


def show_history_table(console: Console, entries: list[HistoryEntry]) -> None:
    """Print a table of history rows."""
    table = Table(show_header=True, header_style=f"bold {C_PRIMARY}")
    table.add_column("#", style=C_MUTED, justify="right")
    table.add_column("Time", style=C_MUTED)
    table.add_column("Command", style=C_ACCENT)
    table.add_column("Status", style=C_MUTED)
    table.add_column("Provider", style=C_MUTED)
    for i, e in enumerate(entries, start=1):
        status = "-"
        if e.exit_code is not None:
            status = "ok" if e.exit_code == 0 else f"err {e.exit_code}"
        ts = e.timestamp
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            ts = dt.strftime("%Y-%m-%d %H:%M")
        except ValueError:
            pass
        cmd = e.command
        if len(cmd) > 60:
            cmd = cmd[:57] + "..."
        table.add_row(str(i), ts, cmd, status, e.provider or "-")
    console.print(table)


def show_stats(console: Console, stats: dict[str, Any]) -> None:
    """Show aggregate usage statistics."""
    total = stats.get("total", 0)
    rate = stats.get("success_rate", 0.0)
    if rate > 80:
        rate_style = C_SUCCESS
    elif rate > 60:
        rate_style = C_WARN
    else:
        rate_style = C_ERROR
    lines = [
        Text(f"Total commands run: {total}\n", style=C_MUTED),
        Text("Success rate: ", style=C_MUTED),
        Text(f"{rate:.1f}%\n", style=rate_style),
        Text(f"Favorite provider: {stats.get('favorite_provider') or '-'}\n", style=C_MUTED),
        Text(f"Commands today: {stats.get('commands_today', 0)}\n", style=C_MUTED),
        Text(f"Commands this week: {stats.get('commands_this_week', 0)}\n", style=C_MUTED),
    ]
    top = stats.get("top_commands") or []
    if top:
        lines.append(Text("\nMost used commands:\n", style=f"bold {C_PRIMARY}"))
        for cmd, cnt in top:
            lines.append(Text(f"  - {cmd[:70]} -- {cnt}x\n", style=C_MUTED))
    console.print(Panel(Group(*lines), title="History stats", border_style=C_ACCENT))


def show_provider_status(console: Console, config: dict[str, Any]) -> None:
    """Show provider, model, and masked API key state."""
    prov = config.get("ai_provider", "groq")
    key = str(config.get("groq_api_key") or "")
    masked = "(not set)"
    if key:
        masked = key[:4] + "…" + key[-4:] if len(key) > 8 else "****"
    lines = Group(
        Text(f"Provider: {prov}", style=C_PRIMARY),
        Text(
            f"Model: {config.get('groq_model') if prov == 'groq' else config.get('ollama_model')}",
            style=C_MUTED,
        ),
        Text(f"Groq API key: {masked}", style=C_MUTED),
        Text(f"Ollama URL: {config.get('ollama_base_url')}", style=C_MUTED),
    )
    console.print(Panel(lines, title="AI backend", border_style=C_PRIMARY))


def show_error(console: Console, message: str) -> None:
    """User-facing error panel (no Python tracebacks)."""
    console.print(
        Panel(
            Text(f"[X] {message}", style=C_ERROR),
            border_style=C_ERROR,
            title="Error",
        ),
    )


def show_success(console: Console, message: str) -> None:
    """Positive feedback panel."""
    console.print(
        Panel(
            Text(f"[OK] {message}", style=C_SUCCESS),
            border_style=C_SUCCESS,
        ),
    )


def show_warning(console: Console, message: str) -> None:
    """Non-fatal warning panel."""
    console.print(
        Panel(
            Text(f"[!] {message}", style=C_WARN),
            border_style=C_WARN,
        ),
    )


def loading_spinner(console: Console, message: str) -> Progress:
    """Return a Rich Progress instance for indeterminate loading (use as context manager)."""
    return Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console,
        transient=True,
    )


def status_context(console: Console, message: str):
    """Return a status spinner context manager for short AI waits."""
    return console.status(message, spinner="dots", spinner_style=C_PRIMARY)
