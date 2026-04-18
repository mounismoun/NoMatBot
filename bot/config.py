from __future__ import annotations

import os
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
QUESTIONS_ROOT_DIR = DATA_DIR
ENV_FILE = ROOT_DIR / ".env"
ASSETS_DIR = ROOT_DIR / "assets"
GUILD_SETTINGS_FILE = DATA_DIR / "guild_settings.json"
PLAYER_STATS_FILE = DATA_DIR / "player_stats.json"


def get_env(name: str) -> str:
    return os.getenv(name, "").strip()


def load_env_file() -> None:
    if not ENV_FILE.exists():
        return

    for raw_line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def get_web_host() -> str:
    load_env_file()
    return get_env("READY_WEB_HOST") or "127.0.0.1"


def get_web_port() -> int:
    load_env_file()
    raw = get_env("READY_WEB_PORT")
    try:
        return int(raw) if raw else 18080
    except ValueError:
        return 18080


def is_web_base_url_explicit() -> bool:
    load_env_file()
    return bool(get_env("READY_WEB_BASE_URL"))


def get_web_base_url() -> str:
    load_env_file()
    explicit = get_env("READY_WEB_BASE_URL")
    if explicit:
        return explicit.rstrip("/")
    return f"http://{get_web_host()}:{get_web_port()}"


def load_token() -> str:
    load_env_file()
    token = get_env("DISCORD_BOT_TOKEN")
    if not token:
        raise RuntimeError(
            "DISCORD_BOT_TOKEN environment variable is missing. "
            "Copy .env.example to .env and set your bot token."
        )
    return token
