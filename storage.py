"""Shared helpers for reading and writing the JSON config files.

Used by both the bot and the dashboard so they agree on paths, names,
colors and how files are written.
"""
import json
import os
import re
import tempfile

from settings import BASE_DIR

CONFIGS_DIR = os.path.join(BASE_DIR, "configs")
TICKETS_DIR = os.path.join(BASE_DIR, "tickets")

PANEL_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
CONFIG_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}\.json$")

RECEIPT_CONFIG = "receipt_config.json"
VOUCH_CONFIG = "vouch_config.json"
VOUCH_THANKS_CONFIG = "vouch_thanks_config.json"


class ConfigError(Exception):
    """A config file is missing, unreadable or has an invalid name."""


def is_valid_panel_name(name):
    return bool(name) and bool(PANEL_NAME_RE.match(name))


def is_valid_config_name(name):
    return bool(name) and bool(CONFIG_NAME_RE.match(name))


def panel_path(panel):
    if not is_valid_panel_name(panel):
        raise ConfigError(f"Invalid panel name: {panel!r}")
    return os.path.join(TICKETS_DIR, panel.lower(), "config.json")


def config_path(filename):
    if not is_valid_config_name(filename):
        raise ConfigError(f"Invalid config file name: {filename!r}")
    return os.path.join(CONFIGS_DIR, filename)


def load_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        raise ConfigError(f"File not found: {os.path.relpath(path, BASE_DIR)}")
    except json.JSONDecodeError as e:
        raise ConfigError(f"{os.path.relpath(path, BASE_DIR)} is not valid JSON: {e}")
    if not isinstance(data, dict):
        raise ConfigError(f"{os.path.relpath(path, BASE_DIR)} must contain a JSON object")
    return data


def save_json(path, data):
    """Write JSON atomically so a reader never sees a half-written file."""
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def load_panel(panel):
    return load_json(panel_path(panel))


def load_config(filename):
    return load_json(config_path(filename))


def list_panels():
    if not os.path.isdir(TICKETS_DIR):
        return []
    return sorted(
        d for d in os.listdir(TICKETS_DIR)
        if is_valid_panel_name(d) and os.path.isfile(os.path.join(TICKETS_DIR, d, "config.json"))
    )


def list_configs():
    if not os.path.isdir(CONFIGS_DIR):
        return []
    return sorted(f for f in os.listdir(CONFIGS_DIR) if is_valid_config_name(f))


def parse_color(value, default=0x2F3136):
    """Accept '#42f7f7', '42f7f7', '0x42f7f7' or an int. Returns an int, or default if invalid."""
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value if 0 <= value <= 0xFFFFFF else default
    if isinstance(value, str):
        text = value.strip().lower()
        if text.startswith("#"):
            text = text[1:]
        elif text.startswith("0x"):
            text = text[2:]
        if re.fullmatch(r"[0-9a-f]{6}|[0-9a-f]{3}", text):
            if len(text) == 3:
                text = "".join(c * 2 for c in text)
            return int(text, 16)
    return default


def is_valid_color(value):
    sentinel = -1
    return parse_color(value, default=sentinel) != sentinel


def form_fields(panel_config):
    """Form questions for a panel. Older files used 'form_options'; both are accepted."""
    fields = panel_config.get("form_fields")
    if fields is None:
        fields = panel_config.get("form_options")
    return [f for f in (fields or []) if isinstance(f, dict) and f.get("label")]


# ---------------------------------------------------------------------------
# Purchase history (for receipt totals)
# ---------------------------------------------------------------------------

DATA_DIR = os.path.join(BASE_DIR, "data")
PURCHASES_FILE = "purchases.json"


def parse_amount(text):
    """'$1,250.50' -> 1250.5. Returns None if it isn't a positive amount."""
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        value = float(text)
    else:
        cleaned = re.sub(r"[^\d.\-]", "", str(text or ""))
        if not re.fullmatch(r"-?\d+(\.\d+)?|-?\.\d+", cleaned):
            return None
        value = float(cleaned)
    return round(value, 2) if value > 0 else None


def format_amount(value, symbol="$"):
    return f"{symbol}{value:,.2f}"


def _purchases_path():
    return os.path.join(DATA_DIR, PURCHASES_FILE)


def load_purchases():
    path = _purchases_path()
    if not os.path.exists(path):
        return {}
    return load_json(path)


def record_purchase(user_id, amount, item, staff_id, when):
    """Add a purchase and return (total spent, number of purchases) for that customer."""
    data = load_purchases()
    history = data.setdefault(str(user_id), [])
    history.append({"amount": amount, "item": item, "by": str(staff_id), "date": when})
    save_json(_purchases_path(), data)
    return customer_totals(user_id, data)


def customer_totals(user_id, data=None):
    data = load_purchases() if data is None else data
    history = data.get(str(user_id), [])
    return round(sum(float(p.get("amount", 0)) for p in history), 2), len(history)
