# Ticketbot

A Discord ticket bot (`bot.py`) with a web dashboard (`app.py`) for editing its settings.

## Setup

1. Install Python 3.10 or newer, then install the packages:
   ```
   pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and fill it in. At minimum set `DISCORD_TOKEN` and `DASHBOARD_PASSWORD`.
   `.env` is git-ignored; never commit it.
3. In the Discord Developer Portal, turn on the **Server Members** and **Message Content** intents for the bot.
4. Give the bot these server permissions: Manage Channels, Manage Roles, View Channels, Send Messages,
   Read Message History, Embed Links, Attach Files.

## Running

- Bot: `python bot.py`
- Dashboard: `python app.py`, then open http://127.0.0.1:5000 and log in with `DASHBOARD_USERNAME` / `DASHBOARD_PASSWORD`.

The bot reads the JSON files every time they're used, so dashboard changes apply right away.
To change a panel that's already posted, run `/ticketpanel` again.

## Files

| Path | What it controls |
| --- | --- |
| `tickets/<panel>/config.json` | One ticket panel: embed, dropdown options, form questions, category, staff roles, permissions, welcome message |
| `configs/receipt_config.json` | `/receipt` DM layout |
| `configs/vouch_thanks_config.json` | Thank-you message with the vouch button |
| `configs/vouch_config.json` | How vouches look in the vouches channel |

Folder and file names must be lowercase letters, numbers, `-` or `_`.

## Commands

| Command | Who | What |
| --- | --- | --- |
| `/ticketpanel <panel>` | Admins | Post a ticket panel in the current channel |
| `/closeticket` | Ticket owner or staff | Send the transcript to the owner and the log channel, then delete the ticket |
| `/add <user>`, `/remove <user>` | Staff, in a ticket | Give or take away access to the ticket |
| `/receipt <customer> <amount> <item>` | Staff | DM a receipt and post a vouch button |

Staff means server admins, anyone with a role listed in `STAFF_ROLE_IDS` or `STAFF_ROLE_NAMES`,
and, inside a ticket, anyone with one of that panel's `allowed_roles`.

## Tests

```
pip install -r requirements-dev.txt
pytest
```
