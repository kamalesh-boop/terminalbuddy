"""Abstract AI provider and shared result types for command generation."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class CommandResult:
    """Structured output from command generation or fix operations."""

    command: str
    explanation: str
    confidence: float
    warnings: list[str] = field(default_factory=list)
    alternatives: list[str] = field(default_factory=list)


class AIProvider(ABC):
    """Interface for Groq, Ollama, or other backends."""

    @abstractmethod
    async def generate_command(
        self,
        user_input: str,
        shell: str,
        os_info: str,
        recent_history: list[str],
    ) -> CommandResult:
        """Turn natural language into a shell command with metadata."""

    @abstractmethod
    async def explain_command(self, command: str, shell: str) -> str:
        """Return a markdown explanation of what the command does."""

    @abstractmethod
    async def fix_command(
        self,
        failed_command: str,
        error_output: str,
        shell: str,
        os_info: str,
    ) -> CommandResult:
        """Suggest a corrected command given stderr or error text."""

    @abstractmethod
    async def answer_question(self, question: str, context: str) -> str:
        """Answer a general terminal or coding question."""
