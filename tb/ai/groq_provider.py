"""Groq cloud API implementation of AIProvider."""

from __future__ import annotations

import asyncio
import json
import re
import sys
from typing import Any

from groq import Groq
from groq import APIError, APIConnectionError, RateLimitError

from tb.ai.base import AIProvider, CommandResult
from tb.logfile import log_exception

SYSTEM_PROMPT = """You are terminalbuddy, an expert terminal
assistant. You help users run terminal commands safely and
efficiently. You know bash, zsh, PowerShell, and CMD deeply.

Rules:
- Generate ONLY the exact command, nothing else in command field
- Windows CMD: use IF ... GEQ / LEQ / NEQ for numeric compares (never >= or <= inside IF; they break CMD)
- Prefer PowerShell on Windows for non-trivial file listings when the user shell is CMD
- Always explain what the command does clearly
- Warn about destructive operations (rm -rf, format, etc)
- Suggest safer alternatives when relevant
- Consider the user's OS and shell
- Use the user's command history for context
- Never generate commands that could cause data loss without warning
- Response must be valid JSON matching the schema provided"""

JSON_SCHEMA_HINT = """
Respond with ONLY a JSON object (no markdown fences) with keys:
"command", "explanation", "confidence" (0-1), "warnings" (array of strings),
"alternatives" (array of strings).
"""


def _extract_json_object(text: str) -> dict[str, Any] | None:
    """Parse JSON from model output, allowing surrounding whitespace or prose."""
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{[\s\S]*\}\s*$", text)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            return None
    return None


def _command_result_from_dict(data: dict[str, Any], fallback_explanation: str) -> CommandResult:
    """Build CommandResult from parsed JSON with safe defaults."""
    cmd = str(data.get("command", "")).strip()
    expl = str(data.get("explanation", fallback_explanation))
    conf = float(data.get("confidence", 0.8))
    conf = max(0.0, min(1.0, conf))
    warnings = data.get("warnings") or []
    alts = data.get("alternatives") or []
    if not isinstance(warnings, list):
        warnings = [str(warnings)]
    else:
        warnings = [str(w) for w in warnings]
    if not isinstance(alts, list):
        alts = [str(alts)]
    else:
        alts = [str(a) for a in alts]
    return CommandResult(
        command=cmd,
        explanation=expl,
        confidence=conf,
        warnings=warnings,
        alternatives=alts,
    )


class GroqProvider(AIProvider):
    """Groq-backed LLM using the official SDK."""

    def __init__(self, api_key: str, model: str) -> None:
        """Store credentials and model id for chat completions."""
        self._api_key = api_key
        self._model = model
        self._client = Groq(api_key=api_key)

    def _chat_sync(self, user_content: str, strict_json_retry: bool) -> str:
        """Synchronous Groq chat completion; used from async via to_thread."""
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT + "\n" + JSON_SCHEMA_HINT},
            {"role": "user", "content": user_content},
        ]
        if strict_json_retry:
            messages[1]["content"] = (
                user_content
                + "\n\nIMPORTANT: Reply with ONLY valid minified JSON, no markdown, no commentary."
            )
        try:
            resp = self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                temperature=0.2,
            )
        except RateLimitError as e:
            raise e
        except APIConnectionError as e:
            raise e
        except APIError as e:
            raise e
        choice = resp.choices[0]
        return (choice.message.content or "").strip()

    async def _complete_json(self, user_content: str) -> CommandResult:
        """Request JSON from Groq with one retry on parse failure."""
        loop = asyncio.get_event_loop()
        try:
            text = await loop.run_in_executor(None, lambda: self._chat_sync(user_content, False))
        except RateLimitError:
            print("Rate limit hit. Waiting 60 seconds...", file=sys.stderr)
            await asyncio.sleep(60)
            text = await loop.run_in_executor(None, lambda: self._chat_sync(user_content, False))
        except APIConnectionError:
            raise RuntimeError(
                "No internet connection. Switch to Ollama: tb config provider",
            ) from None
        data = _extract_json_object(text)
        if data is None:
            text2 = await loop.run_in_executor(None, lambda: self._chat_sync(user_content, True))
            data = _extract_json_object(text2)
        if data is None:
            return CommandResult(
                command="",
                explanation=text[:2000],
                confidence=0.3,
                warnings=["Could not parse JSON from model; showing raw response snippet."],
                alternatives=[],
            )
        return _command_result_from_dict(data, "Generated command")

    async def generate_command(
        self,
        user_input: str,
        shell: str,
        os_info: str,
        recent_history: list[str],
    ) -> CommandResult:
        """Produce a shell command from natural language via Groq."""
        hist = "\n".join(f"- {h}" for h in recent_history[-5:]) or "(none)"
        user_content = f"""User request: {user_input}

Environment:
- Shell: {shell}
- OS: {os_info}
- Recent commands:
{hist}

Return JSON only as specified."""
        try:
            return await self._complete_json(user_content)
        except RuntimeError:
            raise
        except APIError as e:
            msg = str(e).lower()
            if "invalid" in msg and "api" in msg:
                raise RuntimeError("Invalid API key. Run 'tb config set-key'") from None
            log_exception("Groq generate_command", e)
            raise RuntimeError("Groq request failed. Check your API key and network.") from None
        except Exception as e:
            log_exception("Groq generate_command", e)
            raise RuntimeError("Groq request failed unexpectedly.") from None

    async def explain_command(self, command: str, shell: str) -> str:
        """Return markdown documentation for a shell command."""
        user_content = f"""Explain this {shell} command in markdown with sections:
What it does, flags/options, examples, and dangers.

Command: {command}

Return markdown only, no JSON."""
        loop = asyncio.get_event_loop()

        def _call() -> str:
            resp = self._client.chat.completions.create(
                model=self._model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_content},
                ],
                temperature=0.3,
            )
            return (resp.choices[0].message.content or "").strip()

        try:
            return await loop.run_in_executor(None, _call)
        except APIConnectionError:
            raise RuntimeError(
                "No internet connection. Switch to Ollama: tb config provider",
            ) from None
        except APIError as e:
            log_exception("Groq explain_command", e)
            raise RuntimeError("Could not explain command.") from None

    async def fix_command(
        self,
        failed_command: str,
        error_output: str,
        shell: str,
        os_info: str,
    ) -> CommandResult:
        """Suggest a fix for a failed command using error output."""
        user_content = f"""The following command failed on {os_info} with shell {shell}.

Failed command:
{failed_command}

Error output:
{error_output}

Diagnose the issue and return a corrected command as JSON only (same schema as command generation).
"""
        try:
            return await self._complete_json(user_content)
        except APIError as e:
            log_exception("Groq fix_command", e)
            raise RuntimeError("Could not fix command via Groq.") from None

    async def answer_question(self, question: str, context: str) -> str:
        """Plain-text Q&A about terminals and scripting."""
        user_content = f"""Context:\n{context}\n\nQuestion:\n{question}\n\nAnswer clearly in plain text."""
        loop = asyncio.get_event_loop()

        def _call() -> str:
            resp = self._client.chat.completions.create(
                model=self._model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_content},
                ],
                temperature=0.4,
            )
            return (resp.choices[0].message.content or "").strip()

        try:
            return await loop.run_in_executor(None, _call)
        except APIConnectionError:
            raise RuntimeError(
                "No internet connection. Switch to Ollama: tb config provider",
            ) from None
        except APIError as e:
            log_exception("Groq answer_question", e)
            raise RuntimeError("Could not get an answer.") from None
