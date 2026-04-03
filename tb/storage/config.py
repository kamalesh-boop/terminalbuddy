"""Load and save JSON configuration under the platform user config directory."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from platformdirs import user_config_dir

CONFIG_DIR = Path(user_config_dir("terminalbuddy", appauthor=False))
CONFIG_PATH = CONFIG_DIR / "config.json"

DEFAULT_CONFIG: dict[str, Any] = {
    "ai_provider": "groq",
    "groq_api_key": "",
    "groq_model": "llama-3.3-70b-versatile",
    "ollama_model": "qwen2.5-coder:7b",
    "ollama_base_url": "http://localhost:11434",
    "safety_mode": "confirm",
    "shell": "auto",
    "show_explanations": False,
    "plain_ui": True,
    "max_history": 500,
    "theme": "dark",
}


def _ensure_dir() -> None:
    """Create the config directory if it does not exist."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)


def load_config() -> dict[str, Any]:
    """Load configuration from disk, merging with defaults for missing keys."""
    _ensure_dir()
    if not CONFIG_PATH.is_file():
        return dict(DEFAULT_CONFIG)
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return dict(DEFAULT_CONFIG)
    merged = dict(DEFAULT_CONFIG)
    for key, value in data.items():
        if key in DEFAULT_CONFIG:
            merged[key] = value
    return merged


def save_config(config: dict[str, Any]) -> None:
    """Persist the full configuration dict to JSON."""
    _ensure_dir()
    CONFIG_PATH.write_text(
        json.dumps(config, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def get_setting(key: str) -> Any:
    """Return a single setting value from the merged configuration."""
    cfg = load_config()
    if key not in cfg:
        raise KeyError(key)
    return cfg[key]


def set_setting(key: str, value: Any) -> None:
    """Update one setting and save the configuration."""
    if key not in DEFAULT_CONFIG:
        raise KeyError(key)
    cfg = load_config()
    cfg[key] = value
    save_config(cfg)


def is_configured() -> bool:
    """Return True if the user has a usable AI setup (Groq key or Ollama selected)."""
    cfg = load_config()
    provider = cfg.get("ai_provider", "groq")
    if provider == "groq":
        key = (cfg.get("groq_api_key") or "").strip()
        return bool(key)
    if provider == "ollama":
        return True
    return False
