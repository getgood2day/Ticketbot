"""Runtime settings, loaded from environment variables or a local .env file.

Copy .env.example to .env and fill it in. The .env file is git-ignored so the
bot token and dashboard password never end up in the repository.
"""
import os

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # python-dotenv is optional; plain env vars still work
    pass


def _int(name, default=0):
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        raise SystemExit(f"Setting {name} must be a number, got {raw!r}")


def _int_list(name):
    raw = os.getenv(name, "")
    out = []
    for part in raw.split(","):
        part = part.strip()
        if part:
            try:
                out.append(int(part))
            except ValueError:
                raise SystemExit(f"Setting {name} must be comma-separated numbers, got {part!r}")
    return out


def _str_list(name, default=""):
    raw = os.getenv(name, default)
    return [p.strip() for p in raw.split(",") if p.strip()]


BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Discord bot
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
GUILD_ID = _int("GUILD_ID")
LOG_CHANNEL_ID = _int("LOG_CHANNEL_ID")
VOUCHES_CHANNEL_ID = _int("VOUCHES_CHANNEL_ID")
# Who counts as staff, in addition to server admins and each panel's allowed_roles.
STAFF_ROLE_IDS = _int_list("STAFF_ROLE_IDS")
STAFF_ROLE_NAMES = _str_list("STAFF_ROLE_NAMES", "Support,Owner")
# Category used when a panel has no valid category_id.
DEFAULT_TICKET_CATEGORY = os.getenv("DEFAULT_TICKET_CATEGORY", "Tickets").strip() or "Tickets"

# Dashboard
DASHBOARD_USERNAME = os.getenv("DASHBOARD_USERNAME", "admin").strip() or "admin"
DASHBOARD_PASSWORD = os.getenv("DASHBOARD_PASSWORD", "")
DASHBOARD_SECRET_KEY = os.getenv("DASHBOARD_SECRET_KEY", "")
DASHBOARD_HOST = os.getenv("DASHBOARD_HOST", "127.0.0.1").strip() or "127.0.0.1"
DASHBOARD_PORT = _int("DASHBOARD_PORT", 5000)
DASHBOARD_DEBUG = os.getenv("DASHBOARD_DEBUG", "false").strip().lower() in ("1", "true", "yes")
