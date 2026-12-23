"""HTTP API and static files of the admin panel."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import tempfile
from pathlib import Path
from urllib.parse import unquote

from aiohttp import web

from .backups import SUFFIX, BackupError, BackupStore
from .config import ConfigError, ServerConfig
from .loader import Loader
from .mods import ModError, ModStore, archive_stem
from .security import add_headers, guard
from .settings import Settings
from .supervisor import Busy, Supervisor
from .telnet import ConsoleError, clean_command, quote
from .whitelist import Whitelist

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
    except (ModError, ConfigError, BackupError) as exc:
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


async def run_command(supervisor: Supervisor, command: str, quiet: bool = False) -> list[str]:
    command = clean_command(command)
    if not supervisor.running:
        raise ConsoleError("The game server is not running.")
    if quiet:  # a lookup by the page itself, which nobody wants to read in the log
        return await supervisor.console.run(command)
    supervisor.emit("command", command)
    output = await supervisor.console.run(command)
    for line in output:
        supervisor.emit("console", line)
    return output


@routes.post("/api/command")
async def command(request):
    supervisor: Supervisor = request.app["supervisor"]
    data = await body(request)
    text = clean_command(text_field(data, "command"))
    if text.split()[0].lower() == "shutdown":
        # Through the supervisor, so that it is not mistaken for a crash and restarted.
        supervisor.request("stop")
        return web.json_response({"output": ["Stopping the server."]})
    return web.json_response({"output": await run_command(supervisor, text, data.get("quiet") is True)})


# ---- players ------------------------------------------------------------------------------------


@routes.get("/api/players")
async def players(request):
    lists = request.app["config"].access_lists()
    # Only a running game tells where its file is, because overhauls can move it.
    running = request.app["supervisor"].state == "running"
    lists["whitelist"] = await request.app["whitelist"].describe() if running else None
    return web.json_response({"players": await request.app["supervisor"].players(), **lists})


@routes.post("/api/whitelist/{action:add|remove|on|off}")
async def change_whitelist(request):
    whitelist: Whitelist = request.app["whitelist"]
    data = await body(request)
    if request.app["supervisor"].state != "running":
        raise ConsoleError("The game server is not running.")
    action = request.match_info["action"]
    if action == "add":
        message = await whitelist.add(text_field(data, "player"), text_field(data, "name", ""))
    elif action == "remove":
        message = await whitelist.remove(text_field(data, "player"))
    else:
        message = await (whitelist.turn_on() if action == "on" else whitelist.turn_off())
    return web.json_response({"message": message})


@routes.post("/api/players/{action:kick|ban|unban|admin|unadmin}")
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
    elif action in ("unban", "unadmin"):
        line = f"{'ban' if action == 'unban' else 'admin'} remove {player}"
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
    if request.app["supervisor"].state == "restoring":
        raise Busy("A backup is being restored. Try again when it has finished.")
    request.app["config"].save(values)
    return web.json_response({"ok": True})


@routes.post("/api/config/extra/{action:add|remove}")
async def change_extra(request):
    data = await body(request)
    config: ServerConfig = request.app["config"]
    if request.app["supervisor"].state == "restoring":
        raise Busy("A backup is being restored. Try again when it has finished.")
    if request.match_info["action"] == "remove":
        config.remove_extra(text_field(data, "name"))
        return web.json_response({"ok": True})
    return web.json_response({"added": config.add_extras(text_field(data, "text"))})


# ---- mods ---------------------------------------------------------------------------------------


@routes.get("/api/mods")
async def list_mods(request):
    config: ServerConfig = request.app["config"]
    mods = await asyncio.to_thread(request.app["mods"].list)
    return web.json_response(
        {
            "mods": mods,
            "loader": {"installed": request.app["loader"].installed, "active": request.app["loader"].active},
            "eac_enabled": config.value("EACEnabled").lower() == "true",
            "max_upload": request.app["settings"].max_upload,
        }
    )


def upload_name(request) -> str:
    return unquote(request.headers.get("X-Filename", "")).replace("\\", "/").rsplit("/", 1)[-1]


@contextlib.asynccontextmanager
async def received(request, limit: int):
    """Stream the raw request body to a temporary file, which is gone afterwards."""
    too_large = f"The file is too large. The limit is {limit // 1024**2} MB."
    if (request.content_length or 0) > limit:
        raise web.HTTPBadRequest(text=too_large)
    handle, name = tempfile.mkstemp(prefix="upload-", dir=request.app["settings"].tmp_dir)
    path, size = Path(name), 0
    try:
        with os.fdopen(handle, "wb") as out:
            async for chunk in request.content.iter_chunked(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise web.HTTPBadRequest(text=too_large)
                await asyncio.to_thread(out.write, chunk)
        if not size:
            raise web.HTTPBadRequest(text="The file is empty.")
        yield path
    finally:
        path.unlink(missing_ok=True)


@routes.post("/api/mods")
async def upload_mod(request):
    """The archive is the raw request body; its name is in X-Filename."""
    filename = upload_name(request)
    if archive_stem(filename) is None:
        return fail("Unsupported file type. Upload a zip, 7z, rar or tar archive.")
    async with received(request, request.app["settings"].max_upload) as path:
        result = await request.app["mods"].install(path, filename)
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


@routes.post("/api/loader/{action:enable|disable|delete}")
async def change_loader(request):
    loader: Loader = request.app["loader"]
    action = request.match_info["action"]
    async with request.app["mods"].lock:
        if not loader.installed:
            return fail("The mod loader is not installed.")
        if action == "delete":
            await asyncio.to_thread(loader.delete)
        else:
            loader.set_enabled(action == "enable")
    request.app["supervisor"].emit("panel", f"BepInEx mod loader: {action}d")
    return web.json_response({"ok": True})


def save_names(request) -> list[str]:
    return [f"{save.parent.name}/{save.name}" for save in request.app["config"].saves()]


@routes.get("/api/world/saves")
async def list_saves(request):
    return web.json_response({"saves": save_names(request)})


@routes.post("/api/world/wipe")
async def wipe_world(request):
    data = await body(request)
    if data.get("confirm") != "DELETE":
        return fail("Type DELETE to confirm that the world should be wiped.")
    saves = save_names(request)
    if not saves:
        return fail("There is no saved world to wipe.")
    if data.get("saves") != saves:
        return fail("The world to wipe has changed in the meantime. Look at it again before you confirm.")
    request.app["supervisor"].request("wipe", data.get("backup") is not False)
    return web.json_response({"ok": True}, status=202)


# ---- backups ------------------------------------------------------------------------------------


@routes.get("/api/backups")
async def list_backups(request):
    return web.json_response({"backups": await asyncio.to_thread(request.app["backups"].list)})


@routes.post("/api/backups")
async def create_backup(request):
    request.app["supervisor"].request("backup")
    return web.json_response({"ok": True}, status=202)


@routes.post("/api/backups/import")
async def import_backup(request):
    filename = upload_name(request)
    if not filename.endswith(SUFFIX):
        return fail(f"Choose a {SUFFIX} file that was made on this page.")
    settings: Settings = request.app["settings"]
    room = max(0, shutil.disk_usage(settings.data_dir).free - 1024**3)
    async with received(request, room) as path:
        name = await asyncio.to_thread(request.app["backups"].add, path, filename)
    request.app["supervisor"].emit("panel", f"Backup imported: {name}")
    return web.json_response({"file": name})


@routes.get("/api/backups/{name}")
async def download_backup(request):
    path = request.app["backups"].find(request.match_info["name"])
    disposition = f'attachment; filename="{path.name}"'
    return web.FileResponse(path, headers={"Content-Disposition": disposition, "Content-Type": "application/gzip"})


@routes.post("/api/backups/{action:restore|delete}")
async def change_backup(request):
    name = text_field(await body(request), "file")
    backups: BackupStore = request.app["backups"]
    backups.find(name)
    if request.match_info["action"] == "restore":
        request.app["supervisor"].request("restore", name)
        return web.json_response({"ok": True}, status=202)
    if request.app["supervisor"].state == "restoring":
        raise Busy("A backup is being restored. Try again when it has finished.")
    backups.delete(name)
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
    app["loader"] = Loader(settings)
    app["config"] = ServerConfig(settings, app["loader"])
    app["mods"] = ModStore(settings, app["loader"])
    app["backups"] = BackupStore(settings)
    app["supervisor"] = Supervisor(settings, app["config"], app["mods"], app["backups"], app["loader"])
    app["whitelist"] = Whitelist(app["config"], lambda line: run_command(app["supervisor"], line))
    app["streams"] = set()
    app["mods"].clear_tmp()
    app.add_routes(routes)
    app.router.add_static("/static/", STATIC)
    app.on_response_prepare.append(add_headers)
    if boot:
        app.on_startup.append(_on_startup)
    app.on_shutdown.append(_on_shutdown)
    return app
