"""Solar Monitor — Universal AI-ready home solar & battery monitoring platform."""

from __future__ import annotations

import os
from pathlib import Path

__version__ = "0.3.1"


def load_env() -> None:
    """Load .env from the current working directory, falling back to XDG config dir.

    Checks ``./.env`` first, then ``$XDG_CONFIG_HOME/solar-monitor/.env``
    (default ``~/.config/solar-monitor/.env``) so Homebrew and global installs
    work cleanly from any working directory.
    """
    if os.getenv("SOLAR_NO_DOTENV", "").lower() in ("1", "true", "yes"):
        return
    try:
        from dotenv import load_dotenv

        cwd_env = Path.cwd() / ".env"
        if cwd_env.is_file():
            load_dotenv(dotenv_path=cwd_env)

        xdg_cfg = Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config"))
        user_env = xdg_cfg / "solar-monitor" / ".env"
        if user_env.is_file():
            load_dotenv(dotenv_path=user_env, override=False)
    except Exception:
        pass


def get_data_dir() -> Path:
    """Resolve a writable directory for SQLite DB and widget snapshot files.

    Priority:
    1. Explicit ``SOLAR_DATA_DIR`` environment variable
    2. Project checkout root when running from source (contains ``pyproject.toml``)
    3. ``~/.local/share/solar-monitor`` for installed wheel / pipx / uvx environments
    """
    explicit = os.getenv("SOLAR_DATA_DIR", "").strip()
    if explicit:
        path = Path(explicit).expanduser()
        path.mkdir(parents=True, exist_ok=True)
        return path

    repo_candidate = Path(__file__).resolve().parents[2]
    if (repo_candidate / "pyproject.toml").is_file() and os.access(repo_candidate, os.W_OK):
        return repo_candidate

    xdg = Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    data_dir = xdg / "solar-monitor"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir
