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

### Panel settings worth knowing

| Setting | What it does |
| --- | --- |
| `link_label`, `link_url` | The link button under the panel. Set `link_url` to `""` to hide it |
| `ping_roles` | Role IDs pinged when a ticket opens, e.g. `[123456789012345678]`. To ping a role that isn't set as mentionable, the bot needs the "Mention @everyone, @here and All Roles" permission |
| `allowed_roles` | Role IDs that can see and manage this panel's tickets |
| `use_form`, `form_fields` | Up to 5 questions the customer answers before the ticket opens |

### Receipts and spending totals

`/receipt` records each purchase in `data/purchases.json` and shows the customer's running total on the receipt.
That file is created automatically, is git-ignored (it's customer data), and should be backed up with the bot.
Turn the total off with `"show_total": false` in `receipt_config.json`, or change `currency_symbol` and `total_label`.

## Commands

| Command | Who | What |
| --- | --- | --- |
| `/ticketpanel <panel>` | Admins | Post a ticket panel in the current channel |
| `/closeticket` (or the Close Ticket button) | Ticket owner or staff | Show each step in the ticket while it sends the transcript to the owner and the log channel, then delete the ticket |
| `/add <user>`, `/remove <user>` | Staff, in a ticket | Give or take away access to the ticket |
| `/receipt <customer> <amount> <item>` | Staff | DM a receipt with the customer's total spent, and post a vouch button |

Staff means server admins, anyone with a role listed in `STAFF_ROLE_IDS` or `STAFF_ROLE_NAMES`,
and, inside a ticket, anyone with one of that panel's `allowed_roles`.

## Tests

```
pip install -r requirements-dev.txt
pytest
```
