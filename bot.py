"""Discord ticket bot.

Buttons and dropdowns are routed by their custom_id in on_interaction, so
panels, close buttons and vouch buttons keep working after the bot restarts.
"""
import asyncio
import io
import logging
import re

import discord
from discord import app_commands
from discord.ext import commands

import settings
import storage
from storage import ConfigError, parse_color

log = logging.getLogger("ticketbot")

# Custom ID prefixes for components this bot owns.
CID_OPEN = "tb:open:"      # tb:open:<panel>          panel "Open Ticket" button
CID_SELECT = "tb:select:"  # tb:select:<panel>        panel dropdown
CID_CLOSE = "tb:close"     #                          close button inside a ticket
CID_VOUCH = "tb:vouch:"    # tb:vouch:<customer id>   vouch button under a receipt
# Custom IDs used by panels posted with the old version of the bot.
LEGACY_OPEN = "open_ticket"
LEGACY_DROPDOWN = "dropdown_ticket"
LEGACY_CLOSE = "close_ticket"

DEFAULT_LINK_LABEL = "Instant Delivery"
DEFAULT_LINK_URL = "https://geniuscorp.shop"

TOPIC_OWNER_RE = re.compile(r"Ticket owner: (\d+)")
TOPIC_PANEL_RE = re.compile(r"panel: ([A-Za-z0-9_-]+)")
LEGACY_NAME_RE = re.compile(r"^ticket-(\d{15,25})$")

MAX_FORM_FIELDS = 5  # Discord limit per modal

intents = discord.Intents.default()
intents.message_content = True  # needed to read message text for transcripts
intents.members = True


class TicketBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix=commands.when_mentioned, intents=intents)
        self.ticket_locks: dict[int, asyncio.Lock] = {}
        self.recent_tickets: dict[int, int] = {}  # user id -> channel id, covers cache lag
        self.closing: set[int] = set()
        self.purchases_lock = asyncio.Lock()

    async def setup_hook(self):
        # Runs once per process, unlike on_ready which fires on every reconnect.
        if settings.GUILD_ID:
            guild = discord.Object(id=settings.GUILD_ID)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            log.info("Synced %d commands to guild %s", len(synced), settings.GUILD_ID)
        else:
            synced = await self.tree.sync()
            log.info("Synced %d global commands (can take up to an hour to appear)", len(synced))

    async def on_ready(self):
        log.info("Logged in as %s (%s)", self.user, self.user.id)


bot = TicketBot()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def ticket_topic(owner_id, panel):
    return f"Ticket owner: {owner_id} | panel: {panel}"


def ticket_owner_id(channel):
    """Owner's user ID if this channel is a ticket created by the bot, else None."""
    if not isinstance(channel, discord.TextChannel):
        return None
    return owner_id_from(channel.topic, channel.name)


def owner_id_from(topic, name):
    if topic:
        m = TOPIC_OWNER_RE.search(topic)
        if m:
            return int(m.group(1))
    m = LEGACY_NAME_RE.match(name or "")
    if m:
        return int(m.group(1))
    return None


def ticket_panel_name(channel):
    topic = getattr(channel, "topic", None) or ""
    m = TOPIC_PANEL_RE.search(topic)
    return m.group(1) if m else None


def channel_name_for(prefix, user):
    raw = f"{prefix or 'ticket'}-{user.name}".lower()
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", raw).strip("-")
    return (cleaned or f"ticket-{user.id}")[:90]


def _role_ids(values):
    out = set()
    for v in values or []:
        try:
            out.add(int(v))
        except (TypeError, ValueError):
            continue
    return out


def is_staff(member, panel_config=None):
    if not isinstance(member, discord.Member):
        return False
    if member.guild_permissions.administrator:
        return True
    allowed_ids = set(settings.STAFF_ROLE_IDS)
    if panel_config:
        allowed_ids |= _role_ids(panel_config.get("allowed_roles"))
    for role in member.roles:
        if role.id in allowed_ids or role.name in settings.STAFF_ROLE_NAMES:
            return True
    return False


def safe_load_panel(panel):
    try:
        return storage.load_panel(panel)
    except ConfigError:
        return None


def load_optional_config(filename):
    """Config files under configs/ are optional: missing or broken means use defaults."""
    try:
        return storage.load_config(filename)
    except ConfigError as e:
        log.warning("%s", e)
        return {}


def apply_footer(embed, footer):
    if isinstance(footer, dict) and (footer.get("text") or footer.get("icon_url")):
        embed.set_footer(text=footer.get("text") or None, icon_url=footer.get("icon_url") or None)


def find_open_ticket(guild, user_id):
    recent_id = bot.recent_tickets.get(user_id)
    if recent_id:
        channel = guild.get_channel(recent_id)
        if channel is not None:
            return channel
        bot.recent_tickets.pop(user_id, None)
    for channel in guild.text_channels:
        if ticket_owner_id(channel) == user_id:
            return channel
    return None


async def get_text_channel(channel_id):
    if not channel_id:
        return None
    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except discord.HTTPException as e:
            log.warning("Could not fetch channel %s: %s", channel_id, e)
            return None
    return channel


def build_dropdown_options(raw_options):
    """Turn config dropdown_options into valid SelectOptions (Discord: max 25, unique values)."""
    options = []
    seen = set()
    for opt in raw_options or []:
        if not isinstance(opt, dict):
            continue
        label = str(opt.get("title") or "").strip()[:100]
        value = str(opt.get("panel") or "").strip()[:100]
        if not label or not value or value in seen:
            continue
        seen.add(value)
        description = str(opt.get("description") or "").strip()[:100] or None
        options.append(discord.SelectOption(label=label, value=value, description=description))
        if len(options) == 25:
            break
    return options


async def respond(interaction, content, **kwargs):
    """Reply ephemerally whether or not the interaction has been answered yet."""
    kwargs.setdefault("ephemeral", True)
    if interaction.response.is_done():
        await interaction.followup.send(content, **kwargs)
    else:
        await interaction.response.send_message(content, **kwargs)


# ---------------------------------------------------------------------------
# Views (layout only; clicks are handled in on_interaction)
# ---------------------------------------------------------------------------

def panel_view(panel, config):
    view = discord.ui.View(timeout=None)
    options = build_dropdown_options(config.get("dropdown_options")) if config.get("use_dropdown") else []
    if options:
        view.add_item(discord.ui.Select(
            custom_id=f"{CID_SELECT}{panel}",
            placeholder="Select a ticket option...",
            options=options,
        ))
    else:
        view.add_item(discord.ui.Button(
            label="Open Ticket", style=discord.ButtonStyle.green, custom_id=f"{CID_OPEN}{panel}",
        ))
    link = panel_link(config)
    if link:
        view.add_item(discord.ui.Button(label=link[0], style=discord.ButtonStyle.link, url=link[1]))
    return view


def panel_link(config):
    """(label, url) for the panel's link button, or None to hide it.

    Panels without link settings keep the original Instant Delivery link.
    Set link_url to "" in a panel to hide the button.
    """
    url = config.get("link_url", DEFAULT_LINK_URL)
    if not isinstance(url, str) or not url.strip():
        return None
    url = url.strip()
    if not url.lower().startswith(("https://", "http://")):
        log.warning("Ignoring link_url %r: it must start with https://", url)
        return None
    label = str(config.get("link_label") or DEFAULT_LINK_LABEL).strip()[:80]
    return label, url


def close_view():
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(label="Close Ticket", style=discord.ButtonStyle.red, custom_id=CID_CLOSE))
    return view


def vouch_view(customer_id):
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(
        label="Leave a Vouch", style=discord.ButtonStyle.success, custom_id=f"{CID_VOUCH}{customer_id}",
    ))
    return view


# ---------------------------------------------------------------------------
# Opening tickets
# ---------------------------------------------------------------------------

class TicketFormModal(discord.ui.Modal):
    def __init__(self, panel, config, fields):
        title = str(config.get("form_title") or config.get("embed_title") or "Open a Ticket")[:45]
        super().__init__(title=title, timeout=600)
        self.panel = panel
        self.config = config
        self.inputs = []
        for field in fields[:MAX_FORM_FIELDS]:
            text_input = discord.ui.TextInput(
                label=str(field.get("label"))[:45],
                placeholder=(str(field.get("placeholder") or "")[:100] or None),
                required=bool(field.get("required", True)),
                style=discord.TextStyle.paragraph if field.get("long") else discord.TextStyle.short,
                max_length=1000 if field.get("long") else 200,
            )
            self.inputs.append(text_input)
            self.add_item(text_input)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        answers = [(i.label, i.value) for i in self.inputs]
        await create_ticket(interaction, self.panel, self.config, answers)

    async def on_error(self, interaction, error):
        log.exception("Ticket form failed", exc_info=error)
        await respond(interaction, "❌ Something went wrong opening your ticket. Please try again or contact staff.")


async def start_ticket(interaction: discord.Interaction, panel, fallback_panel=None):
    """Entry point for the panel button and dropdown."""
    if interaction.guild is None:
        await respond(interaction, "❌ Tickets can only be opened inside the server.")
        return

    config = safe_load_panel(panel) if storage.is_valid_panel_name(panel) else None
    if config is None and fallback_panel:
        # Dropdown option points at a panel folder that doesn't exist: use the panel it was posted from.
        config = safe_load_panel(fallback_panel)
        if config is not None:
            log.warning("Dropdown panel %r not found, using %r instead", panel, fallback_panel)
            panel = fallback_panel
    if config is None:
        await respond(interaction, "❌ This ticket option isn't set up correctly. Please tell a staff member.")
        log.error("Panel config not found for %r", panel)
        return

    existing = find_open_ticket(interaction.guild, interaction.user.id)
    if existing:
        await respond(interaction, f"❌ You already have an open ticket: {existing.mention}")
        return

    fields = storage.form_fields(config)
    if config.get("use_form") and fields:
        await interaction.response.send_modal(TicketFormModal(panel, config, fields))
        return

    await interaction.response.defer(ephemeral=True, thinking=True)
    await create_ticket(interaction, panel, config, answers=None)


def build_overwrites(guild, user, config):
    user_perms = {"view_channel": True, "send_messages": True, "read_message_history": True}
    for key, value in (config.get("permissions") or {}).items():
        if isinstance(value, bool) and key in discord.Permissions.VALID_FLAGS:
            user_perms[key] = value
    user_perms["view_channel"] = True  # the customer must always see their own ticket

    staff = dict(view_channel=True, send_messages=True, read_message_history=True,
                 attach_files=True, embed_links=True)
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                              attach_files=True, embed_links=True),
        user: discord.PermissionOverwrite(**user_perms),
    }
    staff_role_ids = _role_ids(config.get("allowed_roles")) | set(settings.STAFF_ROLE_IDS)
    for role in guild.roles:
        if role.id in staff_role_ids or role.name in settings.STAFF_ROLE_NAMES:
            overwrites[role] = discord.PermissionOverwrite(**staff)
    return overwrites


async def resolve_category(guild, config):
    category_id = config.get("category_id")
    try:
        category_id = int(category_id) if category_id else 0
    except (TypeError, ValueError):
        category_id = 0
    if category_id:
        category = guild.get_channel(category_id)
        if isinstance(category, discord.CategoryChannel):
            return category
        log.warning("category_id %s not found, using '%s'", category_id, settings.DEFAULT_TICKET_CATEGORY)
    category = discord.utils.get(guild.categories, name=settings.DEFAULT_TICKET_CATEGORY)
    if category is None:
        category = await guild.create_category(settings.DEFAULT_TICKET_CATEGORY, reason="Ticket bot category")
    return category


def welcome_embed(config, user):
    cfg = config.get("welcome_embed") or {}
    embed = discord.Embed(
        title=cfg.get("title") or "Ticket opened",
        description=cfg.get("description") or "Thank you for creating a ticket! A staff member will be with you shortly.",
        color=parse_color(cfg.get("color"), default=0x42F7F7),
    )
    if cfg.get("footer_image"):
        embed.set_image(url=cfg["footer_image"])
    apply_footer(embed, cfg.get("footer"))
    return embed


async def create_ticket(interaction, panel, config, answers):
    """Create the channel. The interaction must already be deferred."""
    guild, user = interaction.guild, interaction.user
    lock = bot.ticket_locks.setdefault(user.id, asyncio.Lock())
    async with lock:
        existing = find_open_ticket(guild, user.id)
        if existing:
            await interaction.followup.send(f"❌ You already have an open ticket: {existing.mention}", ephemeral=True)
            return
        try:
            category = await resolve_category(guild, config)
            channel = await guild.create_text_channel(
                name=channel_name_for(config.get("ticket_prefix"), user),
                category=category,
                overwrites=build_overwrites(guild, user, config),
                topic=ticket_topic(user.id, panel),
                reason=f"Ticket opened by {user} ({user.id})",
            )
        except discord.Forbidden:
            log.exception("Missing permissions to create ticket channel")
            await interaction.followup.send(
                "❌ I don't have permission to create ticket channels. Please tell a staff member.", ephemeral=True)
            return
        bot.recent_tickets[user.id] = channel.id

    embeds = [welcome_embed(config, user)]
    if answers:
        form_embed = discord.Embed(title="Ticket details", color=parse_color(config.get("embed_color"), 0x42F7F7))
        for label, value in answers:
            form_embed.add_field(name=label, value=(value or "-")[:1024], inline=False)
        embeds.append(form_embed)
    ping_ids = sorted(_role_ids(config.get("ping_roles")))
    pings = " ".join(f"<@&{rid}>" for rid in ping_ids if guild.get_role(rid))
    await channel.send(
        content=f"{user.mention} {pings}".strip(),
        embeds=embeds,
        view=close_view(),
        allowed_mentions=discord.AllowedMentions(users=[user], roles=[discord.Object(r) for r in ping_ids]),
    )
    await interaction.followup.send(f"✅ Your ticket has been created: {channel.mention}", ephemeral=True)
    log.info("Opened ticket %s for %s (panel %s)", channel.name, user, panel)


# ---------------------------------------------------------------------------
# Closing tickets
# ---------------------------------------------------------------------------

def format_message_line(msg):
    parts = []
    if msg.content:
        parts.append(msg.content)
    for embed in msg.embeds:
        bits = [b for b in (embed.title, embed.description) if b]
        bits += [f"{f.name}: {f.value}" for f in embed.fields]
        if bits:
            parts.append("[Embed] " + " | ".join(bits))
    for attachment in msg.attachments:
        parts.append(f"[Attachment] {attachment.filename} {attachment.url}")
    for sticker in getattr(msg, "stickers", []) or []:
        parts.append(f"[Sticker] {sticker.name}")
    text = "\n    ".join(parts) if parts else "[No content]"
    return f"[{msg.created_at.strftime('%Y-%m-%d %H:%M UTC')}] {msg.author} ({msg.author.id}): {text}"


async def build_transcript(channel):
    lines = [f"Transcript of #{channel.name} ({channel.id})"]
    count = 0
    async for msg in channel.history(limit=None, oldest_first=True):
        lines.append(format_message_line(msg))
        count += 1
    lines.insert(1, f"{count} messages\n")
    return "\n".join(lines).encode("utf-8"), count


async def close_ticket(interaction: discord.Interaction):
    channel = interaction.channel
    owner_id = ticket_owner_id(channel)
    if owner_id is None:
        await respond(interaction, "❌ This only works inside a ticket channel.")
        return
    panel_cfg = safe_load_panel(ticket_panel_name(channel) or "") if ticket_panel_name(channel) else None
    if interaction.user.id != owner_id and not is_staff(interaction.user, panel_cfg):
        await respond(interaction, "❌ You don't have permission to close this ticket.")
        return
    if channel.id in bot.closing:
        await respond(interaction, "⏳ This ticket is already closing.")
        return
    bot.closing.add(channel.id)
    try:
        progress = CloseProgress(interaction)
        await progress.start()
        log.info("Closing ticket %s (requested by %s)", channel.name, interaction.user)

        await progress.step("📝 Saving transcript...")
        transcript, count = await build_transcript(channel)
        filename = f"transcript-{channel.name}.txt"
        await progress.done(f"✅ Transcript saved ({count} messages)")

        await progress.step("📨 Sending transcript to the ticket owner...")
        owner = interaction.guild.get_member(owner_id)
        if owner is None:
            try:
                owner = await bot.fetch_user(owner_id)
            except discord.HTTPException:
                owner = None
        if owner is not None:
            try:
                await owner.send(content=f"📄 Here's the transcript for your ticket: {channel.name}",
                                 file=discord.File(io.BytesIO(transcript), filename=filename))
                await progress.done("✅ Transcript sent to the ticket owner")
            except discord.HTTPException as e:
                log.warning("Could not DM transcript to %s: %s", owner_id, e)
                await progress.done("⚠️ Couldn't DM the ticket owner (their DMs may be closed)")
        else:
            await progress.done("⚠️ Ticket owner has left the server; no DM sent")

        await progress.step("🗂️ Posting transcript to the log channel...")
        log_channel = await get_text_channel(settings.LOG_CHANNEL_ID)
        if log_channel is not None:
            try:
                await log_channel.send(
                    content=f"📄 Transcript for {channel.name} (owner <@{owner_id}>, closed by {interaction.user.mention})",
                    file=discord.File(io.BytesIO(transcript), filename=filename),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                await progress.done("✅ Transcript posted to the log channel")
            except discord.HTTPException as e:
                log.warning("Could not post transcript to log channel: %s", e)
                await progress.done("⚠️ Couldn't post to the log channel")
        else:
            await progress.done("⚠️ Log channel not set or not found")

        for remaining in (5, 4, 3, 2, 1):
            await progress.step(f"🗑️ Deleting this channel in {remaining}...")
            await asyncio.sleep(1)
        await channel.delete(reason=f"Ticket closed by {interaction.user} ({interaction.user.id})")
        bot.recent_tickets.pop(owner_id, None)
        log.info("Ticket %s closed", channel.name)
    finally:
        bot.closing.discard(channel.id)


class CloseProgress:
    """A message in the ticket that shows each closing step as it happens."""

    def __init__(self, interaction):
        self.interaction = interaction
        self.lines = []
        self.current = None

    def render(self):
        lines = self.lines + ([self.current] if self.current else [])
        return discord.Embed(
            title="Closing ticket",
            description="\n".join(lines) or "Starting...",
            color=0xF0B232,
        ).set_footer(text=f"Closed by {self.interaction.user}")

    async def _update(self):
        try:
            await self.interaction.edit_original_response(embed=self.render())
        except discord.HTTPException as e:
            log.warning("Could not update close progress: %s", e)

    async def start(self):
        await self.interaction.response.send_message(embed=self.render())

    async def step(self, text):
        self.current = text
        log.info("[close %s] %s", self.interaction.channel, text)
        await self._update()

    async def done(self, text):
        self.current = None
        self.lines.append(text)
        log.info("[close %s] %s", self.interaction.channel, text)
        await self._update()


# ---------------------------------------------------------------------------
# Vouches
# ---------------------------------------------------------------------------

class VouchModal(discord.ui.Modal, title="Leave a Vouch"):
    text = discord.ui.TextInput(label="What would you like to say?", style=discord.TextStyle.paragraph,
                                max_length=1000)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        vouch_channel = await get_text_channel(settings.VOUCHES_CHANNEL_ID)
        if vouch_channel is None:
            await interaction.followup.send("❌ Vouch channel not found. Please tell a staff member.", ephemeral=True)
            return
        config = load_optional_config(storage.VOUCH_CONFIG)
        embed = discord.Embed(
            title=config.get("title") or "New Vouch",
            description=self.text.value,
            color=parse_color(config.get("color"), 0x00FF00),
        )
        embed.set_author(name=f"Vouch from {interaction.user}", icon_url=interaction.user.display_avatar.url)
        apply_footer(embed, config.get("footer"))
        await vouch_channel.send(content=f"Vouch from {interaction.user.mention}", embed=embed)
        await interaction.followup.send("✅ Vouch submitted. Thanks!", ephemeral=True)

    async def on_error(self, interaction, error):
        log.exception("Vouch failed", exc_info=error)
        await respond(interaction, "❌ Something went wrong submitting your vouch.")


async def start_vouch(interaction, customer_id):
    if interaction.user.id != customer_id:
        await respond(interaction, f"❌ Only <@{customer_id}> can leave a vouch for this purchase.",
                      allowed_mentions=discord.AllowedMentions.none())
        return
    await interaction.response.send_modal(VouchModal())


# ---------------------------------------------------------------------------
# Component router
# ---------------------------------------------------------------------------

@bot.event
async def on_interaction(interaction: discord.Interaction):
    if interaction.type != discord.InteractionType.component:
        return
    data = interaction.data or {}
    cid = data.get("custom_id", "")
    try:
        if cid.startswith(CID_OPEN):
            await start_ticket(interaction, cid[len(CID_OPEN):])
        elif cid.startswith(CID_SELECT):
            values = data.get("values") or []
            if values:
                await start_ticket(interaction, values[0], fallback_panel=cid[len(CID_SELECT):])
        elif cid in (CID_CLOSE, LEGACY_CLOSE):
            await close_ticket(interaction)
        elif cid.startswith(CID_VOUCH):
            await start_vouch(interaction, int(cid[len(CID_VOUCH):]))
        elif cid == LEGACY_DROPDOWN:
            values = data.get("values") or []
            if values:
                await start_ticket(interaction, values[0])
        elif cid == LEGACY_OPEN:
            await respond(interaction, "❌ This panel is out of date. Please ask a staff member to post it again.")
    except Exception:
        log.exception("Error handling component %s", cid)
        try:
            await respond(interaction, "❌ Something went wrong. Please try again or contact staff.")
        except discord.HTTPException:
            pass


# ---------------------------------------------------------------------------
# Slash commands
# ---------------------------------------------------------------------------

async def require_ticket_staff(interaction):
    """Common checks for staff commands used inside a ticket. Returns True if allowed."""
    if ticket_owner_id(interaction.channel) is None:
        await respond(interaction, "❌ This command only works inside a ticket channel.")
        return False
    panel = ticket_panel_name(interaction.channel)
    if not is_staff(interaction.user, safe_load_panel(panel) if panel else None):
        await respond(interaction, "❌ You don't have permission to use this command.")
        return False
    return True


@bot.tree.command(name="receipt", description="Send a receipt to a customer via DM")
@app_commands.guild_only()
@app_commands.describe(customer="Who bought it", amount="Amount paid, e.g. 25 or $25.50", item="What they bought")
async def receipt(interaction: discord.Interaction, customer: discord.Member, amount: str, item: str):
    if not is_staff(interaction.user):
        await respond(interaction, "❌ You don't have permission to use this command.")
        return
    value = storage.parse_amount(amount)
    if value is None:
        await respond(interaction, f"❌ `{amount}` isn't a valid amount. Use a number like 25 or $25.50.")
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    config = load_optional_config(storage.RECEIPT_CONFIG)
    symbol = config.get("currency_symbol", "$")
    async with bot.purchases_lock:
        total, purchases = storage.record_purchase(
            customer.id, value, item[:200], interaction.user.id,
            discord.utils.utcnow().isoformat(timespec="seconds"),
        )

    embed = discord.Embed(
        title=config.get("title") or "Receipt (Customer's Copy)",
        color=parse_color(config.get("color"), 0x008080),
    )
    embed.add_field(name=config.get("customer_label") or "Customer", value=customer.mention, inline=False)
    embed.add_field(name=config.get("amount_label") or "Amount Spent",
                    value=storage.format_amount(value, symbol), inline=False)
    embed.add_field(name=config.get("item_label") or "Items Purchased", value=item[:1024], inline=False)
    if config.get("show_total", True):
        embed.add_field(
            name=config.get("total_label") or "Total Spent With Us",
            value=f"{storage.format_amount(total, symbol)} across {purchases} purchase{'s' if purchases != 1 else ''}",
            inline=False,
        )
    embed.add_field(name=config.get("note_label") or "Note",
                    value=config.get("note_text") or "Thanks for shopping with us!", inline=False)
    apply_footer(embed, config.get("footer"))
    if config.get("image_url"):
        embed.set_image(url=config["image_url"])

    results = [f"🧾 Recorded {storage.format_amount(value, symbol)}. "
               f"{customer.display_name} has spent {storage.format_amount(total, symbol)} in total"]
    try:
        await customer.send(embed=embed, silent=True)
        results.append(f"✅ Receipt sent to {customer.mention}")
    except discord.HTTPException as e:
        log.warning("Could not DM receipt to %s: %s", customer.id, e)
        results.append(f"⚠️ Couldn't DM {customer.mention} (their DMs may be closed)")

    thanks = load_optional_config(storage.VOUCH_THANKS_CONFIG)
    thank_you = discord.Embed(
        title=thanks.get("title") or None,
        description=thanks.get("description")
        or "Thanks for shopping with GeniusCorp! If you'd like, feel free to leave a vouch below.",
        color=parse_color(thanks.get("color"), 0x008080),
    )
    apply_footer(thank_you, thanks.get("footer"))
    if thanks.get("image_url"):
        thank_you.set_image(url=thanks["image_url"])
    try:
        await interaction.channel.send(content=customer.mention, embed=thank_you, view=vouch_view(customer.id))
        results.append("✅ Thank-you and vouch button posted here")
    except discord.HTTPException as e:
        log.warning("Could not post thank-you message: %s", e)
        results.append("⚠️ Couldn't post the thank-you message in this channel")
    await interaction.followup.send("\n".join(results), ephemeral=True)


async def panel_autocomplete(interaction: discord.Interaction, current: str):
    current = current.lower()
    return [app_commands.Choice(name=p, value=p) for p in storage.list_panels() if current in p.lower()][:25]


@bot.tree.command(name="ticketpanel", description="Post a ticket panel")
@app_commands.guild_only()
@app_commands.describe(panel="The ticket panel folder name")
@app_commands.autocomplete(panel=panel_autocomplete)
async def ticketpanel(interaction: discord.Interaction, panel: str):
    if not interaction.user.guild_permissions.administrator:
        await respond(interaction, "❌ You must be an admin to use this command.")
        return
    panel = panel.strip().lower()
    try:
        config = storage.load_panel(panel)
    except ConfigError as e:
        await respond(interaction, f"❌ {e}")
        return

    embed = discord.Embed(
        title=config.get("embed_title") or "Open a Ticket",
        description=config.get("embed_description") or "Click below to create a ticket.",
        color=parse_color(config.get("embed_color")),
    )
    if config.get("footer_image"):
        embed.set_image(url=config["footer_image"])

    try:
        await interaction.channel.send(embed=embed, view=panel_view(panel, config))
    except discord.HTTPException as e:
        log.exception("Could not post panel %s", panel)
        await respond(interaction, f"❌ Couldn't post the panel: {e}")
        return
    await respond(interaction, "✅ Ticket panel posted.")


@bot.tree.command(name="closeticket", description="Send the transcript to the ticket owner, log it, and close the ticket")
@app_commands.guild_only()
async def closeticket(interaction: discord.Interaction):
    await close_ticket(interaction)


@bot.tree.command(name="add", description="Add a user to this ticket")
@app_commands.guild_only()
@app_commands.describe(user="The user to add to the ticket")
async def add(interaction: discord.Interaction, user: discord.Member):
    if not await require_ticket_staff(interaction):
        return
    try:
        await interaction.channel.set_permissions(user, view_channel=True, send_messages=True,
                                                  read_message_history=True, attach_files=True,
                                                  reason=f"Added by {interaction.user}")
    except discord.HTTPException as e:
        await respond(interaction, f"❌ Failed to add user: {e}")
        return
    await interaction.response.send_message(f"✅ {user.mention} has been added to the ticket.")


@bot.tree.command(name="remove", description="Remove a user from this ticket")
@app_commands.guild_only()
@app_commands.describe(user="The user to remove from the ticket")
async def remove(interaction: discord.Interaction, user: discord.Member):
    if not await require_ticket_staff(interaction):
        return
    if user.id == ticket_owner_id(interaction.channel):
        await respond(interaction, "❌ That's the ticket owner. Use /closeticket to close the ticket instead.")
        return
    if user.id == bot.user.id:
        await respond(interaction, "❌ I can't remove myself from the ticket.")
        return
    try:
        await interaction.channel.set_permissions(user, overwrite=None, reason=f"Removed by {interaction.user}")
    except discord.HTTPException as e:
        await respond(interaction, f"❌ Failed to remove user: {e}")
        return
    await interaction.response.send_message(f"✅ {user.mention} has been removed from the ticket.")


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    log.exception("Command %s failed", interaction.command.name if interaction.command else "?", exc_info=error)
    try:
        await respond(interaction, "❌ Something went wrong running that command.")
    except discord.HTTPException:
        pass


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not settings.DISCORD_TOKEN:
        raise SystemExit("DISCORD_TOKEN is not set. Copy .env.example to .env and add your bot token.")
    if not settings.LOG_CHANNEL_ID:
        log.warning("LOG_CHANNEL_ID is not set: transcripts will only be sent to ticket owners")
    if not settings.VOUCHES_CHANNEL_ID:
        log.warning("VOUCHES_CHANNEL_ID is not set: vouches will fail")
    bot.run(settings.DISCORD_TOKEN, log_handler=None)


if __name__ == "__main__":
    main()
