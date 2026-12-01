import base64
import re
from html.parser import HTMLParser

import pytest

import app as dashboard
import storage

AUTH = {"Authorization": "Basic " + base64.b64encode(b"admin:test-password").decode()}


@pytest.fixture
def client(data_dir, monkeypatch):
    monkeypatch.setattr(dashboard.settings, "DASHBOARD_PASSWORD", "test-password")
    dashboard.app.config["TESTING"] = True
    return dashboard.app.test_client()


class FormParser(HTMLParser):
    """Collects what a browser would submit for #config-form (after the JS renumbering)."""

    def __init__(self):
        super().__init__()
        self.fields, self._select, self._textarea = {}, None, None
        self.counters = {"dropdown": 0, "form": 0}
        self._in_template = 0

    def _name(self, attrs):
        if "name" in attrs:
            return attrs["name"]
        field = attrs.get("data-field")
        if field:
            kind = "dropdown" if field.startswith("dropdown") else "form"
            return f"{field}_{self.counters[kind]}"
        return None

    def handle_starttag(self, tag, a):
        a = dict(a)
        if tag == "template":
            self._in_template += 1
        if self._in_template:
            return
        if tag == "div" and "box" in (a.get("class") or ""):
            pass
        if tag == "input" and self._name(a):
            self.fields[self._name(a)] = a.get("value", "")
        elif tag == "select":
            self._select = self._name(a)
        elif tag == "option" and self._select:
            if "selected" in a or self._select not in self.fields:
                self.fields[self._select] = a["value"]
        elif tag == "textarea":
            self._textarea = a["name"]
            self.fields[self._textarea] = ""
        elif tag == "button" and "remove-btn" in (a.get("class") or ""):
            # end of a box: advance its counter
            last = [k for k in self.fields if re.match(r"(dropdown|form)_\w+_\d+$", k)]
            if last:
                kind = "dropdown" if last[-1].startswith("dropdown") else "form"
                self.counters[kind] += 1

    def handle_endtag(self, tag):
        if tag == "template":
            self._in_template -= 1
        elif tag == "select":
            self._select = None
        elif tag == "textarea":
            self._textarea = None

    def handle_data(self, data):
        if self._textarea:
            self.fields[self._textarea] += data


def browser_form(client, url):
    html = client.get(url, headers=AUTH).data.decode()
    p = FormParser()
    p.feed(html)
    p.fields["dropdown_count"] = str(p.counters["dropdown"])
    p.fields["form_count"] = str(p.counters["form"])
    return p.fields


def test_requires_login(client):
    assert client.get("/").status_code == 401
    bad = {"Authorization": "Basic " + base64.b64encode(b"admin:yourpassword").decode()}
    assert client.get("/", headers=bad).status_code == 401


def test_index_lists_files(client):
    html = client.get("/", headers=AUTH).data.decode()
    assert "receipt_config.json" in html and "/edit/tickets/billing" in html


@pytest.mark.parametrize("panel", ["billing", "general", "main", "people", "support"])
def test_saving_unchanged_panel_keeps_everything(client, panel):
    before = storage.load_panel(panel)
    form = browser_form(client, f"/edit/tickets/{panel}")
    r = client.post(f"/edit/tickets/{panel}", data=form, headers=AUTH)
    assert r.status_code == 302, r.data.decode()[:500]
    after = storage.load_panel(panel)
    expected = dict(before)
    if "form_options" in expected:  # old key name is migrated
        expected["form_fields"] = expected.pop("form_options")
    expected.setdefault("form_fields", [])
    expected.setdefault("dropdown_options", [])
    assert after == expected


@pytest.mark.parametrize("name", ["receipt_config.json", "vouch_config.json", "vouch_thanks_config.json"])
def test_saving_unchanged_config_keeps_everything(client, name):
    before = storage.load_config(name)
    form = browser_form(client, f"/edit/configs/{name}")
    assert client.post(f"/edit/configs/{name}", data=form, headers=AUTH).status_code == 302
    assert storage.load_config(name) == before  # no junk dropdown/form keys added


def test_use_form_is_independent_of_use_dropdown(client):
    form = browser_form(client, "/edit/tickets/support")  # use_dropdown false, use_form true
    assert form["use_dropdown"] == "false" and form["use_form"] == "true"
    client.post("/edit/tickets/support", data=form, headers=AUTH)
    cfg = storage.load_panel("support")
    assert cfg["use_dropdown"] is False and cfg["use_form"] is True


def test_types_are_kept(client):
    form = browser_form(client, "/edit/tickets/main")
    form["embed_title"] = "123"
    form["category_id"] = "987654321098765432"
    form["allowed_roles"] = "[1, 2]"
    client.post("/edit/tickets/main", data=form, headers=AUTH)
    cfg = storage.load_panel("main")
    assert cfg["embed_title"] == "123"
    assert cfg["category_id"] == 987654321098765432
    assert cfg["allowed_roles"] == [1, 2]


def test_invalid_color_is_rejected_and_file_untouched(client):
    before = storage.load_panel("main")
    form = browser_form(client, "/edit/tickets/main")
    form["embed_color"] = "blue-ish"
    r = client.post("/edit/tickets/main", data=form, headers=AUTH)
    assert r.status_code == 400 and b"not a valid color" in r.data
    assert storage.load_panel("main") == before


def test_csrf_token_required(client):
    form = browser_form(client, "/edit/tickets/main")
    form.pop("csrf_token")
    assert client.post("/edit/tickets/main", data=form, headers=AUTH).status_code == 400


def test_dropdown_add_and_remove(client):
    form = browser_form(client, "/edit/tickets/main")
    # remove option 1 of 3 and renumber, as the page's script does
    form["dropdown_title_1"], form["dropdown_description_1"], form["dropdown_panel_1"] = (
        form["dropdown_title_2"], form["dropdown_description_2"], form["dropdown_panel_2"])
    form["dropdown_count"] = "2"
    client.post("/edit/tickets/main", data=form, headers=AUTH)
    assert [o["title"] for o in storage.load_panel("main")["dropdown_options"]] == ["Billing Support", "General Inquiry"]


@pytest.mark.parametrize("url", ["/edit/tickets/..", "/edit/other/x", "/edit/configs/x.py", "/api/tickets/.."])
def test_path_traversal_blocked(client, url):
    assert client.get(url, headers=AUTH).status_code == 404


def test_api_requires_json_content_type(client):
    r = client.post("/api/configs/vouch_config.json", data='{"title": "x"}', headers=AUTH)
    assert r.status_code == 415


def test_api_roundtrip(client):
    r = client.post("/api/configs/vouch_config.json", json={"title": "Hi", "color": "#00ff00"}, headers=AUTH)
    assert r.status_code == 200
    assert client.get("/api/configs/vouch_config.json", headers=AUTH).get_json() == {"title": "Hi", "color": "#00ff00"}


def test_app_refuses_default_password(monkeypatch):
    monkeypatch.setattr(dashboard.settings, "DASHBOARD_PASSWORD", "yourpassword")
    with pytest.raises(SystemExit):
        dashboard.main()


def test_link_and_ping_settings_validated(client):
    form = browser_form(client, "/edit/tickets/main")
    assert form["link_url"] == "https://geniuscorp.shop" and form["ping_roles"] == "[]"
    bad = dict(form, link_url="geniuscorp.shop")
    assert client.post("/edit/tickets/main", data=bad, headers=AUTH).status_code == 400
    bad = dict(form, ping_roles='["abc"]')
    assert client.post("/edit/tickets/main", data=bad, headers=AUTH).status_code == 400
    good = dict(form, link_url="", ping_roles="[123456789012345678]", link_label="Shop")
    assert client.post("/edit/tickets/main", data=good, headers=AUTH).status_code == 302
    cfg = storage.load_panel("main")
    assert cfg["link_url"] == "" and cfg["ping_roles"] == [123456789012345678]
