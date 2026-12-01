import asyncio
import datetime
from types import SimpleNamespace


import bot


def test_owner_from_topic_and_legacy_name():
    assert bot.owner_id_from(bot.ticket_topic(123456789012345678, "billing"), "x") == 123456789012345678
    assert bot.owner_id_from(None, "ticket-123456789012345678") == 123456789012345678
    assert bot.owner_id_from("", "general") is None
    assert bot.owner_id_from("some topic", "ticket-general") is None


def test_channel_name_is_clean():
    user = SimpleNamespace(name="Some.User!", id=1)
    assert bot.channel_name_for("ticket", user) == "ticket-some-user"
    assert bot.channel_name_for(None, user) == "ticket-some-user"


def test_dropdown_options_are_valid_for_discord():
    raw = [{"title": "A" * 150, "description": "d" * 150, "panel": "billing"},
           {"title": "dup", "panel": "billing"},
           {"title": "", "panel": "x"},
           "junk"] + [{"title": f"t{i}", "panel": f"p{i}"} for i in range(40)]
    opts = bot.build_dropdown_options(raw)
    assert len(opts) == 25
    assert len(opts[0].label) == 100 and len(opts[0].description) == 100
    assert len({o.value for o in opts}) == 25


def test_panel_view_custom_ids():
    button_view = bot.panel_view("support", {"use_dropdown": False})
    assert button_view.children[0].custom_id == "tb:open:support"
    dd_view = bot.panel_view("main", {"use_dropdown": True, "dropdown_options": [{"title": "A", "panel": "billing"}]})
    assert dd_view.children[0].custom_id == "tb:select:main"
    empty_dd = bot.panel_view("main", {"use_dropdown": True, "dropdown_options": []})
    assert empty_dd.children[0].custom_id == "tb:open:main"  # falls back to a button


def test_transcript_includes_attachments_and_embeds():
    class Msg:
        def __init__(self, content, embeds=(), attachments=()):
            self.content, self.embeds, self.attachments, self.stickers = content, list(embeds), list(attachments), []
            self.author = SimpleNamespace(id=5, __str__=lambda s: "user")
            self.created_at = datetime.datetime(2026, 1, 2, 3, 4)

    embed = SimpleNamespace(title="Welcome", description="Hi", fields=[SimpleNamespace(name="Email", value="a@b.c")])
    att = SimpleNamespace(filename="pic.png", url="https://cdn/pic.png")
    msgs = [Msg("hello"), Msg("", embeds=[embed]), Msg("", attachments=[att]), Msg("")]

    class Channel:
        name, id = "ticket-x", 9

        def history(self, limit, oldest_first):
            async def gen():
                for m in msgs:
                    yield m
            return gen()

    text = asyncio.run(bot.build_transcript(Channel())).decode()
    assert "4 messages" in text
    assert "hello" in text and "[Embed] Welcome | Hi | Email: a@b.c" in text
    assert "[Attachment] pic.png https://cdn/pic.png" in text and "[No content]" in text


def test_is_staff_rules(monkeypatch):
    monkeypatch.setattr(bot.settings, "STAFF_ROLE_IDS", [10])
    monkeypatch.setattr(bot.settings, "STAFF_ROLE_NAMES", ["Support"])

    class FakeMember(bot.discord.Member):
        def __init__(self, roles, admin=False):
            self._r = roles
            self._admin = admin

        @property
        def roles(self):
            return self._r

        @property
        def guild_permissions(self):
            return SimpleNamespace(administrator=self._admin)

    role = lambda i, n: SimpleNamespace(id=i, name=n)
    assert bot.is_staff(FakeMember([], admin=True))
    assert bot.is_staff(FakeMember([role(10, "x")]))
    assert bot.is_staff(FakeMember([role(1, "Support")]))
    assert bot.is_staff(FakeMember([role(77, "y")]), {"allowed_roles": ["77"]})
    assert not bot.is_staff(FakeMember([role(1, "Member")]))
    assert not bot.is_staff(SimpleNamespace())  # a non-member (DM user)
