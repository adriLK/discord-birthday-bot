"""The pop-up for the birthday messages setting."""

import logging

import discord

from scripts import messages
from scripts.store import BirthdayStore, Server

logger = logging.getLogger("discord_bot.message_modal")

HELP = "Added after the birthday message. Use {user}, {name}, {date} or {server}."


class MessageModal(discord.ui.Modal, title="Birthday messages"):
    def __init__(self, store: BirthdayStore, server: Server) -> None:
        super().__init__()
        self.store = store
        self.message = self._box(messages.custom(server, belated=False))
        self.belated = self._box(messages.custom(server, belated=True))
        self.add_item(
            discord.ui.Label(text="After the message", description=HELP, component=self.message)
        )
        self.add_item(
            discord.ui.Label(
                text="After the late message", description=HELP, component=self.belated
            )
        )

    @staticmethod
    def _box(current: str | None) -> discord.ui.TextInput:
        return discord.ui.TextInput(
            style=discord.TextStyle.paragraph,
            default=current or None,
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

        message = messages.normalize(self.message.value)
        belated = messages.normalize(self.belated.value)
        for default, text in (
            (messages.DEFAULT_MESSAGE, message),
            (messages.DEFAULT_BELATED, belated),
        ):
            full = messages.compose(default, text)
            if text and messages.longest_result(full) > messages.POST_LIMIT:
                await interaction.response.send_message(
                    "Not saved: with the placeholders filled in, that could pass Discord's "
                    f"{messages.POST_LIMIT}-character limit. Use fewer placeholders.",
                    ephemeral=True,
                )
                return

        await self.store.set_messages(interaction.guild_id, message, belated)

        day_state = "added" if message else "none"
        late_state = "added" if belated else "none"
        lines = [
            f"Saved. Text after the birthday message: **{day_state}**. "
            f"After the late message: **{late_state}**.",
            "Use `/birthday preview` to see it.",
        ]
        if unknown := messages.unknown_placeholders(f"{message or ''} {belated or ''}"):
            shown = ", ".join(f"`{word}`" for word in unknown)[:300]
            lines.append(f"These aren't placeholders, so they'll appear as typed: {shown}")
        if (message or belated) and not messages.pings(f"{message or ''} {belated or ''}"):
            lines.append("Add `{user}` to your text if you want the birthday person pinged.")
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logger.error("Saving birthday messages failed", exc_info=error)
        if not interaction.response.is_done():
            await interaction.response.send_message(
                "Something went wrong. Please try again.", ephemeral=True
            )
