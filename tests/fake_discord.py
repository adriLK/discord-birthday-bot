"""Just enough of Discord's API and gateway to run the bot without a token."""

import asyncio
import json
import time

from aiohttp import web

APP, OWNER, OTHER = "1001", "2002", "3003"
GUILD, CHANNEL, PRIVATE = "4004", "5005", "6006"
BOT_ROLE, PARTY, ADMIN_ROLE = "7001", "7002", "7003"
JOINED = "2026-01-01T00:00:00+00:00"
ALL_PERMISSIONS = (1 << 50) - 1
MEMBER_PERMISSIONS = 1024 | 2048  # View Channel and Send Messages.


def user(user_id: str, bot: bool = False) -> dict:
    return {
        "id": user_id,
        "username": f"user{user_id}",
        "discriminator": "0",
        "global_name": None,
        "avatar": None,
        "bot": bot,
    }


def member(user_id: str, roles=()) -> dict:
    allowed = ALL_PERMISSIONS if user_id == OWNER else MEMBER_PERMISSIONS
    return {
        "user": user(user_id, user_id == APP),
        "roles": sorted(roles),
        "joined_at": JOINED,
        "deaf": False,
        "mute": False,
        "flags": 0,
        "permissions": str(allowed),
    }


def channel(channel_id: str) -> dict:
    hidden = {"id": GUILD, "type": 0, "allow": "0", "deny": "1024"}
    return {
        "id": channel_id,
        "guild_id": GUILD,
        "type": 0,
        "name": f"channel{channel_id}",
        "position": 0,
        "parent_id": None,
        "nsfw": False,
        "permission_overwrites": [hidden] if channel_id == PRIVATE else [],
    }


def role(role_id, name, permissions, position, managed=False) -> dict:
    return {
        "id": role_id,
        "name": name,
        "permissions": str(permissions),
        "position": position,
        "color": 0,
        "colors": {"primary_color": 0},
        "hoist": False,
        "managed": managed,
        "mentionable": False,
        "flags": 0,
    }


def guild_data() -> dict:
    return {
        "id": GUILD,
        "name": "テスト 🎂",
        "owner_id": OWNER,
        "icon": None,
        "member_count": 3,
        "roles": [
            role(GUILD, "@everyone", MEMBER_PERMISSIONS, 0),
            role(BOT_ROLE, "bot", (1 << 28) | (1 << 15) | (1 << 14), 10, managed=True),
            role(PARTY, "party", 0, 2),
            role(ADMIN_ROLE, "admin", 8, 3),
        ],
        "channels": [channel(CHANNEL), channel(PRIVATE)],
        "members": [member(APP, [BOT_ROLE])],
        "emojis": [],
        "stickers": [],
        "threads": [],
        "voice_states": [],
        "presences": [],
        "features": [],
        "large": False,
        "unavailable": False,
        "joined_at": JOINED,
    }


def json_response(body, status: int = 200) -> web.Response:
    # discord.py only parses the body if the content type is exactly this.
    return web.Response(
        status=status,
        body=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )


class FakeDiscord:
    def __init__(self) -> None:
        self.members = {APP, OWNER, OTHER}
        self.commands: list[dict] = []
        self.posts: list[dict] = []
        self.files: dict[str, bytes] = {}  # Served for downloads, by name.
        self.uploads: list[dict[str, bytes]] = []  # Files sent along with each post.
        self.roles: dict[str, set[str]] = {}
        self.intents: int | None = None
        self.send_started = asyncio.Event()
        self.send_delay = 0.0
        self._replies: dict[str, asyncio.Future] = {}
        self._deferred_flags: dict[str, int] = {}
        self.followups: list[dict] = []
        self._sequence = self._last_id = 0
        self._socket: web.WebSocketResponse | None = None

    async def start(self) -> None:
        app = web.Application()
        app.router.add_get("/gateway", self._gateway)
        app.router.add_get("/gateway/", self._gateway)
        app.router.add_route("*", "/api/v10/{path:.*}", self._api)
        app.router.add_get("/files/{name}", self._file)
        self._runner = web.AppRunner(app, shutdown_timeout=1)
        await self._runner.setup()
        await web.TCPSite(self._runner, "127.0.0.1", 0).start()
        self.address = f"127.0.0.1:{self._runner.addresses[0][1]}"

    async def stop(self) -> None:
        await self._runner.cleanup()

    def new_id(self) -> str:
        # IDs must encode the current time, or interactions count as expired.
        stamp = (int(time.time() * 1000) - 1420070400000) << 22
        self._last_id = max(stamp, self._last_id + 1)
        return str(self._last_id)

    def _message(self, channel_id: str, body: dict) -> dict:
        return {
            "id": self.new_id(),
            "channel_id": channel_id,
            "author": user(APP, True),
            "content": body.get("content", ""),
            "timestamp": JOINED,
            "edited_timestamp": None,
            "tts": False,
            "mention_everyone": False,
            "mentions": [],
            "mention_roles": [],
            "attachments": [],
            "embeds": [],
            "components": [],
            "pinned": False,
            "type": 0,
            "flags": 0,
        }

    async def _file(self, request: web.Request) -> web.Response:
        name = request.match_info["name"]
        if name not in self.files:
            return web.Response(status=404)
        return web.Response(body=self.files[name])

    async def _api(self, request: web.Request) -> web.Response:
        path = request.match_info["path"].split("/")
        files: dict[str, bytes] = {}
        if request.content_type.startswith("multipart/"):
            body = {}
            async for part in await request.multipart():
                data = await part.read()
                if part.name == "payload_json":
                    body = json.loads(data)
                else:
                    files[part.filename] = bytes(data)
        else:
            body = await request.json() if request.can_read_body else {}

        match request.method, path:
            case "GET", ["users", "@me"]:
                return json_response(user(APP, True))
            case "GET", ["oauth2", "applications", "@me"]:
                info = {
                    "id": APP,
                    "name": "testbot",
                    "icon": None,
                    "description": "",
                    "summary": "",
                    "bot_public": True,
                    "bot_require_code_grant": False,
                    "owner": user(OWNER),
                    "verify_key": "0",
                    "flags": 0,
                    "rpc_origins": [],
                }
                return json_response(info)
            case "PUT", ["applications", _, "commands"]:
                self.commands = body
                extra = {"application_id": APP, "version": "1"}
                return json_response([c | extra | {"id": self.new_id()} for c in body])
            case "GET", ["guilds", _, "members", user_id]:
                if user_id in self.members:
                    return json_response(member(user_id, self.roles.get(user_id, ())))
                return json_response({"code": 10007, "message": "Unknown Member"}, 404)
            case "PUT", ["guilds", _, "members", user_id, "roles", role_id]:
                self.roles.setdefault(user_id, set()).add(role_id)
                return web.Response(status=204)
            case "DELETE", ["guilds", _, "members", user_id, "roles", role_id]:
                self.roles.setdefault(user_id, set()).discard(role_id)
                return web.Response(status=204)
            case "POST", ["channels", channel_id, "messages"]:
                self.send_started.set()
                await asyncio.sleep(self.send_delay)
                self.posts.append(body | {"channel_id": channel_id})
                self.uploads.append(files)
                return json_response(self._message(channel_id, body))
            case "POST", ["interactions", interaction_id, token, "callback"]:
                if body["type"] == 5:  # Deferred: the real reply comes by webhook.
                    later = self._replies[token] = asyncio.get_running_loop().create_future()
                    self._replies.pop(interaction_id).set_result(later)
                    self._deferred_flags[token] = (body.get("data") or {}).get("flags", 0)
                else:
                    self._replies.pop(interaction_id).set_result(body)
                result = {
                    "interaction": {"id": interaction_id, "type": 2},
                    "resource": {"type": body["type"]},
                }
                if body["type"] == 4:
                    result["resource"]["message"] = self._message(CHANNEL, body["data"])
                return json_response(result)
            case "POST", ["webhooks", _, token] if token not in self._replies:
                # A second message after the reply.
                self.followups.append(body)
                return json_response(self._message(CHANNEL, body))
            case "POST", ["webhooks", _, token]:
                # Whether a deferred reply is private is decided when it's deferred.
                data = body | {"flags": self._deferred_flags.pop(token)}
                self._replies.pop(token).set_result({"type": 4, "data": data})
                return json_response(self._message(CHANNEL, body))
        return json_response({"message": f"Fake has no route for {path}"}, 500)

    async def _gateway(self, request: web.Request) -> web.WebSocketResponse:
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        self._socket = socket
        await socket.send_json({"op": 10, "d": {"heartbeat_interval": 1000}})
        async for message in socket:
            if message.type not in (web.WSMsgType.TEXT, web.WSMsgType.BINARY):
                break
            payload = json.loads(message.data)
            if payload["op"] == 1:
                await socket.send_json({"op": 11})
            elif payload["op"] == 2:
                self.intents = payload["d"]["intents"]
                await self._send_startup_events()
        return socket

    async def _dispatch(self, event: str, data: dict) -> None:
        self._sequence += 1
        await self._socket.send_json({"op": 0, "t": event, "s": self._sequence, "d": data})

    async def _send_startup_events(self) -> None:
        ready = {
            "v": 10,
            "user": user(APP, True),
            "session_id": "fake",
            "resume_gateway_url": f"ws://{self.address}/gateway",
            "guilds": [{"id": GUILD, "unavailable": True}],
            "application": {"id": APP, "flags": 0},
            "private_channels": [],
        }
        await self._dispatch("READY", ready)
        await self._dispatch("GUILD_CREATE", guild_data())

    async def interact(self, data: dict, user_id: str, kind: int = 2) -> dict:
        interaction_id = self.new_id()
        reply = asyncio.get_running_loop().create_future()
        self._replies[interaction_id] = reply
        event = {
            "id": interaction_id,
            "application_id": APP,
            "type": kind,
            "token": f"token{interaction_id}",
            "version": 1,
            "guild_id": GUILD,
            "guild": {"id": GUILD, "locale": "en-US", "features": []},
            "channel_id": CHANNEL,
            "channel": channel(CHANNEL) | {"permissions": str(MEMBER_PERMISSIONS)},
            "member": member(user_id),
            "app_permissions": str(MEMBER_PERMISSIONS),
            "locale": "en-US",
            "attachment_size_limit": 10485760,
            "entitlements": [],
            "authorizing_integration_owners": {"0": GUILD},
            "context": 0,
            "data": {"id": self.new_id(), "type": 1} | data,
        }
        await self._dispatch("INTERACTION_CREATE", event)
        first = await asyncio.wait_for(reply, 3)  # Discord's own deadline.
        if isinstance(first, asyncio.Future):  # Deferred, so Discord allows much longer.
            return await asyncio.wait_for(first, 30)
        return first
