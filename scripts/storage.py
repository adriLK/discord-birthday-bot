"""Reports how full the picture storage is."""

import logging

from scripts.config import Config
from scripts.store import BirthdayStore
from scripts.text import t

logger = logging.getLogger("discord_bot.storage")


def size(amount: int) -> str:
    if amount >= 1024**3:
        return t("terminal.storage.gb", amount=f"{amount / 1024**3:.2f}")
    return t("terminal.storage.mb", amount=f"{amount / 1024**2:.2f}")


async def report(store: BirthdayStore, config: Config) -> None:
    """Show the total in the terminal, and warn when it's close to the limit."""
    count, used = await store.picture_totals()
    limit = config.picture_limit
    noun = t("terminal.storage.one_picture" if count == 1 else "terminal.storage.many_pictures")
    percent = used * 100 // limit
    logger.info(
        t(
            "terminal.storage.report",
            count=count,
            noun=noun,
            used=size(used),
            limit=size(limit),
            percent=percent,
        )
    )
    if used >= limit:
        logger.warning(t("terminal.storage.full"))
    elif used >= config.picture_warning:
        values = {"percent": percent, "used": size(used), "limit": size(limit)}
        logger.warning(t("terminal.storage.nearly_full", **values))
