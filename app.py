from flask import Flask, request, jsonify, render_template, redirect, url_for
from flask_httpauth import HTTPBasicAuth
import os, json

@app.route("/")
@auth.login_required
def index():
    config_files = [f for f in os.listdir("configs") if f.endswith(".json")] if os.path.exists("configs") else []
    panels = [d for d in os.listdir("tickets") if os.path.isdir(os.path.join("tickets", d))] if os.path.exists("tickets") else []
    return render_template("index.html", config_files=config_files, panels=panels)



app = Flask(__name__)
auth = HTTPBasicAuth()

# Authentication credentials
users = {
    "admin": "yourpassword"  # Change to something secure
}

@auth.verify_password
def verify(username, password):
    return users.get(username) == password

# Load JSON safely
def load_json(path):
    try:
        with open(path, 'r') as f:
            return json.load(f)
    except Exception as e:
        return {"error": str(e)}

# Flatten nested JSON keys (e.g. welcome_embed.title -> welcome_embed.title)
def flatten(d, parent_key='', sep='.'): 
    items = {}
    for k, v in d.items():
        new_key = f"{parent_key}{sep}{k}" if parent_key else k
        if isinstance(v, dict):
            items.update(flatten(v, new_key, sep=sep))
        else:
            items[new_key] = v
    return items

# Unflatten back to nested dict
def unflatten(d, sep='.'): 
    result_dict = {}
    for k, v in d.items():
        keys = k.split(sep)
        d_ref = result_dict
        for part in keys[:-1]:
            d_ref = d_ref.setdefault(part, {})
        d_ref[keys[-1]] = v
    return result_dict

# Index page with file links
@app.route("/")
@auth.login_required
def index():
    config_files = [f for f in os.listdir("configs") if f.endswith(".json")] if os.path.exists("configs") else []
    panels = [d for d in os.listdir("tickets") if os.path.isdir(os.path.join("tickets", d))] if os.path.exists("tickets") else []

    html = "<h2>Configs</h2><ul>"
    for f in config_files:
        html += f'<li><a href="/edit/configs/{f}">{f}</a></li>'
    html += "</ul><h2>Ticket Panels</h2><ul>"
    for p in panels:
        html += f'<li><a href="/edit/tickets/{p}">{p}/config.json</a></li>'
    html += "</ul>"

    return html

# JSON API - GET config
@app.route("/configs/<filename>", methods=["GET"])
@auth.login_required
def get_config(filename):
    path = os.path.join("configs", filename)
    if not os.path.exists(path):
        return jsonify({"error": "File not found"}), 404
    return jsonify(load_json(path))

# JSON API - POST config
@app.route("/configs/<filename>", methods=["POST"])
@auth.login_required
def update_config(filename):
    path = os.path.join("configs", filename)
    try:
        data = request.get_json(force=True)
        with open(path, 'w') as f:
            json.dump(data, f, indent=4)
        return jsonify({"message": f"{filename} updated successfully"})
    except Exception as e:
        return jsonify({"error": str(e)}), 400

# JSON API - GET ticket config
@app.route("/tickets/<panel>/config", methods=["GET"])
@auth.login_required
def get_ticket_config(panel):
    path = os.path.join("tickets", panel, "config.json")
    if not os.path.exists(path):
        return jsonify({"error": "File not found"}), 404
    return jsonify(load_json(path))

# JSON API - POST ticket config
@app.route("/tickets/<panel>/config", methods=["POST"])
@auth.login_required
def update_ticket_config(panel):
    path = os.path.join("tickets", panel, "config.json")
    try:
        data = request.get_json(force=True)
        with open(path, 'w') as f:
            json.dump(data, f, indent=4)
        return jsonify({"message": f"{panel}/config.json updated"})
    except Exception as e:
        return jsonify({"error": str(e)}), 400

# Web UI editor route
@app.route("/edit/<path:folder>/<filename>", methods=["GET", "POST"])
@auth.login_required
def edit_config(folder, filename):
    if folder not in ["configs", "tickets"]:
        return "Invalid folder", 400

    if folder == "tickets":
        filepath = os.path.join(folder, filename, "config.json")
    else:
        filepath = os.path.join(folder, filename)

    is_ticket_file = folder == "tickets"

    if not os.path.exists(filepath):
        return f"File not found: {filepath}", 404

    if request.method == "POST":
        try:
            with open(filepath, "r") as f:
                original = json.load(f)

            flat = flatten(original)
            updated = {}    

            # ensure dropdown and form toggle values are saved
            if is_ticket_file:
                use_dropdown_value = request.form.get("use_dropdown", "false")
                use_form_value = request.form.get("use_form", "false")
                updated["use_dropdown"] = use_dropdown_value == "true"
                updated["use_form"] = use_form_value == "true"

            # dropdown_options
            dropdown_options = []
            if "dropdown_count" in request.form:
                count = int(request.form["dropdown_count"])
                for i in range(count):
                    dropdown_options.append({
                        "title": request.form.get(f"dropdown_title_{i}", ""),
                        "description": request.form.get(f"dropdown_description_{i}", ""),
                        "panel": request.form.get(f"dropdown_panel_{i}", "")
                    })
            updated["dropdown_options"] = dropdown_options

            # form_options
            form_options = []
            if "form_count" in request.form:
                count = int(request.form["form_count"])
                for i in range(count):
                    form_options.append({
                        "label": request.form.get(f"form_label_{i}", ""),
                        "placeholder": request.form.get(f"form_placeholder_{i}", ""),
                        "required": request.form.get(f"form_required_{i}", "false") == "true",
                        "long": request.form.get(f"form_long_{i}", "false") == "true"
                    })
            updated["form_options"] = form_options

            for key in flat:
                if key in ["dropdown_options", "form_options", "use_dropdown", "use_form"]:
                    continue
                if key in request.form:
                    val = request.form[key]
                    try:
                        updated[key] = json.loads(val)
                    except:
                        updated[key] = val

            reconstructed = unflatten(updated)

            with open(filepath, "w") as f:
                json.dump(reconstructed, f, indent=4)

            return redirect(url_for("edit_config", folder=folder, filename=filename))
        except Exception as e:
            return render_template("editor.html", parsed={}, file_path=filepath, error=str(e), is_ticket_file=is_ticket_file)

    with open(filepath, "r") as f:
        try:
            parsed = json.load(f)
            flat = flatten(parsed)
        except Exception as e:
            return render_template("editor.html", parsed={}, file_path=filepath, error=str(e), is_ticket_file=is_ticket_file)

    return render_template("editor.html", parsed=flat, file_path=filepath, error=None, is_ticket_file=is_ticket_file)

if __name__ == "__main__":
    app.run(port=5000, debug=True)