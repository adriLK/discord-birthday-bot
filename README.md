# Discord Birthday Bot

A Discord bot that saves members' birthdays and congratulates them at midnight in their time zone, and can give them a role for the day.

## Commands

| Command | Who | What it does |
|---|---|---|
| `/birthday set month day [timezone]` | Everyone | Save or change your birthday |
| `/birthday show [user]` | Everyone | Show a birthday. Time zones are only shown to their owner. |
| `/birthday remove` | Everyone | Delete your birthday |
| `/birthday upcoming [show]` | Everyone | List the next 10 birthdays: members' (the default), one of this server's packs, or all of them |
| `/birthday copy server` | Everyone | Copy your own birthday, time zone and picture from another server you are in, replacing what you have saved here. The list only shows servers you are a member of. |
| `/birthday picture [file]` | Everyone | Add or change your own birthday picture, if the server allows it. Leave empty to remove it. |
| `/birthday preview [belated]` | Manage Server | Privately see the post, with yourself as the birthday person |
| `/birthday purge [user] [user_id]` | Manage Server | Erase everything saved about a person. Pick a current member, or paste the ID of someone who left. |
| `/settings setting [value]` | Manage Server (the role also needs Manage Roles) | Change a server setting, chosen by name: announcement channel, time zone, added message text, birthday message, card color, member pictures or birthday role. Give no value to see the current one. |
| `/packs list` | Everyone | List the birthday packs and which are on here |
| `/packs enable pack` / `/packs disable pack` | Manage Server | Turn a birthday pack on or off |
| `/packs timezone pack [use]` | Manage Server | Choose whether an enabled pack's days follow its own time zone (the default) or the server's. Give no `use` to see the current choice. |
| `/packs preview pack [show] [page]` | Manage Server | Privately see the card for a random entry or the next upcoming birthday (`show`), or go through its cards 10 at a time to check pictures (`page`). The pack doesn't have to be on. |
| `/test` | Everyone | Check that the bot is working |

Announcements are off until an admin runs `/settings setting:Announcement channel channel:#birthdays`.

## Customizing messages

Every announcement is a colored card with the person's avatar. It starts with a birthday message, which by default is:

| When | Message |
|---|---|
| On the day | Today, December 20, is Ann's birthday! 🎂 |
| Up to 3 days late | December 20 was Ann's birthday! 🎂 |

`/settings setting:Birthday message` rewrites that message for your server, with a box for the day and one for late posts. It can use the placeholders below and must include `{name}` or `{user}`. Clear a box to go back to the built-in wording. Birthday packs use it too, with `{user}` shown as the name.

`/settings setting:Added message text` opens a pop-up with a box for each. Whatever you type is added after that message, in a new paragraph, and never replaces it. Clear a box to add nothing. The date is the birthday itself, without a year.

| Placeholder | Becomes |
|---|---|
| `{user}` | A mention that pings them |
| `{name}` | Their display name, without a ping |
| `{date}` | The birthday, such as December 20 |
| `{server}` | The server's name |

Capitalization doesn't matter, so `{Date}` works too.

Only the birthday person can be pinged, so `@everyone` and role mentions in a message don't notify anyone. The messages above don't ping anyone. To ping the person, put `{user}` in your added text, which also adds a mention above the card, because mentions inside cards don't ping.

`/settings setting:Card color color:#F47FFF` changes the card's color. Without Embed Links in the announcement channel the bot can't post a card, so it posts the same text without one.

## Birthday pictures

An admin can let members add their own picture to their birthday card with `/settings setting:Member pictures pictures:true`. It's off until then.

- A member adds theirs with `/birthday picture file:`, after saving their birthday. It must be a PNG, JPEG, GIF or WebP of up to 2 MB, and the bot checks the file really is one. Anyone can replace it, or remove it with `/birthday picture` and no file, at any time, even if the server later turns pictures off.
- The picture shows at full width in that person's card on their birthday only. It's kept only as long as the person's birthday is.
- The bot keeps its own copy as a file in `birthdays/pictures`, so it keeps working even if the original message is deleted. Files are named by server and person, like `pictures/<server id>/<user id>.png`.
- The bot needs Attach Files in the announcement channel. Without it, cards post without pictures.
- Total picture storage is capped by `picture_storage_gb` in `config.toml` (see Settings below). When it's full, a member who tries to add a picture is told there isn't enough storage space, and nothing is saved. Replacing your own picture counts only the difference. Before refusing, the bot deletes pictures of people who have left their server (or whose server the bot left), the longest saved first, and only as many as needed. Their birthdays stay, and current members' pictures are never deleted this way.
- Pictures aren't reviewed, so a member could pick something unsuitable for the channel. Only turn this on if you trust your members. `/birthday purge` removes a person's picture along with everything else about them, and turning the setting off stops all pictures from posting.
- `/birthday preview` shows your own picture, if you have one.

## Birthday packs

A pack is a list of birthdays that belong to no Discord user, such as a franchise's characters or U.S. presidents. Each is its own CSV file in the `packs` folder. Whoever runs the bot adds them, and each server chooses which to turn on. None are on until then.

- Pack birthdays are posted in the announcement channel from midnight in the **pack's** time zone, or the server's for a pack without one. `/packs timezone` switches a pack to the server's; turning the pack off resets that. So a pack on Japan's time posts "Today, May 2" while it is still May 1 in the Americas. Each gets a card worded and laid out like a member's, with the picture at full width and the pack's name underneath. There is no avatar. Pack birthdays due on the same day share one message (up to 10 cards a message); packs in different time zones may be posted separately, and members' birthdays are still posted separately.
- Pack posts ping nobody, give no role, and don't use the server's added birthday messages.
- Turning a pack on doesn't announce days that have already passed, and turning it off and on again doesn't repeat a post.
- Pictures are `https://` links that Discord loads itself; the bot never downloads them. A link that stops working just leaves the card without a picture. The `pictures` setting is about members' own pictures and doesn't affect packs.

### Making a pack

1. Add a CSV file to `packs`. Its file name becomes the pack's ID (lowercase letters, digits and hyphens; not `users` or `all`):

   ```text
   # name: US Presidents
   # description: A sample of U.S. presidents
   id,name,month,day,image_url,year,pronoun,birth_region,birthplace
   james-polk,James K. Polk,11,2,https://example.com/polk.jpg,1795,he,"Pineville, North Carolina",
   ```

   Each `id` must be unique in the pack. Don't change it later, or that birthday can be announced a second time. `image_url` can be left empty, and so can the next four, or their columns left out:

   - `year` is the year of birth (1 or later). With it, the card adds a second line, such as "He was born 231 years ago, in 1795." Without it, that line is left off.
   - `pronoun` is `he`, `she`, `they` or `it`, used in that sentence. Left empty, it says "They were".
   - `birth_region` is the town, state or country of birth, up to 100 characters. The second line then reads "He was born in Pineville, North Carolina 231 years ago, in 1795." A place with a comma needs quotes in a text editor; spreadsheets add them for you.
   - `birthplace` is the named place of birth, such as the farm a racehorse was bred at, up to 100 characters. The line then reads "born at Shadai Farm in Chitose, Hokkaido".

   A pack can have its own time zone, with a line above the column line such as `# timezone: Asia/Tokyo`. Umamusume uses that one.

   A pack can word that second line itself, with a line above the column line:

   ```text
   # message: The IRL racehorse was born{at_birthplace}{in_birth_region} {years} ago, in {year}.
   ```

   | Placeholder | Becomes |
   |---|---|
   | `{year}` | The year of birth |
   | `{years}` | How long ago that was, such as "31 years" |
   | `{they_were}` | "He was", "She was", "They were" or "It was", from the entry's pronoun |
   | `{birth_region}` | The region of birth |
   | `{in_birth_region}` | " in " and the place, or nothing for an entry with no place |
   | `{birthplace}` | The birthplace |
   | `{at_birthplace}` | " at " and the birthplace, or nothing for an entry without one |
   | `{name}` | The entry's name |
   | `{date}` | The birthday, such as December 20 |

   Without a `# message:` line it is `{they_were} born{at_birthplace}{in_birth_region} {years} ago, in {year}.` A message that uses `{year}`, `{years}`, `{birth_region}` or `{birthplace}` is left off entries without that detail; any other message is always shown. It can be up to 200 characters.

2. Restart the bot. It reads the packs when it starts, so do this after any change to a CSV too. A file with a mistake is skipped, and the terminal says why.

Only put in the folder pack files you trust.

## Changing the wording

Everything the bot says is in `lang/en.toml`, grouped by command, with a note above a line saying when it appears and what the `{words}` in it are. Edit it, run the tests, then restart the bot. Command and option names aren't in the file.

The tests use their own frozen copy, `tests/wording.toml`, so rewording doesn't break them. They do check that `lang/en.toml` has the same entries, uses no placeholder the bot won't fill, and stays within Discord's length limits. A new entry goes in both files.

## Birthday role

- It's given from midnight to midnight in the person's time zone, checked every 15 minutes. It works without an announcement channel.
- Each person gets at most one role day per year, and it's never belated. Removing the birthday, or changing it to another date, ends the day and takes the role back at the next check; the new date doesn't start a second one until next year.
- If the bot was offline when the day ended, it removes the role when it next starts.
- The bot only removes roles that it gave. If a moderator takes one away, the bot doesn't give it back.
- The bot needs Manage Roles, and its own role must be above the birthday role. If it loses either, it can't remove the role until that's fixed.

**Anyone can get this role by saving today as their birthday.** For that reason:

- A role may only add everyday permissions, such as sending messages or joining voice. Roles with anything else, including moderator or admin permissions, server-wide or in any channel, are refused. If the role gains one later, it's taken back at the next check.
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

`config.toml`, next to `bot.py`, holds the bot owner's settings. The bot makes it with the defaults the first time it runs, and git ignores it, so your changes stay yours. Restart the bot after changing it. Delete it to go back to the defaults. If it has a mistake the bot says what's wrong and doesn't start.

| Setting | Default | What it does |
|---|---|---|
| `picture_storage_gb` | `1` | The most space, in GB (1 GB is 1024 MB), that all members' pictures may use together |
| `warn_at_percent` | `80` | Warn in the terminal once pictures use this much of that space |

The terminal shows the total at startup and after every picture added or removed, for example `Birthday pictures: 3 saved pictures, 2.50 MB of the 1.00 GB limit (0%)`. At the warning level it adds a warning line, and another when storage is full. Backup files made before upgrades aren't counted.

## Updating

Stop the bot and start it again. If the database format changed, the bot first saves a copy beside it, in the `birthdays` folder, as `users.v<old version>-<time>.db.bak`, then upgrades it. Those backups hold the database only, not the picture files.

Before going back to code from before the birthday role, turn the role off and wait for it to be removed, as the older code won't remove it.

## Tests

No token or internet connection is needed. The end-to-end tests run the bot against a fake Discord on localhost.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest
```

## Data

Everything is stored in the `birthdays` folder, which git ignores. The bot makes it if it's missing. Back up that whole folder to back up the bot: `users.db` holds Discord IDs, month and day, optional time zone, when the birthday was saved, which years were announced or given a role, roles the bot has out, each server's settings, the name and size of each picture, and which packs each server has on and what it has posted from them. The pictures themselves are files in `birthdays/pictures`. The bot never holds a birth year.

When it starts, the bot deletes picture files that no saved picture refers to, such as leftovers from a crash, and warns about any saved picture whose file has gone missing. It only touches files in that folder named like the ones it makes.

A member's birthday is kept if they leave the server, so it's still there if they rejoin.

`/birthday remove` deletes the birthday, time zone and picture, but keeps those years to prevent repeated pings and roles. An admin can use `/birthday purge` to erase everything about a person, those years included. For someone who has left, turn on Developer Mode in Discord, right-click them wherever they appear (such as an old message) and choose Copy User ID, then paste it as `user_id`. Neither can change `.db.bak` backups, so delete those when you no longer need them.

## Layout

```text
bot.py                      startup and shutdown
config.toml                 the owner's settings, made on first run
lang/en.toml                everything the bot says
run.bat                     starts the bot on Windows
cogs/birthday.py            commands and the announcement timer
cogs/settings.py            the /settings command
cogs/packs.py               the /packs commands
cogs/template.py            /test
scripts/dates.py          date rules
scripts/text.py           reads lang/en.toml
scripts/zones.py          time zone search and lookup
scripts/store.py          SQLite storage
scripts/packs.py          reads and writes birthday packs
packs/                      birthday packs, one CSV each
scripts/migrations.py     database upgrades and backups
scripts/config.py         reads config.toml
scripts/storage.py        picture storage readout and warnings
scripts/picture_files.py   where picture files are kept
scripts/messages.py       placeholders and text rules
scripts/message_modal.py  the birthday messages pop-up
scripts/posts.py          builds posts and previews
scripts/role_rules.py     which roles are safe
scripts/role_manager.py   gives and removes the role
birthdays/users.db         the database, made on first run (not in git)
birthdays/pictures/         members' pictures, one file each (not in git)
tests/                      test suite and fake Discord
```

## Credits

Based on [Python-Discord-Bot-Template](https://github.com/kkrypt0nn/Python-Discord-Bot-Template) by Krypton, under the [Apache License 2.0](LICENSE.md), with modifications.
