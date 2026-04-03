"""Typer entry point for the `tb` CLI."""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timezone
from typing import Any, Optional

import typer

from tb import __version__
from tb.ai.base import AIProvider
from tb.ai.groq_provider import GroqProvider
from tb.ai.ollama_provider import OllamaProvider
from tb.core.commander import detect_shell_name, get_command, get_os_info
from tb.core.executor import (
    classify_shell_for_run,
    execute_command,
    is_dangerous_command,
    normalize_windows_command_line,
)
from tb.core.explainer import explain
from tb.core.fixer import fix_last_command
from tb.logfile import log_exception
from tb.storage import history as history_store
from tb.storage.config import DEFAULT_CONFIG, is_configured, load_config, save_config, set_setting
from tb.storage.history import HistoryEntry, format_explanation_with_stderr, trim_to_max
from tb.storage.last_cmd import read_last_generated, save_last_generated
from tb.ui import display
from tb.ui import plain_terminal as plain
from tb.ui.display import get_console
from tb.ui.prompts import confirm_execution


def _plain_ui(cfg: dict[str, Any]) -> bool:
    """When True, no Rich panels: print command only, plain prompts."""
    return bool(cfg.get("plain_ui", True))

app = typer.Typer(
    name="tb",
    help="terminalbuddy - AI-powered terminal assistant",
    add_completion=False,
)

# First argv token after the program name: if not one of these, the whole tail is
# natural language and gets rewritten to `tb run <joined text>` before Typer runs.
_TOP_LEVEL_COMMANDS = frozenset(
    {
        "fix",
        "explain",
        "ask",
        "history",
        "setup",
        "copy",
        "config",
        "run",
        "--help",
        "-h",
        "--version",
    },
)


def _patch_argv_for_natural_language() -> None:
    """Rewrite `tb <text...>` (no subcommand) into `tb run <joined text>` for Typer."""
    argv = sys.argv
    if len(argv) < 2:
        return
    first = argv[1]
    if first in _TOP_LEVEL_COMMANDS or first.startswith("-"):
        return
    rest = argv[1:]
    sys.argv = [argv[0], "run", " ".join(rest)]


def _get_provider(cfg: dict[str, Any]) -> AIProvider:
    """Instantiate the configured AI backend."""
    prov = cfg.get("ai_provider", "groq")
    if prov == "groq":
        key = (cfg.get("groq_api_key") or "").strip()
        if not key:
            raise RuntimeError("Groq API key missing. Run 'tb config set-key'.")
        return GroqProvider(api_key=key, model=str(cfg.get("groq_model", "llama-3.3-70b-versatile")))
    return OllamaProvider(
        model=str(cfg.get("ollama_model", "qwen2.5-coder:7b")),
        base_url=str(cfg.get("ollama_base_url", "http://localhost:11434")),
    )


def _shell_kind(cfg: dict[str, Any]) -> str:
    """Resolve shell kind for subprocess execution."""
    name = detect_shell_name(str(cfg.get("shell", "auto")))
    return classify_shell_for_run(name)


async def _maybe_run_command(
    console: Any,
    cfg: dict[str, Any],
    command: str,
    ai_explanation: str,
    *,
    input_text: str | None,
    provider_name: str,
    shell_label: str,
    was_fixed: int,
) -> None:
    """Confirm or auto-run a command, execute it, and record history."""
    use_plain = _plain_ui(cfg)
    dangerous = is_dangerous_command(command)
    run_it = False
    if dangerous:
        if use_plain:
            plain.err("Warning: this command may delete or overwrite data.")
        else:
            display.show_warning(console, "Warning: potentially destructive command.")
    if use_plain:
        run_it = plain.plain_confirm_run()
    elif dangerous or cfg.get("safety_mode") != "auto":
        run_it = confirm_execution(command)
    elif cfg.get("safety_mode") == "auto":
        display.show_warning(console, "[auto] Running shortly. Press Ctrl+C to cancel.")
        try:
            for i in range(2, 0, -1):
                console.print(f"Running in {i}...", style=display.C_WARN)
                await asyncio.sleep(1)
            run_it = True
        except asyncio.CancelledError:
            raise
        except KeyboardInterrupt:
            display.show_warning(console, "Cancelled.")
            return

    if not run_it:
        entry = HistoryEntry(
            id=None,
            timestamp=datetime.now(timezone.utc).isoformat(),
            input_text=input_text,
            command=command,
            explanation=ai_explanation,
            exit_code=None,
            was_fixed=was_fixed,
            provider=provider_name,
            shell=shell_label,
        )
        history_store.add_entry(entry)
        trim_to_max(int(cfg.get("max_history", 500)))
        return

    sk = _shell_kind(cfg)
    exec_result = execute_command(command, sk)
    if use_plain:
        plain.plain_print_execution(exec_result.stdout, exec_result.stderr, exec_result.exit_code)
        if exec_result.exit_code != 0:
            plain.err("Tip: tb fix may suggest a corrected command.")
    else:
        display.show_execution_result(console, exec_result)
    expl = format_explanation_with_stderr(
        ai_explanation,
        exec_result.stderr if exec_result.exit_code != 0 else None,
    )
    entry = HistoryEntry(
        id=None,
        timestamp=datetime.now(timezone.utc).isoformat(),
        input_text=input_text,
        command=command,
        explanation=expl,
        exit_code=exec_result.exit_code,
        was_fixed=was_fixed,
        provider=provider_name,
        shell=shell_label,
    )
    history_store.add_entry(entry)
    trim_to_max(int(cfg.get("max_history", 500)))


async def _run_natural_language(user_input: str) -> None:
    """Generate a command from English and optionally execute it."""
    cfg = load_config()
    console = get_console()
    use_plain = _plain_ui(cfg)
    if not is_configured():
        if use_plain:
            plain.err("Not configured. Run: tb setup")
        else:
            display.show_error(console, "Not configured. Run tb setup first.")
        return
    try:
        provider = _get_provider(cfg)
    except RuntimeError as e:
        if use_plain:
            plain.err(str(e))
        else:
            display.show_error(console, str(e))
        return

    try:
        if use_plain:
            result = await get_command(user_input, provider)
        else:
            with display.status_context(console, "Thinking..."):
                result = await get_command(user_input, provider)
    except RuntimeError as e:
        if use_plain:
            plain.err(str(e))
        else:
            display.show_error(console, str(e))
        return
    except Exception as e:
        log_exception("get_command", e)
        if use_plain:
            plain.err("Something went wrong. See log file for details.")
        else:
            display.show_error(console, "Something went wrong. See log file for details.")
        return

    if not result.command.strip():
        if use_plain:
            plain.err("The model did not return a command.")
        else:
            display.show_error(console, "The model did not return a command.")
        return

    result.command = normalize_windows_command_line(result.command)
    save_last_generated(result.command)
    prov_name = str(cfg.get("ai_provider", "groq"))
    shell_label = detect_shell_name(str(cfg.get("shell", "auto")))

    if use_plain:
        print(result.command)
    else:
        show_plain = not bool(cfg.get("show_explanations"))
        display.show_command_result(console, result, include_explanation=show_plain)
        if cfg.get("show_explanations"):
            display.show_explanation(console, result.explanation)

    try:
        await _maybe_run_command(
            console,
            cfg,
            result.command,
            result.explanation,
            input_text=user_input,
            provider_name=prov_name,
            shell_label=shell_label,
            was_fixed=0,
        )
    except KeyboardInterrupt:
        if use_plain:
            plain.err("Interrupted.")
        else:
            display.show_warning(console, "Interrupted.")


async def _run_fix() -> None:
    """Suggest a fix for the last failed command."""
    console = get_console()
    cfg = load_config()
    use_plain = _plain_ui(cfg)
    if not is_configured():
        if use_plain:
            plain.err("Not configured. Run: tb setup")
        else:
            display.show_error(console, "Not configured. Run 'tb setup' first.")
        return
    failed = history_store.get_last_failed()
    if failed is None:
        if use_plain:
            plain.err("No failed command in history.")
        else:
            display.show_warning(console, "No failed command found in history.")
        return
    from tb.storage.history import get_stderr_from_entry

    err = get_stderr_from_entry(failed.explanation) or failed.explanation or ""
    if use_plain:
        plain.err(f"Failed command: {failed.command}")
        plain.err(f"Error:\n{err}")
    else:
        console.print(f"Last failed command: {failed.command}", style=display.C_PRIMARY)
        console.print(f"Error was:\n{err}", style=display.C_MUTED)
    try:
        provider = _get_provider(cfg)
    except RuntimeError as e:
        if use_plain:
            plain.err(str(e))
        else:
            display.show_error(console, str(e))
        return
    try:
        if use_plain:
            fixed = await fix_last_command(provider)
        else:
            with display.status_context(console, "Figuring out what went wrong..."):
                fixed = await fix_last_command(provider)
    except RuntimeError as e:
        if use_plain:
            plain.err(str(e))
        else:
            display.show_error(console, str(e))
        return
    except Exception as e:
        log_exception("fix_last_command", e)
        if use_plain:
            plain.err("Could not fix command.")
        else:
            display.show_error(console, "Could not fix command.")
        return

    if fixed is None or not fixed.command.strip():
        if use_plain:
            plain.err("No fix suggestion available.")
        else:
            display.show_error(console, "No fix suggestion available.")
        return

    fixed.command = normalize_windows_command_line(fixed.command)
    save_last_generated(fixed.command)
    if use_plain:
        print(fixed.command)
    else:
        display.show_command_result(console, fixed, include_explanation=not bool(cfg.get("show_explanations")))
        if cfg.get("show_explanations"):
            display.show_explanation(console, fixed.explanation)

    try:
        await _maybe_run_command(
            console,
            cfg,
            fixed.command,
            fixed.explanation,
            input_text=f"(fix for) {failed.command}",
            provider_name=str(cfg.get("ai_provider", "groq")),
            shell_label=detect_shell_name(str(cfg.get("shell", "auto"))),
            was_fixed=1,
        )
    except KeyboardInterrupt:
        if use_plain:
            plain.err("Interrupted.")
        else:
            display.show_warning(console, "Interrupted.")


def _version_text(cfg: dict[str, Any]) -> str:
    """Build --version output."""
    prov = cfg.get("ai_provider", "groq")
    model = cfg.get("groq_model") if prov == "groq" else cfg.get("ollama_model")
    return f"terminalbuddy {__version__} - provider={prov} model={model}"


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(False, "--version", help="Show version and exit."),
) -> None:
    """Default entry: welcome screen or first-time setup when no subcommand is used."""
    cfg = load_config()
    console = get_console()
    if version:
        if _plain_ui(cfg):
            print(_version_text(cfg))
        else:
            console.print(_version_text(cfg))
        raise typer.Exit(0)
    if ctx.invoked_subcommand is not None:
        return
    try:
        if not is_configured():
            run_setup_wizard()
            return
        if _plain_ui(cfg):
            print("terminalbuddy")
            print('  tb "what you want"  -> prints command; Enter to run')
            print("  tb fix   tb history   tb config ui rich   (panels)")
        else:
            display.show_welcome(console, cfg)
            console.print(
                "\nQuick help: [bold cyan]tb \"your task\"[/bold cyan] · "
                "[bold cyan]tb fix[/bold cyan] · "
                "[bold cyan]tb history[/bold cyan] · "
                "[bold cyan]tb config show[/bold cyan]\n",
            )
    except KeyboardInterrupt:
        if _plain_ui(cfg):
            plain.err("Goodbye.")
        else:
            display.show_warning(console, "Goodbye.")


@app.command("run")
def cmd_run(
    text: list[str] = typer.Argument(
        ...,
        help="Describe what you want to do in plain English.",
        metavar="TEXT",
    ),
) -> None:
    """Generate a shell command from natural language (also used when you type `tb \"...\"` with no subcommand)."""
    query = " ".join(text).strip()
    if not query:
        cfg = load_config()
        if _plain_ui(cfg):
            plain.err('Missing text. Example: tb "show my ip"')
        else:
            display.show_error(get_console(), "Missing text: use tb run \"your request\" or tb \"your request\".")
        raise typer.Exit(1)
    try:
        asyncio.run(_run_natural_language(query))
    except KeyboardInterrupt:
        if _plain_ui(load_config()):
            plain.err("Interrupted.")
        else:
            display.show_warning(get_console(), "Goodbye.")


@app.command("fix", help="Auto-fix the last failed command using AI.")
def cmd_fix() -> None:
    """Entry for `tb fix`."""
    try:
        asyncio.run(_run_fix())
    except KeyboardInterrupt:
        if _plain_ui(load_config()):
            plain.err("Interrupted.")
        else:
            display.show_warning(get_console(), "Interrupted.")


@app.command("explain", help="Explain what a shell command does.")
def cmd_explain(
    command: str = typer.Argument(..., help="Shell command string to analyze."),
) -> None:
    """Explain a command via the configured AI provider."""
    console = get_console()
    cfg = load_config()
    use_plain = _plain_ui(cfg)
    if not is_configured():
        if use_plain:
            plain.err("Not configured. Run: tb setup")
        else:
            display.show_error(console, "Not configured. Run 'tb setup' first.")
        raise typer.Exit(1)
    try:
        provider = _get_provider(cfg)
    except RuntimeError as e:
        if use_plain:
            plain.err(str(e))
        else:
            display.show_error(console, str(e))
        raise typer.Exit(1)

    async def _go() -> str:
        if use_plain:
            return await explain(command, provider)
        with display.status_context(console, "Analyzing command..."):
            return await explain(command, provider)

    try:
        text = asyncio.run(_go())
        if use_plain:
            print(text)
        else:
            display.show_explanation(console, text)
    except RuntimeError as e:
        if use_plain:
            plain.err(str(e))
        else:
            display.show_error(console, str(e))
        raise typer.Exit(1)
    except KeyboardInterrupt:
        if use_plain:
            plain.err("Interrupted.")
        else:
            display.show_warning(console, "Interrupted.")
    except Exception as e:
        log_exception("explain", e)
        if use_plain:
            plain.err("Could not explain command.")
        else:
            display.show_error(console, "Could not explain command.")
        raise typer.Exit(1)


@app.command("ask", help="Ask a terminal or coding question.")
def cmd_ask(
    question: str = typer.Argument(..., help="Question to answer."),
) -> None:
    """Answer a free-form question."""
    console = get_console()
    cfg = load_config()
    use_plain = _plain_ui(cfg)
    if not is_configured():
        if use_plain:
            plain.err("Not configured. Run: tb setup")
        else:
            display.show_error(console, "Not configured. Run 'tb setup' first.")
        raise typer.Exit(1)
    try:
        provider = _get_provider(cfg)
    except RuntimeError as e:
        if use_plain:
            plain.err(str(e))
        else:
            display.show_error(console, str(e))
        raise typer.Exit(1)

    ctx = f"OS: {get_os_info()}"

    async def _go() -> str:
        if use_plain:
            return await provider.answer_question(question, ctx)
        with display.status_context(console, "Thinking..."):
            return await provider.answer_question(question, ctx)

    try:
        ans = asyncio.run(_go())
        if use_plain:
            print(ans)
        else:
            display.show_explanation(console, ans)
    except RuntimeError as e:
        if use_plain:
            plain.err(str(e))
        else:
            display.show_error(console, str(e))
        raise typer.Exit(1)
    except KeyboardInterrupt:
        if use_plain:
            plain.err("Interrupted.")
        else:
            display.show_warning(console, "Interrupted.")
    except Exception as e:
        log_exception("ask", e)
        if use_plain:
            plain.err("Could not get an answer.")
        else:
            display.show_error(console, "Could not get an answer.")
        raise typer.Exit(1)


@app.command("history", help="Show command history and statistics.")
def cmd_history(
    limit: int = typer.Option(20, "--limit", "-n", help="Max rows to show."),
    search: Optional[str] = typer.Option(None, "--search", "-s", help="Filter by substring."),
    failed_only: bool = typer.Option(False, "--failed", help="Only failed commands."),
    stats_only: bool = typer.Option(False, "--stats", help="Show aggregate stats."),
) -> None:
    """Browse or summarize stored command history."""
    console = get_console()
    cfg = load_config()
    use_plain = _plain_ui(cfg)
    if stats_only:
        if use_plain:
            s = history_store.get_stats()
            print(f"total={s['total']} success_rate={s['success_rate']:.1f}%")
        else:
            display.show_stats(console, history_store.get_stats())
        return
    if search:
        entries = history_store.search_history(search)
    else:
        entries = history_store.get_recent(limit=limit)
    if failed_only:
        entries = [e for e in entries if e.exit_code is not None and e.exit_code != 0]
    if use_plain:
        for e in entries[:limit]:
            st = "?" if e.exit_code is None else str(e.exit_code)
            print(f"{e.timestamp}\t{st}\t{e.command}")
    else:
        display.show_history_table(console, entries[:limit])


config_app = typer.Typer(help="View or change terminalbuddy settings.")
app.add_typer(config_app, name="config")


@config_app.command("show", help="Print current configuration (API key masked).")
def config_show() -> None:
    """Display JSON-like settings summary."""
    console = get_console()
    cfg = load_config()
    if _plain_ui(cfg):
        for k, v in sorted(cfg.items()):
            if k == "groq_api_key":
                key = str(v or "")
                masked = "(not set)"
                if key:
                    masked = key[:4] + "..." + key[-4:] if len(key) > 8 else "****"
                print(f"{k}={masked}")
            else:
                print(f"{k}={v}")
    else:
        display.show_provider_status(console, cfg)
        for k, v in cfg.items():
            if k == "groq_api_key":
                continue
            console.print(f"  {k}: {v}", style=display.C_MUTED)
        key = str(cfg.get("groq_api_key") or "")
        masked = "(not set)"
        if key:
            masked = key[:4] + "…" + key[-4:] if len(key) > 8 else "****"
        console.print(f"  groq_api_key: {masked}", style=display.C_MUTED)


@config_app.command("set-key", help="Set your Groq API key interactively.")
def config_set_key() -> None:
    """Prompt for a new Groq API key and save it."""
    console = get_console()
    cfg = load_config()
    if _plain_ui(cfg):
        print("https://console.groq.com/", file=sys.stderr)
    else:
        console.print("Get a key at https://console.groq.com/", style=display.C_MUTED)
    key = input("Groq API key: ").strip()
    if not key:
        if _plain_ui(cfg):
            plain.err("Empty key.")
        else:
            display.show_error(console, "Empty key.")
        raise typer.Exit(1)
    set_setting("groq_api_key", key)
    if _plain_ui(cfg):
        print("saved")
    else:
        display.show_success(console, "API key saved.")


@config_app.command("provider", help="Switch between groq and ollama.")
def config_provider(
    name: Optional[str] = typer.Argument(None, help="groq or ollama"),
) -> None:
    """Set ai_provider."""
    console = get_console()
    cfg = load_config()
    if name not in ("groq", "ollama", None):
        if _plain_ui(cfg):
            plain.err("Provider must be groq or ollama.")
        else:
            display.show_error(console, "Provider must be 'groq' or 'ollama'.")
        raise typer.Exit(1)
    if name is None:
        cur = cfg.get("ai_provider", "groq")
        name = "ollama" if cur == "groq" else "groq"
    set_setting("ai_provider", name)
    if _plain_ui(cfg):
        print(f"provider={name}")
    else:
        display.show_success(console, f"Provider set to {name}.")


@config_app.command("safety", help="Toggle confirm vs auto execution mode.")
def config_safety() -> None:
    """Flip between confirm and auto safety modes."""
    console = get_console()
    cfg = load_config()
    cur = cfg.get("safety_mode", "confirm")
    nxt = "auto" if cur == "confirm" else "confirm"
    set_setting("safety_mode", nxt)
    if _plain_ui(cfg):
        print(f"safety_mode={nxt}")
    else:
        display.show_success(console, f"Safety mode: {nxt}")


@config_app.command("model", help="Change the active model name.")
def config_model(
    model: Optional[str] = typer.Argument(None, help="Model id (Groq or Ollama)."),
) -> None:
    """Update groq_model or ollama_model based on current provider."""
    console = get_console()
    cfg = load_config()
    if model is None:
        if _plain_ui(cfg):
            plain.err("Pass a model name.")
        else:
            display.show_error(console, "Pass a model name, e.g. llama-3.3-70b-versatile")
        raise typer.Exit(1)
    if cfg.get("ai_provider") == "groq":
        set_setting("groq_model", model)
    else:
        set_setting("ollama_model", model)
    if _plain_ui(cfg):
        print(f"model={model}")
    else:
        display.show_success(console, f"Model set to {model}.")


@config_app.command("reset", help="Reset configuration to defaults.")
def config_reset() -> None:
    """Overwrite config with DEFAULT_CONFIG."""
    save_config(dict(DEFAULT_CONFIG))
    cfg = load_config()
    if _plain_ui(cfg):
        print("reset ok")
    else:
        display.show_success(get_console(), "Configuration reset to defaults.")


@config_app.command("ui", help="plain (no panels) or rich (colored UI).")
def config_ui(
    mode: Optional[str] = typer.Argument(None, help="plain | rich (omit to toggle)"),
) -> None:
    """Set plain_ui: plain = command on stdout only; rich = Rich panels."""
    cfg = load_config()
    if mode is None:
        nxt = not bool(cfg.get("plain_ui", True))
        set_setting("plain_ui", nxt)
        if nxt:
            print("plain_ui=true")
        else:
            print("plain_ui=false")
        return
    m = mode.strip().lower()
    if m not in ("plain", "rich"):
        if _plain_ui(cfg):
            plain.err("Use: tb config ui plain   or   tb config ui rich")
        else:
            display.show_error(get_console(), "Use: tb config ui plain | rich")
        raise typer.Exit(1)
    set_setting("plain_ui", m == "plain")
    print(f"plain_ui={m == 'plain'}")


@app.command("setup", help="Run the first-time setup wizard.")
def cmd_setup() -> None:
    """Interactive onboarding."""
    try:
        run_setup_wizard()
    except KeyboardInterrupt:
        if _plain_ui(load_config()):
            plain.err("Setup cancelled.")
        else:
            display.show_warning(get_console(), "Setup cancelled.")


def run_setup_wizard() -> None:
    """Multi-step configuration for new users."""
    cfg = load_config()
    console = get_console()
    use_plain = _plain_ui(cfg)
    if use_plain:
        print("terminalbuddy setup", file=sys.stderr)
    else:
        display.show_welcome(console, cfg)
        console.print("\n[bold]Step 1[/bold] - Choose AI backend\n", style=display.C_PRIMARY)
    if use_plain:
        print("Step 1 - AI backend [g=groq / o=ollama]", file=sys.stderr)
    p = input("Use [g] Groq (cloud) or [o] Ollama (local)? [g/o]: ").strip().lower()
    if p == "o":
        set_setting("ai_provider", "ollama")
        if use_plain:
            print("Checking Ollama...", file=sys.stderr)
        else:
            console.print("Checking Ollama...", style=display.C_MUTED)
        try:
            import ollama

            cfg = load_config()
            ollama.Client(host=str(cfg.get("ollama_base_url", "http://localhost:11434"))).list()
        except Exception:
            if use_plain:
                plain.err("Ollama isn't running. Start: ollama serve")
            else:
                display.show_error(console, "Ollama isn't running. Start with: ollama serve")
            return
        model = input(
            f"Model name [{cfg.get('ollama_model')}]: ",
        ).strip() or str(cfg.get("ollama_model"))
        set_setting("ollama_model", model)
    else:
        set_setting("ai_provider", "groq")
        if use_plain:
            print("https://console.groq.com/", file=sys.stderr)
        else:
            console.print("Get an API key at https://console.groq.com/", style=display.C_MUTED)
        key = input("Enter Groq API key: ").strip()
        if not key:
            if use_plain:
                plain.err("API key required for Groq.")
            else:
                display.show_error(console, "API key required for Groq.")
            return
        set_setting("groq_api_key", key)

    if use_plain:
        print("Step 2 - [c] confirm before run / [a] auto", file=sys.stderr)
    else:
        console.print("\n[bold]Step 2[/bold] - Safety mode\n", style=display.C_PRIMARY)
    s = input("Use [c] confirm (recommended) or [a] auto run? [c/a]: ").strip().lower()
    set_setting("safety_mode", "auto" if s == "a" else "confirm")

    if use_plain:
        print("Step 3 - quick test", file=sys.stderr)
    else:
        console.print("\n[bold]Step 3[/bold] - Test\n", style=display.C_PRIMARY)
    try:
        asyncio.run(_run_natural_language("print the current directory path"))
    except RuntimeError:
        pass

    if use_plain:
        print("Done. Try: tb \"your task\"", file=sys.stderr)
    else:
        console.print(
            "\n[bold green]You're set![/bold green]\n\n"
            "Try:\n"
            '  tb "list all files larger than 100MB"\n'
            '  tb "find and kill process on port 8080"\n'
            "  tb fix\n"
            "  tb history\n",
            style=display.C_MUTED,
        )


@app.command("copy", help="Copy the last generated command to the clipboard.")
def cmd_copy() -> None:
    """Copy last generated shell command via pyperclip."""
    import pyperclip

    console = get_console()
    cfg = load_config()
    last = read_last_generated()
    if not last:
        if _plain_ui(cfg):
            plain.err("No generated command yet.")
        else:
            display.show_error(console, "No generated command yet.")
        raise typer.Exit(1)
    pyperclip.copy(last)
    if _plain_ui(cfg):
        print("copied")
    else:
        display.show_success(console, "Copied to clipboard! [OK]")


def run() -> None:
    """Allow `python -m tb` style execution."""
    try:
        _patch_argv_for_natural_language()
        app()
    except KeyboardInterrupt:
        try:
            if _plain_ui(load_config()):
                plain.err("Goodbye.")
            else:
                display.show_warning(get_console(), "Goodbye.")
        except Exception:
            plain.err("Goodbye.")


if __name__ == "__main__":
    run()
