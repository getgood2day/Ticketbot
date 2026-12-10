"""Web dashboard for editing the bot's JSON config files.

Run with:  python app.py   (settings come from .env, see .env.example)
"""
import copy
import hmac
import json
import secrets

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, session, url_for
from flask_httpauth import HTTPBasicAuth

import settings
import storage
from storage import ConfigError

app = Flask(__name__)
app.secret_key = settings.DASHBOARD_SECRET_KEY or secrets.token_hex(32)
auth = HTTPBasicAuth()

# Keys the editor shows in their own sections instead of as plain fields.
SPECIAL_KEYS = {"dropdown_options", "use_dropdown", "form_fields", "form_options", "use_form"}


@auth.verify_password
def verify(username, password):
    if not settings.DASHBOARD_PASSWORD:
        return False
    user_ok = hmac.compare_digest(username or "", settings.DASHBOARD_USERNAME)
    pass_ok = hmac.compare_digest(password or "", settings.DASHBOARD_PASSWORD)
    return username if (user_ok and pass_ok) else None


# ---------------------------------------------------------------------------
# CSRF protection for the HTML form (the JSON API requires a JSON content type,
# which browsers can't send cross-site without a CORS preflight).
# ---------------------------------------------------------------------------

def csrf_token():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(16)
    return session["csrf_token"]


app.jinja_env.globals["csrf_token"] = csrf_token


def check_csrf():
    sent = request.form.get("csrf_token", "")
    if not sent or not hmac.compare_digest(sent, session.get("csrf_token", "")):
        abort(400, "Form expired or invalid. Reload the page and try again.")


# ---------------------------------------------------------------------------
# Flatten / rebuild helpers
# ---------------------------------------------------------------------------

def flatten(d, parent_key="", sep="."):
    """{'a': {'b': 1}} -> {'a.b': 1}. Lists are kept as values."""
    items = {}
    for k, v in d.items():
        new_key = f"{parent_key}{sep}{k}" if parent_key else k
        if isinstance(v, dict) and v:
            items.update(flatten(v, new_key, sep=sep))
        else:
            items[new_key] = v
    return items


def set_path(d, dotted, value, sep="."):
    keys = dotted.split(sep)
    ref = d
    for part in keys[:-1]:
        ref = ref.setdefault(part, {})
    ref[keys[-1]] = value


def coerce(key, raw, original):
    """Convert submitted text back to the type the field had before."""
    if isinstance(original, bool):
        return raw.strip().lower() == "true"
    if isinstance(original, int):
        try:
            return int(raw.strip())
        except ValueError:
            raise ValueError(f"{key} must be a whole number")
    if isinstance(original, float):
        try:
            return float(raw.strip())
        except ValueError:
            raise ValueError(f"{key} must be a number")
    if isinstance(original, (list, dict)):
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            raise ValueError(f"{key} must be valid JSON, for example [123, 456]")
        if not isinstance(value, type(original)):
            raise ValueError(f"{key} must be a JSON {'list' if isinstance(original, list) else 'object'}")
        return value
    if original is None:
        return raw if raw != "" else None
    return raw  # strings stay strings, even if they look like numbers


def validate(data):
    errors = []
    for key, value in flatten(data).items():
        if key.rsplit(".", 1)[-1] == "color" or key.endswith("_color"):
            if value not in (None, "") and not storage.is_valid_color(value):
                errors.append(f"{key}: '{value}' is not a valid color. Use a hex code like #42f7f7")
    link_url = data.get("link_url")
    if isinstance(link_url, str) and link_url.strip() and not link_url.strip().lower().startswith(("https://", "http://")):
        errors.append("link_url must start with https:// (or leave it empty to hide the link button)")
    ping_roles = data.get("ping_roles")
    if ping_roles is not None and (not isinstance(ping_roles, list)
                                   or not all(str(r).strip().isdigit() for r in ping_roles)):
        errors.append("ping_roles must be a list of role IDs, for example [123456789012345678]")
    for i, opt in enumerate(data.get("dropdown_options") or []):
        if not opt.get("title") or not opt.get("panel"):
            errors.append(f"Dropdown option {i + 1} needs a title and a panel")
        elif not storage.is_valid_panel_name(opt["panel"]):
            errors.append(f"Dropdown option {i + 1}: panel '{opt['panel']}' may only use letters, numbers, - and _")
    if len(data.get("dropdown_options") or []) > 25:
        errors.append("Discord allows at most 25 dropdown options")
    fields = data.get("form_fields") or []
    if len(fields) > 5:
        errors.append("Discord allows at most 5 form fields")
    for i, field in enumerate(fields):
        if not field.get("label"):
            errors.append(f"Form field {i + 1} needs a label")
        elif len(field["label"]) > 45:
            errors.append(f"Form field {i + 1}: label must be 45 characters or fewer")
    return errors


def build_updated(original, form, is_ticket_file):
    """Apply submitted form values to a copy of the original config."""
    updated = copy.deepcopy(original)
    for key, old_value in flatten(original).items():
        if key in SPECIAL_KEYS or key not in form:
            continue
        set_path(updated, key, coerce(key, form[key], old_value))

    if is_ticket_file:
        updated["use_dropdown"] = form.get("use_dropdown", "false") == "true"
        updated["use_form"] = form.get("use_form", "false") == "true"

        options = []
        for i in range(int(form.get("dropdown_count", 0) or 0)):
            title = form.get(f"dropdown_title_{i}", "").strip()
            panel = form.get(f"dropdown_panel_{i}", "").strip().lower()
            if not title and not panel:
                continue
            options.append({
                "title": title,
                "description": form.get(f"dropdown_description_{i}", "").strip(),
                "panel": panel,
            })
        updated["dropdown_options"] = options

        fields = []
        for i in range(int(form.get("form_count", 0) or 0)):
            label = form.get(f"form_label_{i}", "").strip()
            if not label:
                continue
            fields.append({
                "label": label,
                "placeholder": form.get(f"form_placeholder_{i}", "").strip(),
                "required": form.get(f"form_required_{i}", "false") == "true",
                "long": form.get(f"form_long_{i}", "false") == "true",
            })
        updated["form_fields"] = fields
        updated.pop("form_options", None)  # old name for form_fields
    return updated


def resolve_file(folder, name):
    """Return (path, is_ticket_file) or abort 404 for anything outside configs/ and tickets/."""
    try:
        if folder == "configs":
            return storage.config_path(name), False
        if folder == "tickets":
            return storage.panel_path(name), True
    except ConfigError:
        pass
    abort(404)


@app.template_filter("field_value")
def field_value(value):
    if isinstance(value, (list, dict)):
        return json.dumps(value)
    return "" if value is None else str(value)


def editor_context(**extra):
    ctx = dict(config_files=storage.list_configs(), panels=storage.list_panels())
    ctx.update(extra)
    return ctx


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

@app.route("/")
@auth.login_required
def index():
    return render_template("index.html", **editor_context())


@app.route("/edit/<folder>/<name>", methods=["GET", "POST"])
@auth.login_required
def edit_config(folder, name):
    filepath, is_ticket_file = resolve_file(folder, name)
    try:
        original = storage.load_json(filepath)
    except ConfigError as e:
        return render_template("editor.html", **editor_context(
            parsed={}, raw={}, file_label=f"{folder}/{name}", error=str(e), is_ticket_file=is_ticket_file)), 404

    if request.method == "POST":
        check_csrf()
        try:
            updated = build_updated(original, request.form, is_ticket_file)
            errors = validate(updated)
        except ValueError as e:
            errors = [str(e)]
        if errors:
            return render_template("editor.html", **editor_context(
                parsed=flatten(original), raw=original, file_label=f"{folder}/{name}",
                error=" · ".join(errors), is_ticket_file=is_ticket_file)), 400
        storage.save_json(filepath, updated)
        flash("Saved. The bot uses the new settings right away; repost a panel with /ticketpanel to update it.")
        return redirect(url_for("edit_config", folder=folder, name=name))

    return render_template("editor.html", **editor_context(
        parsed=flatten(original), raw=original, file_label=f"{folder}/{name}",
        error=None, is_ticket_file=is_ticket_file))


# ---------------------------------------------------------------------------
# JSON API
# ---------------------------------------------------------------------------

def _api_get(path):
    try:
        return jsonify(storage.load_json(path))
    except ConfigError as e:
        return jsonify({"error": str(e)}), 404


def _api_put(path):
    if not request.is_json:
        return jsonify({"error": "Send JSON with Content-Type: application/json"}), 415
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Body must be a JSON object"}), 400
    errors = validate(data)
    if errors:
        return jsonify({"error": errors}), 400
    storage.save_json(path, data)
    return jsonify({"message": "updated"})


@app.route("/api/configs/<name>", methods=["GET", "POST"])
@auth.login_required
def api_config(name):
    path, _ = resolve_file("configs", name)
    return _api_get(path) if request.method == "GET" else _api_put(path)


@app.route("/api/tickets/<panel>", methods=["GET", "POST"])
@auth.login_required
def api_ticket(panel):
    path, _ = resolve_file("tickets", panel)
    return _api_get(path) if request.method == "GET" else _api_put(path)


def main():
    if not settings.DASHBOARD_PASSWORD or settings.DASHBOARD_PASSWORD == "yourpassword":
        raise SystemExit("Set DASHBOARD_PASSWORD in .env to a strong password before starting the dashboard.")
    if not settings.DASHBOARD_SECRET_KEY:
        print("Note: DASHBOARD_SECRET_KEY is not set, so open editor pages expire whenever the dashboard restarts.")
    app.run(host=settings.DASHBOARD_HOST, port=settings.DASHBOARD_PORT, debug=settings.DASHBOARD_DEBUG)


if __name__ == "__main__":
    main()
