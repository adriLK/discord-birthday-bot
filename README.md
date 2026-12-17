# Discord Birthday Bot

A Discord bot that saves members' birthdays and congratulates them at midnight in their time zone.

## Commands

| Command | Who | What it does |
|---|---|---|
| `/birthday set month day [timezone]` | Everyone | Save or change your birthday |
| `/birthday show [user]` | Everyone | Show a birthday. Time zones are only shown to their owner. |
| `/birthday remove` | Everyone | Delete your birthday |
| `/birthday upcoming` | Everyone | List the next 10 birthdays |
| `/birthday channel channel` | Manage Server | Choose where announcements go |
| `/birthday timezone timezone` | Manage Server | Set the server's default time zone |
| `/test` | Everyone | Check that the bot is working |

Announcements are off until an admin runs `/birthday channel`.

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
3. On the **Installation** page, add the `bot` and `applications.commands` scopes under Guild Install, with the View Channels and Send Messages permissions. Install the bot to a test server.
4. In this folder, run:

   ```powershell
   py -3.14 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   Copy-Item .env.example .env
   ```

5. Replace the whole placeholder in `.env` with the bot token (not the client secret), then start the bot:

   ```powershell
   .\.venv\Scripts\python.exe bot.py
   ```

6. Type `/birthday` in your server. If it isn't listed, reload Discord with Ctrl+R.

Press Ctrl+C in the terminal to stop the bot. Python 3.12 or newer is required.

## Tests

No token or internet connection is needed. The end-to-end tests run the bot against a fake Discord on localhost.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest
```

## Data

Everything is stored in `birthdays.db`, which git ignores. Back up that file to back up the bot. It holds Discord IDs, month and day, optional time zone, when the birthday was saved, and which years were announced. It never holds a birth year.

`/birthday remove` deletes the birthday and time zone, but keeps the announced years to prevent repeated pings.

## Layout

```text
bot.py               startup and shutdown
cogs/birthday.py     commands and the announcement timer
cogs/template.py     /test
birthdays/dates.py   date rules
birthdays/zones.py   time zone search and lookup
birthdays/store.py   SQLite storage
tests/               test suite and fake Discord
```

## Credits

Based on [Python-Discord-Bot-Template](https://github.com/kkrypt0nn/Python-Discord-Bot-Template) by Krypton, under the [Apache License 2.0](LICENSE.md), with modifications.
