"""Reports how full the picture storage is."""

import logging

from birthdays.config import Config
from birthdays.store import BirthdayStore

logger = logging.getLogger("discord_bot.storage")


def size(amount: int) -> str:
    return f"{amount / 1024**3:.2f} GB" if amount >= 1024**3 else f"{amount / 1024**2:.2f} MB"


async def report(store: BirthdayStore, config: Config) -> None:
    """Show the total in the terminal, and warn when it's close to the limit."""
    count, used = await store.picture_totals()
    limit = config.picture_limit
    noun = "picture" if count == 1 else "pictures"
    percent = used * 100 // limit
    logger.info(
        "Birthday pictures: %d saved %s, %s of the %s limit (%d%%)",
        count, noun, size(used), size(limit), percent,
    )
    if used >= limit:
        logger.warning(
            "Birthday picture storage is full. New pictures are refused. Remove some, "
            "or raise picture_storage_gb in config.toml and restart the bot."
        )
    elif used >= config.picture_warning:
        logger.warning(
            "Birthday picture storage is %d%% full (%s of %s). When it's full, new pictures "
            "are refused. Raise picture_storage_gb in config.toml to make room.",
            percent, size(used), size(limit),
        )
