"""The /birthday message pop-up."""

import logging

import discord

from birthdays import messages
from birthdays.store import BirthdayStore, Server

logger = logging.getLogger("discord_bot.message_modal")

HELP = "Use {user}, {name} or {server}. Clear the box to reset it."


class MessageModal(discord.ui.Modal, title="Birthday messages"):
    def __init__(self, store: BirthdayStore, server: Server) -> None:
        super().__init__()
        self.store = store
        self.message = self._box(messages.template(server, belated=False))
        self.belated = self._box(messages.template(server, belated=True))
        self.add_item(
            discord.ui.Label(text="On the day", description=HELP, component=self.message)
        )
        self.add_item(
            discord.ui.Label(text="If it's late", description=HELP, component=self.belated)
        )

    @staticmethod
    def _box(current: str) -> discord.ui.TextInput:
        return discord.ui.TextInput(
            style=discord.TextStyle.paragraph,
            default=current,
            required=False,
            max_length=messages.INPUT_LIMIT,
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        # They could have lost the permission while the pop-up was open.
        if not interaction.permissions.manage_guild:
            await interaction.response.send_message(
                "You need the Manage Server permission to do that.", ephemeral=True
            )
            return

        message = messages.normalize(self.message.value, messages.DEFAULT_MESSAGE)
        belated = messages.normalize(self.belated.value, messages.DEFAULT_BELATED)
        for text in (message, belated):
            if text and messages.longest_result(text) > messages.POST_LIMIT:
                await interaction.response.send_message(
                    "Not saved: with the placeholders filled in, that could pass Discord's "
                    f"{messages.POST_LIMIT}-character limit. Use fewer placeholders.",
                    ephemeral=True,
                )
                return

        await self.store.set_messages(interaction.guild_id, message, belated)

        day_state = "custom" if message else "default"
        late_state = "custom" if belated else "default"
        lines = [
            f"Saved. On the day: **{day_state}**. If it's late: **{late_state}**.",
            "Use `/birthday preview` to see it.",
        ]
        if unknown := messages.unknown_placeholders(f"{message or ''} {belated or ''}"):
            shown = ", ".join(f"`{word}`" for word in unknown)[:300]
            lines.append(f"These aren't placeholders, so they'll appear as typed: {shown}")
        if message and not messages.pings(message):
            lines.append("Without `{user}`, the birthday person won't be pinged.")
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logger.error("Saving birthday messages failed", exc_info=error)
        if not interaction.response.is_done():
            await interaction.response.send_message(
                "Something went wrong. Please try again.", ephemeral=True
            )
