"""HTTP API and static files of the admin panel."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import unquote

from aiohttp import web

from .config import ConfigError, ServerConfig
from .mods import ModError, ModStore, archive_stem
from .security import add_headers, guard
from .settings import Settings
from .supervisor import Busy, Supervisor
from .telnet import ConsoleError, clean_command, quote

STATIC = Path(__file__).parent / "static"
PLAYER_ID = re.compile(r"(?:\d{1,10}|[A-Za-z]{2,10}_[A-Za-z0-9]{1,64})")
DURATIONS = {"minutes", "hours", "days", "weeks", "months", "years"}

routes = web.RouteTableDef()


def fail(message: str, status: int = 400) -> web.Response:
    return web.json_response({"error": message}, status=status)


@web.middleware
async def errors(request: web.Request, handler):
    try:
        return await handler(request)
    except (ModError, ConfigError) as exc:
        return fail(str(exc))
    except ConsoleError as exc:
        return fail(str(exc), 409)
    except Busy as exc:
        return fail(str(exc), 409)
    except web.HTTPException as exc:
        if request.path.startswith("/api/") and exc.status >= 400:
            return fail((exc.text or exc.reason).strip(), exc.status)
        raise
    except (asyncio.CancelledError, ConnectionResetError):
        raise
    except Exception:
        logging.getLogger("panel").exception("%s %s failed", request.method, request.path)
        return fail("Something went wrong in the panel. The container log has the details.", 500)


async def body(request: web.Request) -> dict:
    try:
        data = await request.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise web.HTTPBadRequest(text="Expected a JSON object.")
    return data


def text_field(data: dict, key: str, default: str | None = None) -> str:
    value = data.get(key, default)
    if not isinstance(value, str):
        raise web.HTTPBadRequest(text=f"{key} must be text.")
    return value


@routes.get("/")
async def index(_request):
    return web.FileResponse(STATIC / "index.html")


@routes.get("/healthz")
async def health(_request):
    return web.json_response({"ok": True})


@routes.get("/api/status")
async def status(request):
    return web.json_response(request.app["supervisor"].status())


@routes.post("/api/server/{action:start|stop|restart|update}")
async def server_action(request):
    request.app["supervisor"].request(request.match_info["action"])
    return web.json_response({"ok": True}, status=202)


# ---- console ------------------------------------------------------------------------------------


@routes.get("/api/log")
async def log_stream(request):
    """Server-sent events: the recent log first, then new lines as they come."""
    supervisor: Supervisor = request.app["supervisor"]
    try:
        last = int(request.headers.get("Last-Event-ID", 0))
    except ValueError:
        last = 0
    response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
    await response.prepare(request)
    queue: asyncio.Queue = asyncio.Queue(maxsize=2000)
    # No await between the copy and the subscription, so no line is lost or repeated.
    backlog = list(supervisor.lines)
    supervisor.subscribers.add(queue)
    if backlog and last > backlog[-1]["id"]:
        last = 0  # the panel restarted and numbering began again
    request.app["streams"].add(asyncio.current_task())
    try:
        items = [item for item in backlog if item["id"] > last]
        while True:
            if items:
                chunk = "".join(f"id: {i['id']}\ndata: {json.dumps(i)}\n\n" for i in items)
                await response.write(chunk.encode())
            if queue not in supervisor.subscribers:
                break
            try:
                items = [await asyncio.wait_for(queue.get(), 20)]
                while not queue.empty():
                    items.append(queue.get_nowait())
            except asyncio.TimeoutError:
                items = []
                await response.write(b": keep-alive\n\n")
    except ConnectionResetError:
        pass
    finally:
        supervisor.subscribers.discard(queue)
        request.app["streams"].discard(asyncio.current_task())
    return response


async def run_command(supervisor: Supervisor, command: str) -> list[str]:
    command = clean_command(command)
    if not supervisor.running:
        raise ConsoleError("The game server is not running.")
    supervisor.emit("command", command)
    output = await supervisor.console.run(command)
    for line in output:
        supervisor.emit("console", line)
    return output


@routes.post("/api/command")
async def command(request):
    supervisor: Supervisor = request.app["supervisor"]
    text = clean_command(text_field(await body(request), "command"))
    if text.split()[0].lower() == "shutdown":
        # Through the supervisor, so that it is not mistaken for a crash and restarted.
        supervisor.request("stop")
        return web.json_response({"output": ["Stopping the server."]})
    return web.json_response({"output": await run_command(supervisor, text)})


# ---- players ------------------------------------------------------------------------------------


@routes.get("/api/players")
async def players(request):
    return web.json_response(
        {"players": await request.app["supervisor"].players(), **request.app["config"].access_lists()}
    )


@routes.post("/api/players/{action:kick|ban|unban|admin|unadmin|whitelist|unwhitelist}")
async def player_action(request):
    data = await body(request)
    player = text_field(data, "player")
    if not PLAYER_ID.fullmatch(player):
        return fail("That is not a valid player id.")
    action = request.match_info["action"]
    reason = quote(text_field(data, "reason", "") or "No reason given")
    if action == "kick":
        line = f"kick {player} {reason}"
    elif action == "ban":
        amount, unit = data.get("amount", 1), data.get("unit", "days")
        if type(amount) is not int or not 1 <= amount <= 1000 or unit not in DURATIONS:
            return fail("That is not a valid ban duration.")
        line = f"ban add {player} {amount} {unit} {reason}"
    elif action in ("unban", "unadmin", "whitelist", "unwhitelist"):
        line = {
            "unban": "ban remove",
            "unadmin": "admin remove",
            "whitelist": "whitelist add",
            "unwhitelist": "whitelist remove",
        }[action] + f" {player}"
    else:
        level = data.get("level", 0)
        if type(level) is not int or not 0 <= level <= 1000:
            return fail("The permission level must be between 0 and 1000.")
        line = f"admin add {player} {level}"
    return web.json_response({"output": await run_command(request.app["supervisor"], line)})


# ---- configuration ------------------------------------------------------------------------------


@routes.get("/api/config")
async def get_config(request):
    return web.json_response(request.app["config"].describe())


@routes.put("/api/config")
async def put_config(request):
    values = (await body(request)).get("values")
    if not isinstance(values, dict):
        return fail("values must be an object.")
    request.app["config"].save(values)
    return web.json_response({"ok": True})


# ---- mods ---------------------------------------------------------------------------------------


@routes.get("/api/mods")
async def list_mods(request):
    config: ServerConfig = request.app["config"]
    mods = await asyncio.to_thread(request.app["mods"].list)
    return web.json_response(
        {
            "mods": mods,
            "eac_enabled": config.value("EACEnabled").lower() == "true",
            "max_upload": request.app["settings"].max_upload,
        }
    )


@routes.post("/api/mods")
async def upload_mod(request):
    """The archive is the raw request body, streamed to disk; its name is in X-Filename."""
    settings: Settings = request.app["settings"]
    filename = unquote(request.headers.get("X-Filename", "")).replace("\\", "/").rsplit("/", 1)[-1]
    if archive_stem(filename) is None:
        return fail("Unsupported file type. Upload a zip, 7z, rar or tar archive.")
    too_large = f"The file is larger than the {settings.max_upload // 1024**2} MB limit."
    if (request.content_length or 0) > settings.max_upload:
        return fail(too_large, 413)
    handle, name = tempfile.mkstemp(prefix="upload-", dir=settings.tmp_dir)
    path, size = Path(name), 0
    try:
        with os.fdopen(handle, "wb") as out:
            async for chunk in request.content.iter_chunked(1024 * 1024):
                size += len(chunk)
                if size > settings.max_upload:
                    return fail(too_large, 413)
                await asyncio.to_thread(out.write, chunk)
        if not size:
            return fail("The file is empty.")
        result = await request.app["mods"].install(path, filename)
    finally:
        path.unlink(missing_ok=True)
    changed = ", ".join(result["installed"] + result["updated"])
    request.app["supervisor"].emit("panel", f"Installed from {filename!r}: {changed or 'nothing'}")
    return web.json_response(result)


@routes.post("/api/mods/{action:enable|disable|delete}")
async def change_mod(request):
    folder = text_field(await body(request), "folder")
    action = request.match_info["action"]
    mods: ModStore = request.app["mods"]
    if action == "delete":
        await mods.delete(folder)
    else:
        await mods.set_enabled(folder, action == "enable")
    request.app["supervisor"].emit("panel", f"Mod {folder!r}: {action}d")
    return web.json_response({"ok": True})


# ---- application --------------------------------------------------------------------------------


async def _on_startup(app: web.Application) -> None:
    app["supervisor"].request("boot")


async def _on_shutdown(app: web.Application) -> None:
    await app["supervisor"].shutdown()
    for task in list(app["streams"]):
        task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await asyncio.gather(*app["streams"], return_exceptions=True)


def create_app(settings: Settings, boot: bool = True) -> web.Application:
    settings.make_dirs()
    app = web.Application(middlewares=[guard, errors], client_max_size=1024 * 1024)
    app["settings"] = settings
    app["config"] = ServerConfig(settings)
    app["mods"] = ModStore(settings)
    app["supervisor"] = Supervisor(settings, app["config"], app["mods"])
    app["streams"] = set()
    app["mods"].clear_tmp()
    app.add_routes(routes)
    app.router.add_static("/static/", STATIC)
    app.on_response_prepare.append(add_headers)
    if boot:
        app.on_startup.append(_on_startup)
    app.on_shutdown.append(_on_shutdown)
    return app
