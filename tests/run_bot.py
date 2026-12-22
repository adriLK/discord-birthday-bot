"""Runs the real bot against the fake Discord. Started by test_end_to_end.py."""

import os
import signal
import socket
import sys
import threading
from pathlib import Path

import discord
import yarl

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts import text  # noqa: E402

text.load(Path(__file__).with_name("wording.toml"))  # As in conftest.py.

import bot  # noqa: E402

address, database = sys.argv[1:]
discord.http.Route.BASE = f"http://{address}/api/v10"
discord.gateway.DiscordWebSocket.DEFAULT_GATEWAY = yarl.URL(f"ws://{address}/gateway")

_getaddrinfo = socket.getaddrinfo


def local_only(host, *args, **kwargs):
    if host not in (None, "127.0.0.1", "localhost", b"127.0.0.1"):
        raise OSError(f"Tests can't use the internet: {host!r}")
    return _getaddrinfo(host, *args, **kwargs)


socket.getaddrinfo = local_only

if os.name == "nt":
    import ctypes

    # A process can inherit "ignore Ctrl+C" from whatever launched it.
    ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)


def stop_when_told() -> None:
    os.read(0, 16)  # Returns when the test writes, or when the test process dies.
    deadline = threading.Timer(20, os._exit, (99,))
    deadline.daemon = True
    deadline.start()
    if os.name == "nt":
        # Only reaches this process, which was given a hidden console of its own.
        ctypes.windll.kernel32.GenerateConsoleCtrlEvent(0, 0)
    else:
        os.kill(os.getpid(), signal.SIGINT)


threading.Thread(target=stop_when_told, daemon=True).start()

# main() is never called, so the real .env and token are never loaded.
packs_folder = Path(database).parent / "packs"  # Never the real packs.
bot.DiscordBot(Path(database), packs_path=packs_folder).run("fake-token", root_logger=True)
