# Discord Birthday Bot

A Discord bot that saves members' birthdays and congratulates them at midnight in their time zone, and can give them a role for the day.

## Commands

| Command | Who | What it does |
|---|---|---|
| `/birthday set month day [timezone]` | Everyone | Save or change your birthday |
| `/birthday show [user]` | Everyone | Show a birthday. Time zones are only shown to their owner. |
| `/birthday remove` | Everyone | Delete your birthday |
| `/birthday upcoming` | Everyone | List the next 10 birthdays |
| `/birthday picture [file]` | Everyone | Add or change your own birthday picture, if the server allows it. Leave empty to remove it. |
| `/birthday channel channel` | Manage Server | Choose where announcements go |
| `/birthday timezone timezone` | Manage Server | Set the server's default time zone |
| `/birthday message` | Manage Server | Edit or reset the on-the-day and belated messages |
| `/birthday preview [belated]` | Manage Server | Privately see the post, with yourself as the birthday person |
| `/birthday embed enabled [color] [pictures]` | Manage Server | Post as a colored card with the person's avatar. Optionally let members add their own picture. |
| `/birthday purge [user] [user_id]` | Manage Server | Erase everything saved about a person. Pick a current member, or paste the ID of someone who left. |
| `/birthday role [role]` | Manage Server and Manage Roles | Choose the role for the day. Leave empty to turn it off. |
| `/test` | Everyone | Check that the bot is working |

Announcements are off until an admin runs `/birthday channel`.

## Customizing messages

`/birthday message` opens a pop-up with both messages filled in. Clear a box to reset it.

| Placeholder | Becomes |
|---|---|
| `{user}` | A mention that pings them |
| `{name}` | Their display name, without a ping |
| `{server}` | The server's name |

Only the birthday person can be pinged, so `@everyone` and role mentions in a message don't notify anyone.

With the embed on, the message goes inside the card, and `{user}` also adds a mention above it, because mentions inside cards don't ping. Without Embed Links, the bot posts plain text.

## Birthday pictures

An admin can let members add their own picture to their birthday card with `/birthday embed pictures:true`. It's off until then.

- A member adds theirs with `/birthday picture file:`, after saving their birthday. It must be a PNG, JPEG, GIF or WebP of up to 2 MB, and the bot checks the file really is one. Anyone can replace it, or remove it with `/birthday picture` and no file, at any time, even if the server later turns pictures off.
- The picture shows at full width in that person's card on their birthday only. It isn't used in plain text posts, and it's kept only if the person's birthday is.
- The bot keeps a copy in its database, so it keeps working even if the original message is deleted.
- The bot needs Attach Files in the announcement channel. Without it, cards post without pictures.
- Total picture storage is capped by `picture_storage_gb` in `config.toml` (see Settings below). When it's full, a member who tries to add a picture is told there isn't enough storage space, and nothing is saved. Replacing your own picture counts only the difference.
- Pictures aren't reviewed, so a member could pick something unsuitable for the channel. Only turn this on if you trust your members. `/birthday purge` removes a person's picture along with everything else about them, and turning the setting off stops all pictures from posting.
- `/birthday preview` shows your own picture, if you have one.

## Birthday role

- It's given from midnight to midnight in the person's time zone, checked every 15 minutes. It works without an announcement channel.
- Each person gets at most one role day per year, and it's never belated. Changing or removing the birthday ends it.
- If the bot was offline when the day ended, it removes the role when it next starts.
- The bot only removes roles that it gave. If a moderator takes one away, the bot doesn't give it back.
- The bot needs Manage Roles, and its own role must be above the birthday role. If it loses either, it can't remove the role until that's fixed.

**Anyone can get this role by saving today as their birthday.** For that reason:

- Roles with moderator or admin permissions, server-wide or in any channel, are refused. If the role gains one later, it's taken back at the next check.
- The admin choosing it can only choose a role below their own.
- A role that opens up channels @everyone can't see, post in or join is allowed with a warning when it's chosen. Later changes to that access aren't flagged.
- The bot can't see what other bots or AutoMod allow a role to do, so use a role made just for birthdays.

## How announcements work

- The time zone is the user's own if set, otherwise the server's, otherwise UTC. To go back to the server's, choose **Server default** in `/birthday set`.
- The bot checks at startup and every 15 minutes.
- If the bot was offline, it posts a belated message for up to 3 days.
- A birthday saved after it has passed waits until next year.
- Each person is announced at most once per server per year, even if they change or re-add their birthday.
- February 29 is celebrated on February 28 in non-leap years.
- Members who left the server aren't announced.
- If the bot is killed while sending a message, that announcement may be missed. It is never repeated.
- If the connection drops while Discord is confirming a message, the retry may post it twice.

## Setup (Windows)

1. Create an application in the [Discord Developer Portal](https://discord.com/developers/applications).
2. On the **Bot** page, reset and copy the token. No privileged intents are needed.
3. On the **Installation** page, add the `bot` and `applications.commands` scopes under Guild Install, with the View Channels, Send Messages, Embed Links, Attach Files and Manage Roles permissions. Install the bot to a test server. To use the birthday role, drag the bot's role above it in **Server Settings → Roles**.
4. In this folder, run:

   ```powershell
   py -3.14 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   Copy-Item .env.example .env
   ```

5. Replace the whole placeholder in `.env` with the bot token (not the client secret), then start the bot by double-clicking `run.bat`, or from a terminal:

   ```powershell
   .\run.bat
   ```

   `run.bat` runs `bot.py` in the virtual environment and keeps its window open if the bot stops with an error. It doesn't restart the bot, so start it again if it stops.

6. Type `/birthday` in your server. If it isn't listed, reload Discord with Ctrl+R.

Press Ctrl+C in the bot's window to stop it. Python 3.12 or newer is required.

## Settings

`config.toml`, next to `bot.py`, holds the bot owner's settings. Restart the bot after changing it. If the file is missing the defaults are used, and if it has a mistake the bot says what's wrong and doesn't start.

| Setting | Default | What it does |
|---|---|---|
| `picture_storage_gb` | `1` | The most space, in GB (1 GB is 1024 MB), that all members' pictures may use together |
| `warn_at_percent` | `80` | Warn in the terminal once pictures use this much of that space |

The terminal shows the total at startup and after every picture added or removed, for example `Birthday pictures: 3 saved pictures, 2.50 MB of the 1.00 GB limit (0%)`. At the warning level it adds a warning line, and another when storage is full. Backup files made before upgrades aren't counted.

## Updating

Stop the bot and start it again. If the database format changed, the bot first saves a copy beside it as `birthdays.v<old version>-<time>.db.bak`, then upgrades it.

Before going back to code from before the birthday role, turn the role off and wait for it to be removed, as the older code won't remove it.

## Tests

No token or internet connection is needed. The end-to-end tests run the bot against a fake Discord on localhost.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest
```

## Data

Everything is stored in `birthdays.db`, which git ignores. Back up that file to back up the bot. It holds Discord IDs, month and day, optional time zone, pictures members uploaded, when the birthday was saved, which years were announced or given a role, roles the bot has out, and each server's settings. It never holds a birth year.

A member's birthday is kept if they leave the server, so it's still there if they rejoin.

`/birthday remove` deletes the birthday, time zone and picture, but keeps those years to prevent repeated pings and roles. An admin can use `/birthday purge` to erase everything about a person, those years included. For someone who has left, turn on Developer Mode in Discord, right-click them wherever they appear (such as an old message) and choose Copy User ID, then paste it as `user_id`. Neither can change `.db.bak` backups, so delete those when you no longer need them.

## Layout

```text
bot.py                      startup and shutdown
config.toml                 the owner's settings
run.bat                     starts the bot on Windows
cogs/birthday.py            commands and the announcement timer
cogs/template.py            /test
birthdays/dates.py          date rules
birthdays/zones.py          time zone search and lookup
birthdays/store.py          SQLite storage
birthdays/migrations.py     database upgrades and backups
birthdays/config.py         reads config.toml
birthdays/storage.py        picture storage readout and warnings
birthdays/messages.py       placeholders and text rules
birthdays/message_modal.py  the /birthday message pop-up
birthdays/posts.py          builds posts and previews
birthdays/role_rules.py     which roles are safe
birthdays/role_manager.py   gives and removes the role
tests/                      test suite and fake Discord
```

## Credits

Based on [Python-Discord-Bot-Template](https://github.com/kkrypt0nn/Python-Discord-Bot-Template) by Krypton, under the [Apache License 2.0](LICENSE.md), with modifications.
