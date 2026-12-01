import discord
from discord.ext import commands
from discord import app_commands
import os, json, io
from datetime import datetime

GUILD_ID = 1116123036249231440
TICKET_FOLDER = "tickets"
LOG_CHANNEL_ID = 1116123036328927314  # Replace with your log channel ID
VOUCHES_CHANNEL_ID = 1116123036962275337  # Replace with your vouches channel ID
RECEIPT_CONFIG = os.path.join("configs", "receipt_config.json")  # Path to custom receipt config

intents = discord.Intents.default()
intents.message_content = True
intents.guilds = True
intents.members = True

bot = commands.Bot(command_prefix="!", intents=intents)

class TicketDropdown(discord.ui.Select):
    def __init__(self, options):
        select_options = [
            discord.SelectOption(label=opt["title"], description=opt["description"], value=opt["panel"]) for opt in options
        ]
        super().__init__(placeholder="Select a ticket option...", options=select_options, custom_id="dropdown_ticket")

    async def callback(self, interaction: discord.Interaction):
        await create_ticket_for_user(interaction, self.values[0])

class TicketDropdownView(discord.ui.View):
    def __init__(self, options):
        super().__init__(timeout=None)
        self.add_item(TicketDropdown(options))

class TicketButton(discord.ui.View):
    def __init__(self, panel_name: str):
        super().__init__(timeout=None)
        self.panel_name = panel_name
        self.add_item(discord.ui.Button(label="Instant Delivery", style=discord.ButtonStyle.link, url="https://geniuscorp.shop"))

    @discord.ui.button(label="Open Ticket", style=discord.ButtonStyle.green, custom_id="open_ticket")
    async def open_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        await create_ticket_for_user(interaction, self.panel_name)

class CloseButton(discord.ui.View):
    def __init__(self, channel: discord.TextChannel, user: discord.User):
        super().__init__(timeout=None)
        self.channel = channel
        self.user = user

    @discord.ui.button(label="Close Ticket", style=discord.ButtonStyle.red, custom_id="close_ticket")
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.user and not interaction.user.guild_permissions.manage_channels:
            await interaction.response.send_message("❌ You don't have permission to close this ticket.", ephemeral=True)
            return

        messages = [msg async for msg in self.channel.history(limit=1000, oldest_first=True)]
        transcript = "\n".join([f"[{msg.created_at.strftime('%Y-%m-%d %H:%M')}] {msg.author}: {msg.content}" for msg in messages])
        transcript_file = discord.File(io.StringIO(transcript), filename="transcript.txt")

        log_channel = bot.get_channel(LOG_CHANNEL_ID)
        if log_channel:
            await log_channel.send(content=f"📄 Transcript for {self.channel.name}", file=transcript_file)
        try:
            await self.user.send(content=f"📄 Here's the transcript for your ticket: {self.channel.name}", file=transcript_file)
        except:
            pass

        await self.channel.delete()

class VouchModal(discord.ui.Modal, title="Leave a Vouch"):
    def __init__(self, user_id):
        super().__init__()
        self.user_id = user_id
        self.add_item(discord.ui.TextInput(label="What would you like to say?", style=discord.TextStyle.paragraph, custom_id="vouch"))

    async def on_submit(self, interaction: discord.Interaction):
        vouch_channel = bot.get_channel(VOUCHES_CHANNEL_ID)
        if not vouch_channel:
            await interaction.response.send_message("❌ Vouch channel not found.", ephemeral=True)
            return

        config_path = os.path.join("configs", "vouch_config.json")
        if not os.path.exists(config_path):
            await interaction.response.send_message("❌ Vouch config not found.", ephemeral=True)
            return

        with open(config_path, "r") as f:
            config = json.load(f)

        embed = discord.Embed(
            title=config.get("title", "New Vouch"),
            description=self.children[0].value,
            color=int(config.get("color", "#00ff00").lstrip("#"), 16)
        )
        embed.set_author(name=f"Vouch from {interaction.user}", icon_url=interaction.user.avatar.url if interaction.user.avatar else None)

        footer = config.get("footer")
        if footer:
            embed.set_footer(text=footer.get("text", ""), icon_url=footer.get("icon_url"))

        await vouch_channel.send(embed=embed)
        await interaction.response.send_message("✅ Vouch submitted. Thanks!", ephemeral=True)
        await vouch_channel.send(f"Vouch from <@{self.user_id}>")

class VouchView(discord.ui.View):
    def __init__(self, user_id):
        super().__init__(timeout=None)
        self.user_id = user_id
        self.add_item(VouchButton(user_id))

class VouchButton(discord.ui.Button):
    def __init__(self, user_id):
        super().__init__(label="Leave a Vouch", style=discord.ButtonStyle.success)
        self.user_id = user_id

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(VouchModal(self.user_id))

async def create_ticket_for_user(interaction: discord.Interaction, panel_name: str):
    """
    Creates a ticket channel for the user who interacted with the ticket dropdown or button.
    """
    guild = interaction.guild
    user = interaction.user

    # Check if the user already has a ticket
    existing_ticket = discord.utils.get(guild.text_channels, name=f"ticket-{user.id}")
    if existing_ticket:
        await interaction.response.send_message("❌ You already have an open ticket.", ephemeral=True)
        return

    # Create the ticket channel
    category = discord.utils.get(guild.categories, name="Tickets")  # Ensure a 'Tickets' category exists
    if not category:
        category = await guild.create_category("Tickets")

    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        user: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
    }

    ticket_channel = await guild.create_text_channel(name=f"ticket-{user.id}", category=category, overwrites=overwrites)

    # Send a message in the ticket channel
    await ticket_channel.send(
        f"Hello {user.mention}, thank you for creating a ticket! A staff member will be with you shortly.",
        view=CloseButton(ticket_channel, user)
    )

    # Respond to the interaction
    await interaction.response.send_message(
        f"✅ Your ticket has been created: {ticket_channel.mention}", ephemeral=True
    )

@bot.tree.command(name="receipt", description="Send a receipt to a customer via DM")
async def receipt(interaction: discord.Interaction, customer: discord.Member, amount: str, item: str):
    if not os.path.exists(RECEIPT_CONFIG):
        await interaction.response.send_message("❌ Receipt config not found.", ephemeral=True)
        return

    with open(RECEIPT_CONFIG, "r") as f:
        config = json.load(f)

    embed = discord.Embed(
        title=config.get("title", "Receipt (Customer's Copy)"),
        color=int(config.get("color", "#008080").lstrip("#"), 16)
    )
    embed.add_field(name=config.get("customer_label", "Customer"), value=f"<@{customer.id}>", inline=False)
    embed.add_field(name=config.get("amount_label", "Amount Spent"), value=amount, inline=False)
    embed.add_field(name=config.get("item_label", "Items Purchased"), value=item, inline=False)
    embed.add_field(name=config.get("note_label", "Note"), value=config.get("note_text", "Thanks for shopping with us!"), inline=False)

    footer = config.get("footer")
    if footer:
        embed.set_footer(text=footer.get("text", ""), icon_url=footer.get("icon_url"))

    image = config.get("image_url")
    if image:
        embed.set_image(url=image)

    await customer.send(embed=embed, silent=True)

    vouch_thanks_config = os.path.join("configs", "vouch_thanks_config.json")
    if os.path.exists(vouch_thanks_config):
        with open(vouch_thanks_config, "r") as f:
            thanks_cfg = json.load(f)
        thank_you_embed = discord.Embed(
            title=thanks_cfg.get("title"),
            description=thanks_cfg.get("description", "Thanks for shopping with GeniusCorp! If you'd like, feel free to leave a vouch below."),
            color=int(thanks_cfg.get("color", "#008080").lstrip("#"), 16)
        )
        if footer := thanks_cfg.get("footer"):
            thank_you_embed.set_footer(text=footer.get("text", ""), icon_url=footer.get("icon_url"))
        if image := thanks_cfg.get("image_url"):
            thank_you_embed.set_image(url=image)
    else:
        thank_you_embed = discord.Embed(
            description="Thanks for shopping with GeniusCorp! If you'd like, feel free to leave a vouch below.",
            color=discord.Color.teal()
        )

    await interaction.channel.send(embed=thank_you_embed, view=VouchView(customer.id))
    await interaction.response.send_message(f"✅ Receipt sent to {customer.mention}.", ephemeral=True)

@bot.tree.command(name="ticketpanel", description="Post a ticket panel")
@app_commands.describe(panel="The ticket panel folder name")
async def ticketpanel(interaction: discord.Interaction, panel: str):
    if not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message("❌ You must be an admin to use this command.", ephemeral=True)
        return

    panel_path = os.path.join(TICKET_FOLDER, panel, "config.json")
    if not os.path.exists(panel_path):
        await interaction.response.send_message("❌ Panel config not found.", ephemeral=True)
        return

    with open(panel_path, "r") as f:
        config = json.load(f)

    color = int(config.get("embed_color", "#2f3136").lstrip("#"), 16)
    embed = discord.Embed(
        title=config.get("embed_title", "Open a Ticket"),
        description=config.get("embed_description", "Click below to create a ticket."),
        color=color
    )

    if footer_img := config.get("footer_image"):
        embed.set_image(url=footer_img)

    if config.get("use_dropdown") and "dropdown_options" in config:
        view = TicketDropdownView(config["dropdown_options"])
    else:
        view = TicketButton(panel_name=panel)

    await interaction.channel.send(embed=embed, view=view)
    await interaction.response.send_message("✅ Ticket panel posted.", ephemeral=True)

@bot.tree.command(name="closeticket", description="Sends transcript to the ticket creator, logs it, and closes the ticket.")
async def closeticket(interaction: discord.Interaction):
    # Allowed roles for using the command
    allowed_roles = ["Support", "Owner"]
    if not any(role.name in allowed_roles for role in interaction.user.roles):
        await interaction.response.send_message("❌ You don't have permission to use this command.", ephemeral=True)
        return

    await interaction.response.send_message("📤 Generating transcript...", ephemeral=True)

    channel = interaction.channel

    # Step 1: Collect messages from the channel
    messages = [msg async for msg in channel.history(limit=1000, oldest_first=True)]

    # Step 2: Determine the ticket creator (first non-bot message)
    ticket_creator = None
    for msg in messages:
        if not msg.author.bot:
            ticket_creator = msg.author
            break

    if not ticket_creator:
        await interaction.response.send_message("❌ Could not determine the ticket creator.", ephemeral=True)
        return

    # Step 3: Generate transcript
    transcript_text = "\n".join(
        f"[{msg.created_at.strftime('%Y-%m-%d %H:%M')}] {msg.author}: {msg.content or '[No content]'}"
        for msg in messages
    )
    transcript_file = discord.File(io.BytesIO(transcript_text.encode('utf-8')), filename="transcript.txt")

    # Step 4: Send transcript to ticket creator
    try:
        await ticket_creator.send(
            content=f"📄 Here's the transcript for your ticket: {channel.name}",
            file=transcript_file
        )
    except Exception as e:
        print(f"❌ Could not send transcript to ticket creator: {e}")

    # Step 5: Send transcript to log channel
    log_channel = bot.get_channel(LOG_CHANNEL_ID)
    if log_channel:
        await log_channel.send(
            content=f"📄 Transcript for {channel.name}",
            file=transcript_file
        )
    else:
        print("❌ Log channel not found.")

    # Step 6: Delete the ticket channel
    await channel.delete()
    print(f"✅ Ticket channel {channel.name} closed successfully.")

@bot.tree.command(name="add", description="Add a user to this ticket")
@app_commands.describe(user="The user to add to the ticket")
async def add(interaction: discord.Interaction, user: discord.Member):
    allowed_roles = ["Support", "Owner"]  # Edit roles as needed
    if not any(role.name in allowed_roles for role in interaction.user.roles):
        await interaction.response.send_message("❌ You don't have permission to use this command.", ephemeral=True)
        return

    channel = interaction.channel
    try:
        await channel.set_permissions(user, view_channel=True, send_messages=True, read_message_history=True)
        await interaction.response.send_message(f"✅ {user.mention} has been added to the ticket.", ephemeral=True)
    except Exception as e:
        await interaction.response.send_message(f"❌ Failed to add user: {e}", ephemeral=True)

@bot.tree.command(name="remove", description="Remove a user from this ticket")
@app_commands.describe(user="The user to remove from the ticket")
async def remove(interaction: discord.Interaction, user: discord.Member):
    allowed_roles = ["Support", "Owner"]  # Edit roles as needed
    if not any(role.name in allowed_roles for role in interaction.user.roles):
        await interaction.response.send_message("❌ You don't have permission to use this command.", ephemeral=True)
        return

    channel = interaction.channel
    try:
        await channel.set_permissions(user, overwrite=None)
        await interaction.response.send_message(f"✅ {user.mention} has been removed from the ticket.", ephemeral=True)
    except Exception as e:
        await interaction.response.send_message(f"❌ Failed to remove user: {e}", ephemeral=True)

@bot.event
async def on_ready():
    await bot.wait_until_ready()
    bot.tree.copy_global_to(guild=discord.Object(id=GUILD_ID))
    await bot.tree.sync(guild=discord.Object(id=GUILD_ID))
    print(f"[READY] Logged in as {bot.user}")

from config import TOKEN
bot.run(TOKEN)