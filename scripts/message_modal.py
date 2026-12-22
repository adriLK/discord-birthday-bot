"""The pop-ups for the two message settings."""

import logging

import discord

from scripts import messages
from scripts.store import BirthdayStore, Server
from scripts.text import t

logger = logging.getLogger("discord_bot.message_modal")

HELP = t("modal.messages.help")


class MessageModal(discord.ui.Modal, title=t("modal.messages.title")):
    def __init__(self, store: BirthdayStore, server: Server) -> None:
        super().__init__()
        self.store = store
        self.message = self._box(messages.custom(server, belated=False))
        self.belated = self._box(messages.custom(server, belated=True))
        self.add_item(
            discord.ui.Label(
                text=t("modal.messages.label"), description=HELP, component=self.message
            )
        )
        self.add_item(
            discord.ui.Label(
                text=t("modal.messages.label_late"), description=HELP, component=self.belated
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
            needed = t("permission.manage_guild")
            await interaction.response.send_message(
                t("common.missing_permission", permissions=needed), ephemeral=True
            )
            return

        message = messages.normalize(self.message.value)
        belated = messages.normalize(self.belated.value)
        server = await self.store.server(interaction.guild_id)
        for late, text in ((False, message), (True, belated)):
            full = messages.compose(messages.default(server, late), text)
            if text and messages.longest_result(full) > messages.POST_LIMIT:
                await interaction.response.send_message(
                    t("modal.messages.reply.too_long", limit=messages.POST_LIMIT), ephemeral=True
                )
                return

        await self.store.set_messages(interaction.guild_id, message, belated)

        added, none = t("modal.messages.reply.added"), t("modal.messages.reply.none")
        lines = [
            t(
                "modal.messages.reply.saved",
                day_state=added if message else none,
                late_state=added if belated else none,
            ),
            t("modal.messages.reply.preview_hint"),
        ]
        if unknown := messages.unknown_placeholders(f"{message or ''} {belated or ''}"):
            shown = ", ".join(f"`{word}`" for word in unknown)[:300]
            lines.append(t("modal.messages.reply.not_placeholders", words=shown))
        if (message or belated) and not messages.pings(f"{message or ''} {belated or ''}"):
            lines.append(t("modal.messages.reply.no_ping"))
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logger.error(t("terminal.announce.messages_failed"), exc_info=error)
        if not interaction.response.is_done():
            await interaction.response.send_message(
                t("common.error"), ephemeral=True
            )


DEFAULT_HELP = t("modal.default.help")


class DefaultMessageModal(discord.ui.Modal, title=t("modal.default.title")):
    """Rewrites the birthday message itself, which members and packs share."""

    def __init__(self, store: BirthdayStore, server: Server) -> None:
        super().__init__()
        self.store = store
        self.message = self._box(messages.default(server, belated=False))
        self.belated = self._box(messages.default(server, belated=True))
        labels = (t("modal.default.label"), t("modal.default.label_late"))
        for label, box in zip(labels, (self.message, self.belated)):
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
            needed = t("permission.manage_guild")
            await interaction.response.send_message(
                t("common.missing_permission", permissions=needed), ephemeral=True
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
                    problem = t("modal.default.reply.needs_name")
                elif (
                    messages.longest_result(text) > messages.DEFAULT_RESULT_LIMIT
                    or messages.longest_result(full) > messages.POST_LIMIT
                ):
                    problem = t("modal.default.reply.too_long")
            if problem:
                await interaction.response.send_message(
                    t("modal.default.reply.not_saved", problem=problem), ephemeral=True
                )
                return
            saved.append(text)

        await self.store.set_default_messages(interaction.guild_id, *saved)
        yours, built_in = t("modal.default.reply.yours"), t("modal.default.reply.built_in")
        day_state, late_state = [yours if text else built_in for text in saved]
        lines = [
            t("modal.default.reply.saved", day_state=day_state, late_state=late_state),
            t("modal.default.reply.preview_hint"),
        ]
        both = " ".join(text or "" for text in saved)
        if unknown := messages.unknown_placeholders(both):
            shown = ", ".join(f"`{word}`" for word in unknown)[:300]
            lines.append(t("modal.default.reply.not_placeholders", words=shown))
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logger.error(t("terminal.announce.default_failed"), exc_info=error)
        if not interaction.response.is_done():
            await interaction.response.send_message(
                t("common.error"), ephemeral=True
            )
