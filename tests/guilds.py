"""Real discord.py guilds, built from the fake Discord's data."""

from unittest.mock import MagicMock

import discord

import fake_discord as fake

BOT_ROLE, PARTY, ADMIN, HIGH, INTEGRATION, SECOND = 7001, 7002, 7003, 7004, 7005, 7006


def perms(**flags) -> str:
    return str(discord.Permissions(**flags).value)


def make_guild(
    party=None,
    everyone=None,
    overwrites=(),
    bot_permissions=None,
    everyone_overwrite=None,
    party_position=2,
    channel_type=discord.ChannelType.text,
) -> discord.Guild:
    client = discord.Client(intents=discord.Intents(guilds=True))
    state = client._connection
    state.user = MagicMock(id=int(fake.APP))

    data = fake.guild_data()
    data["roles"] = [
        fake.role(
            fake.GUILD, "@everyone", everyone or perms(view_channel=True, send_messages=True), 0
        ),
        fake.role(
            str(BOT_ROLE),
            "bot",
            bot_permissions or perms(manage_roles=True, embed_links=True),
            10,
        ),
        fake.role(str(PARTY), "party", party or "0", party_position),
        fake.role(str(ADMIN), "admin", perms(administrator=True), 3),
        fake.role(str(HIGH), "high", "0", 20),
        fake.role(str(SECOND), "second", "0", 1),
        fake.role(str(INTEGRATION), "integration", "0", 1, managed=True),
    ]
    data["members"][0]["roles"] = [str(BOT_ROLE)]
    channel = data["channels"][0]
    channel.update(type=channel_type.value, bitrate=64000, user_limit=0)
    channel["permission_overwrites"] = [
        {
            "id": str(role_id),
            "type": 0,
            "allow": str(discord.Permissions(**allow).value),
            "deny": "0",
        }
        for role_id, allow in overwrites
    ]
    if everyone_overwrite:
        channel["permission_overwrites"].append(
            {
                "id": fake.GUILD,
                "type": 0,
                "allow": "0",
                "deny": str(discord.Permissions(**everyone_overwrite).value),
            }
        )
    return discord.Guild(data=data, state=state)
