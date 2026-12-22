"""Gives out the birthday role and takes it back."""

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, time, timedelta

import discord
from discord.ext import commands

from scripts import dates, role_rules, zones
from scripts.store import BirthdayStore, RoleGrant
from scripts.text import t

logger = logging.getLogger("discord_bot.roles")

YIELD_EVERY = 200  # Rows between letting the bot answer Discord.


class RoleManager:
    """
    Each check compares who should have the role with who was given it, and
    fixes the difference. All state is in the database, so restarts don't matter.
    """

    def __init__(
        self,
        bot: commands.Bot,
        store: BirthdayStore,
        lock: asyncio.Lock,
        is_closing: Callable[[], bool],
    ) -> None:
        self.bot = bot
        self.store = store
        self._lock = lock
        self._is_closing = is_closing

    async def check(self, now: datetime) -> None:
        await self._start_days(now)
        wanted = await self.store.wanted_roles(now)
        held = await self.store.held_roles()

        # Take roles back first, as that's the part that matters for safety.
        for grant in held:
            try:
                await self._revoke_if_needed(grant, grant in wanted, now)
            except Exception:
                logger.exception(t("terminal.role.revoke_failed", grant=grant))

        for grant in wanted:
            if held.get(grant):
                continue  # Already given. If a moderator took it away, leave it that way.
            try:
                await self._grant(grant, now)
            except Exception:
                logger.exception(t("terminal.role.grant_failed", grant=grant))

        await self.store.forget_ended_days(now)

    async def _start_days(self, now: datetime) -> None:
        for count, (server, birthday) in enumerate(await self.store.with_role(), 1):
            if count % YIELD_EVERY == 0:
                await asyncio.sleep(0)
            try:
                zone = zones.resolve(birthday.timezone, server.timezone)
                today = now.astimezone(zone).date()
                due = dates.due_occurrence(
                    birthday.month, birthday.day, zone, birthday.set_at, now
                )
                # Unlike the message, a role for the day is never belated.
                if due == today:
                    ends_at = datetime.combine(today + timedelta(days=1), time(), zone)
                    await self.store.start_day(birthday, today, ends_at)
            except Exception:
                logger.exception(t("terminal.role.start_failed", user=birthday.user_id))

    async def _revoke_if_needed(self, grant: RoleGrant, wanted: bool, now: datetime) -> None:
        guild = self.bot.get_guild(grant.guild_id)
        if guild is None or guild.unavailable:
            return
        role = guild.get_role(grant.role_id)
        if role is None:
            await self.store.forget_role(grant)  # The role was deleted.
            return
        # A role can become dangerous after it was chosen, so check every time.
        if wanted and not role_rules.danger(role):
            return
        try:
            member = await guild.fetch_member(grant.user_id)
        except discord.NotFound:
            await self.store.forget_role(grant)  # Leaving removes roles.
            return

        async with self._lock:
            if self._is_closing():
                return
            if await self.store.is_wanted(grant, now) and not role_rules.danger(role):
                return
            try:
                await member.remove_roles(role, reason=t("audit_log.role_removed"))
            except discord.NotFound:
                pass  # The member or role went away in the meantime.
            await self.store.forget_role(grant)

    async def _grant(self, grant: RoleGrant, now: datetime) -> None:
        guild = self.bot.get_guild(grant.guild_id)
        if guild is None or guild.unavailable:
            return
        role = guild.get_role(grant.role_id)
        if role is None:
            return
        if problem := role_rules.danger(role) or role_rules.cannot_manage(role):
            values = {"role": role.id, "server": guild.id, "problem": problem}
            logger.warning(t("terminal.role.not_given", **values))
            return
        try:
            member = await guild.fetch_member(grant.user_id)
        except discord.NotFound:
            return

        async with self._lock:
            if self._is_closing() or not await self.store.is_wanted(grant, now):
                return
            if role_rules.danger(role):
                return
            if any(existing.id == role.id for existing in member.roles):
                # Either a person gave it, which isn't ours to remove, or we did and
                # crashed before confirming, in which case there's already a record.
                if grant in await self.store.held_roles():
                    await self.store.record_role(grant, confirmed=True)
                return

            await self.store.record_role(grant, confirmed=False)
            try:
                await member.add_roles(role, reason=t("audit_log.role_given"))
            except (discord.Forbidden, discord.NotFound):
                await self.store.forget_role(grant)  # Discord definitely didn't add it.
                raise
            # After any other error it may have been added, so the record stays.
            await self.store.record_role(grant, confirmed=True)
