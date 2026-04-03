# terminalbuddy (`tb`)

AI-powered terminal assistant: turn plain English into shell commands, explain commands, fix failures, and keep contextual history. Supports **Groq** (cloud) and **Ollama** (local).

## Requirements

- Python 3.11+
- Windows (PowerShell/CMD), macOS (zsh/bash), or Linux (bash)

## Install (development)

```bash
cd terminalbuddy
python -m venv venv

# Windows
venv\Scripts\activate

# macOS / Linux
source venv/bin/activate

pip install -e .
```

## First run

```bash
tb setup
```

Or set a Groq API key from [console.groq.com](https://console.groq.com/):

```bash
tb config set-key
```

## Usage

| Command | Description |
|--------|-------------|
| `tb "what you want"` | Generate a command, explain it, run with confirm or auto mode |
| `tb fix` | Fix the last failed command using AI |
| `tb explain "command"` | Markdown explanation of a command |
| `tb ask "question"` | Terminal / coding Q&A |
| `tb history` | Recent runs (`--stats`, `--search`, `--failed`) |
| `tb config show` | Settings (API key masked) |
| `tb copy` | Copy last generated command to clipboard |
| `tb setup` | Run the setup wizard again |

Safety: **confirm** mode asks before each run; **auto** mode counts down 2 seconds (Ctrl+C to cancel). Destructive-looking commands show a short warning, then the same confirm step.

## Configuration

JSON config lives in the platform user config directory (`platformdirs.user_config_dir("terminalbuddy")`). History is SQLite in the user data directory.

## Distribution

```bash
pip install pipx
pipx install /path/to/terminalbuddy
```

## License

MIT (add your license as needed).
