"""Ollama local API implementation of AIProvider."""

from __future__ import annotations

import asyncio

import ollama

from tb.ai.base import AIProvider, CommandResult
from tb.ai.groq_provider import JSON_SCHEMA_HINT, SYSTEM_PROMPT, _command_result_from_dict, _extract_json_object
from tb.logfile import log_exception


class OllamaProvider(AIProvider):
    """Local Ollama chat using the official Python SDK."""

    def __init__(self, model: str, base_url: str) -> None:
        """Configure model name and server base URL."""
        self._model = model
        self._client = ollama.Client(host=base_url.rstrip("/"))

    def _chat_sync(self, user_content: str, strict_json_retry: bool) -> str:
        """Synchronous ollama.chat call."""
        content = user_content
        if strict_json_retry:
            content = (
                user_content
                + "\n\nIMPORTANT: Reply with ONLY valid minified JSON, no markdown, no commentary."
            )
        try:
            resp = self._client.chat(
                model=self._model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT + "\n" + JSON_SCHEMA_HINT},
                    {"role": "user", "content": content},
                ],
            )
        except ollama.ResponseError as e:
            if "not found" in str(e).lower() or "pull" in str(e).lower():
                raise RuntimeError(
                    f"Model not found. Pull with: ollama pull {self._model}",
                ) from None
            raise
        except ConnectionError as e:
            raise RuntimeError(
                "Ollama is not running. Start it with: ollama serve",
            ) from e
        except Exception as e:
            err = str(e).lower()
            if "connection" in err or "refused" in err or "10061" in err:
                raise RuntimeError(
                    "Ollama is not running. Start it with: ollama serve",
                ) from None
            raise
        msg = resp.get("message") or {}
        return (msg.get("content") or "").strip()

    async def _complete_json(self, user_content: str) -> CommandResult:
        """Parse JSON from Ollama with one strict retry."""
        loop = asyncio.get_event_loop()
        try:
            text = await loop.run_in_executor(None, lambda: self._chat_sync(user_content, False))
        except RuntimeError:
            raise
        except Exception as e:
            log_exception("Ollama _complete_json", e)
            raise RuntimeError(
                "Ollama is not running. Start it with: ollama serve",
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
        """Produce a shell command from natural language via Ollama."""
        hist = "\n".join(f"- {h}" for h in recent_history[-5:]) or "(none)"
        user_content = f"""User request: {user_input}

Environment:
- Shell: {shell}
- OS: {os_info}
- Recent commands:
{hist}

Return JSON only as specified."""
        return await self._complete_json(user_content)

    async def explain_command(self, command: str, shell: str) -> str:
        """Return markdown documentation for a shell command."""
        user_content = f"""Explain this {shell} command in markdown with sections:
What it does, flags/options, examples, and dangers.

Command: {command}

Return markdown only, no JSON."""
        loop = asyncio.get_event_loop()

        def _call() -> str:
            resp = self._client.chat(
                model=self._model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_content},
                ],
            )
            msg = resp.get("message") or {}
            return (msg.get("content") or "").strip()

        try:
            return await loop.run_in_executor(None, _call)
        except Exception as e:
            log_exception("Ollama explain_command", e)
            raise RuntimeError(
                "Ollama is not running. Start it with: ollama serve",
            ) from None

    async def fix_command(
        self,
        failed_command: str,
        error_output: str,
        shell: str,
        os_info: str,
    ) -> CommandResult:
        """Suggest a fix for a failed command."""
        user_content = f"""The following command failed on {os_info} with shell {shell}.

Failed command:
{failed_command}

Error output:
{error_output}

Diagnose the issue and return a corrected command as JSON only (same schema as command generation).
"""
        return await self._complete_json(user_content)

    async def answer_question(self, question: str, context: str) -> str:
        """Plain-text Q&A."""
        user_content = f"""Context:\n{context}\n\nQuestion:\n{question}\n\nAnswer clearly in plain text."""
        loop = asyncio.get_event_loop()

        def _call() -> str:
            resp = self._client.chat(
                model=self._model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_content},
                ],
            )
            msg = resp.get("message") or {}
            return (msg.get("content") or "").strip()

        try:
            return await loop.run_in_executor(None, _call)
        except Exception as e:
            log_exception("Ollama answer_question", e)
            raise RuntimeError(
                "Ollama is not running. Start it with: ollama serve",
            ) from None
