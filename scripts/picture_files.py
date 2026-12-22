"""
Where members' pictures live on disk: <pictures folder>/<server id>/<user id>.<type>.

The database says which pictures exist and how big they are. This module only
deals with files, and only ever touches names of that shape, so a stray file that
someone puts in the folder is left alone.
"""

import os
import re
import uuid
from pathlib import Path

from scripts.text import t

EXTENSIONS = ("png", "jpg", "gif", "webp")

_PICTURE = re.compile(rf"\d+\.(?:{'|'.join(EXTENSIONS)})")
_UNFINISHED = re.compile(r"\d+\.[0-9a-f]{32}\.tmp")  # Left behind by a crash.


def path_for(root: Path, guild_id: int, user_id: int, filename: str) -> Path:
    """Where a picture is kept. The name's extension must be a picture type."""
    extension = Path(filename).suffix.lower().removeprefix(".")
    if extension not in EXTENSIONS:
        raise ValueError(t("terminal.storage.bad_name", file=repr(filename)))
    return root / str(int(guild_id)) / f"{int(user_id)}.{extension}"


def write_unfinished(final: Path, data: bytes) -> Path:
    """Write the bytes beside where they will go, under a name nothing else uses."""
    final.parent.mkdir(parents=True, exist_ok=True)
    temp = final.parent / f"{final.stem}.{uuid.uuid4().hex}.tmp"
    temp.write_bytes(data)
    return temp


def finish(temp: Path, final: Path) -> None:
    """Put a finished file in place, replacing any file there in one step."""
    os.replace(temp, final)


def discard(path: Path) -> None:
    path.unlink(missing_ok=True)


def read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def sweep(root: Path, keep: set[Path]) -> tuple[int, int]:
    """
    Delete picture files that nothing refers to, and unfinished ones from a crash.
    Returns how many were deleted, and how many of the wanted files are missing.
    """
    removed = 0
    if root.is_dir():
        for folder in root.iterdir():
            if not (folder.is_dir() and folder.name.isdigit()):
                continue
            for file in folder.iterdir():
                ours = _PICTURE.fullmatch(file.name) or _UNFINISHED.fullmatch(file.name)
                if file.is_file() and ours and file not in keep:
                    file.unlink(missing_ok=True)
                    removed += 1
            try:
                folder.rmdir()  # Only works if it's empty.
            except OSError:
                pass
    return removed, sum(1 for path in keep if not path.is_file())
