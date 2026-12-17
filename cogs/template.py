"""
Copyright © Krypton 2019-Present - https://github.com/kkrypt0nn (https://krypton.ninja)
Description:
🐍 A simple template to start to code your own and personalized Discord bot in Python

Version: 6.6.0
Template: https://github.com/kkrypt0nn/Python-Discord-Bot-Template
Modified: Reduced to a single slash command that replies.
"""

import discord
from discord import app_commands
from discord.ext import commands


class Template(commands.Cog, name="template"):
    @app_commands.command(name="test", description="Check that the bot is working.")
    async def test(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message("The bot is working!")


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Template())
