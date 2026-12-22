"""The pop-ups for the two message settings."""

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
        server = await self.store.server(interaction.guild_id)
        for late, text in ((False, message), (True, belated)):
            full = messages.compose(messages.default(server, late), text)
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


DEFAULT_HELP = "Use {name}, {date}, {user} or {server}. Empty restores the built-in one."


class DefaultMessageModal(discord.ui.Modal, title="Default birthday message"):
    """Rewrites the birthday message itself, which members and packs share."""

    def __init__(self, store: BirthdayStore, server: Server) -> None:
        super().__init__()
        self.store = store
        self.message = self._box(messages.default(server, belated=False))
        self.belated = self._box(messages.default(server, belated=True))
        for label, box in (("On the day", self.message), ("When it's late", self.belated)):
            self.add_item(discord.ui.Label(text=label, description=DEFAULT_HELP, component=box))

    @staticmethod
    def _box(current: str) -> discord.ui.TextInput:
        return discord.ui.TextInput(
            style=discord.TextStyle.paragraph,
            default=current,
            required=False,
            max_length=messages.DEFAULT_INPUT_LIMIT,
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        # They could have lost the permission while the pop-up was open.
        if not interaction.permissions.manage_guild:
            await interaction.response.send_message(
                "You need the Manage Server permission to do that.", ephemeral=True
            )
            return

        server = await self.store.server(interaction.guild_id)
        saved = []
        for late, box, built_in in (
            (False, self.message, messages.DEFAULT_MESSAGE),
            (True, self.belated, messages.DEFAULT_BELATED),
        ):
            text = messages.normalize(box.value)
            if text == built_in:
                text = None  # Unchanged, so it isn't the server's own wording.
            problem = None
            if text:
                lowered = text.lower()
                full = messages.compose(text, messages.custom(server, late))
                if "{name}" not in lowered and "{user}" not in lowered:
                    problem = "include `{name}` or `{user}`, so people know whose birthday it is."
                elif (
                    messages.longest_result(text) > messages.DEFAULT_RESULT_LIMIT
                    or messages.longest_result(full) > messages.POST_LIMIT
                ):
                    problem = "that could get too long once filled in. Shorten it."
            if problem:
                await interaction.response.send_message(f"Not saved: {problem}", ephemeral=True)
                return
            saved.append(text)

        await self.store.set_default_messages(interaction.guild_id, *saved)
        states = ["yours" if text else "built-in" for text in saved]
        lines = [
            f"Saved. Message on the day: **{states[0]}**. When it's late: **{states[1]}**.",
            "Use `/birthday preview` to see it. Packs use it too.",
        ]
        both = " ".join(text or "" for text in saved)
        if unknown := messages.unknown_placeholders(both):
            shown = ", ".join(f"`{word}`" for word in unknown)[:300]
            lines.append(f"These aren't placeholders, so they'll appear as typed: {shown}")
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logger.error("Saving the default message failed", exc_info=error)
        if not interaction.response.is_done():
            await interaction.response.send_message(
                "Something went wrong. Please try again.", ephemeral=True
            )
