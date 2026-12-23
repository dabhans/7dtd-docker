"""Runs SteamCMD and the game server, and keeps track of their state and output."""

from __future__ import annotations

import asyncio
import collections
import contextlib
import json
import logging
import os
import re
import shutil
import signal
import tempfile
import time
from pathlib import Path

from .backups import BackupError, BackupStore
from .config import ConfigError, ServerConfig
from .loader import Loader
from .mods import ModStore
from .settings import APP_ID, Settings
from .telnet import Console, ConsoleError, parse_players

log = logging.getLogger("panel")

READY = re.compile(r"StartGame done|GameServer\.LogOn successful")
# The game lets nobody in until its session is registered with Epic Online Services, and never retries.
NOT_REGISTERED = re.compile(r"\[EOS\] Failed registering session on backend: (\w+)")
ADMIN_FILE = re.compile(r"Loading permissions file at '(.+)'")
VERSION = re.compile(r"INF Version: (.+?) Compatibility Version")
POLL_ECHO = re.compile(r"Executing command 'lp' by Telnet")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# The dedicated server has no graphics and says so for every single shader.
NOISE = re.compile(r"^(?:ERROR|WARNING): Shader ")

LOG_LINES = 3000
CRASH_WINDOW = 1800
MAX_CRASHES = 3


class Busy(Exception):
    """Another operation is in progress."""


class OperationError(Exception):
    """An expected failure whose message says it all."""


class Supervisor:
    def __init__(self, settings: Settings, config: ServerConfig, mods: ModStore, backups: BackupStore, loader: Loader):
        self.settings = settings
        self.config = config
        self.mods = mods
        self.backups = backups
        self.loader = loader
        self.console = Console(settings.telnet_port)
        self.state = "stopped"
        self.message = ""
        self.version = ""
        self.started_at: float | None = None
        self.proc: asyncio.subprocess.Process | None = None
        self.lines: collections.deque = collections.deque(maxlen=LOG_LINES)
        self.subscribers: set[asyncio.Queue] = set()
        self._seq = 0
        self.finished = 0  # operations so far, which tells the page when to reload its lists
        self._op: asyncio.Task | None = None
        self._watch: asyncio.Task | None = None
        self._stopping = False
        self._closing = False
        self._closed_door = ""
        self._crashes: list[float] = []
        self._loaded: str | None = None
        self._polled_at = 0.0
        self._players: list[dict] = []
        self._cpu_sample: tuple[float, float] | None = None

    # ---- output -----------------------------------------------------------------------------

    def emit(self, source: str, text: str) -> None:
        text = text.rstrip()[:4000]
        if not text:
            return
        if source != "console":
            print(f"[{source}] {text}", flush=True)
        self._seq += 1
        item = {"id": self._seq, "source": source, "text": text}
        self.lines.append(item)
        for queue in list(self.subscribers):
            if queue.full():
                self.subscribers.discard(queue)  # a stalled browser reconnects and catches up
            else:
                queue.put_nowait(item)

    async def _pump(self, stream: asyncio.StreamReader, source: str, on_line=None) -> None:
        while True:
            try:
                raw = await stream.readline()
            except ValueError:
                continue  # over-long line, already dropped by the reader
            if not raw:
                return
            text = ANSI.sub("", raw.decode("utf-8", "replace")).strip("\r\n\0")
            if on_line is None or on_line(text) is not False:
                self.emit(source, text)

    # ---- operations -------------------------------------------------------------------------

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    @property
    def busy(self) -> bool:
        return self._op is not None and not self._op.done()

    def request(self, action: str, *args) -> None:
        """Begin an operation in the background. Only one may run at a time."""
        if self.busy:
            raise Busy(f"The server is busy ({self.state}). Try again when it has finished.")
        self._crashes.clear()
        self._op = asyncio.create_task(self._guarded(action, *args))

    async def _guarded(self, action: str, *args) -> None:
        try:
            await getattr(self, f"_do_{action}")(*args)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if not isinstance(exc, (OperationError, BackupError, ConfigError)):
                log.exception("%s failed", action)
            self.emit("panel", f"{action} failed: {exc}")
            self.message = str(exc)
            if not self.running:
                self.state = "error"
        finally:
            self.finished += 1

    async def _do_boot(self) -> None:
        if self.settings.update_on_start or not self.installed:
            try:
                await self._update()
            except Exception as exc:
                # Steam being down must not keep an installed server offline.
                if not self.installed:
                    raise
                self.emit("panel", f"Update failed, starting the installed version instead: {exc}")
        if self.settings.auto_start:
            await self._start()
        else:
            self.state = "stopped"

    async def _do_start(self) -> None:
        if not self.running:
            await self._start()

    async def _do_stop(self) -> None:
        await self._stop()

    async def _do_restart(self) -> None:
        await self._stop()
        await self._start()

    async def _do_update(self) -> None:
        async with self._offline("updating"):
            await self._update()

    async def _do_backup(self) -> None:
        async with self._offline("backing up"), self.mods.lock:
            await self._pack_backup()

    async def _do_wipe(self, with_backup: bool) -> None:
        """Delete the progress in the current world. Settings, mods, admins and bans stay."""
        async with self._offline("wiping"), self.mods.lock:
            if with_backup:
                await self._pack_backup()  # raises if it fails, and then nothing is wiped
            saves = self.config.saves()
            trash = Path(tempfile.mkdtemp(prefix="trash-", dir=self.settings.tmp_dir))
            for number, save in enumerate(saves):
                save.rename(trash / str(number))
            self.message = "Deleting the world"
            await asyncio.to_thread(shutil.rmtree, trash, True)
            self.emit("panel", f"World wiped: {', '.join(f'{s.parent.name}/{s.name}' for s in saves) or 'nothing'}")

    async def _pack_backup(self) -> None:
        settings = {s["name"]: s["value"] for s in self.config.describe()["settings"]}
        info = {
            "server_name": settings.get("ServerName", ""),
            "world": settings.get("GameWorld", ""),
            "game_version": self.version,
        }
        name = await asyncio.to_thread(self.backups.create, info, self._progress("Packing the backup"))
        self.emit("panel", f"Backup created: {name}")

    async def _do_restore(self, name: str) -> None:
        async with self._offline("restoring"), self.mods.lock:
            await asyncio.to_thread(self.backups.restore, name, self._progress("Unpacking the backup"))
            self.emit("panel", f"Backup restored: {name}")

    def _progress(self, text: str):
        def report(fraction: float) -> None:
            self.message = f"{text}, {fraction:.0%}"

        return report

    @contextlib.asynccontextmanager
    async def _offline(self, state: str):
        """Stop the game for a while, and start it again afterwards if it was running."""
        was_running = self.running
        await self._stop()
        self.state, self.message = state, ""
        try:
            yield
        finally:
            if was_running and self.installed and not self._closing:
                await self._start()
            elif self.state == state:
                self.state, self.message = "stopped", ""

    async def shutdown(self) -> None:
        """Container stop: end whatever is going on, then save and stop the game."""
        self._closing = True
        self.backups.cancelled.set()
        if self.busy:
            self._op.cancel()
            await asyncio.gather(self._op, return_exceptions=True)
        await self._stop()

    # ---- SteamCMD ---------------------------------------------------------------------------

    @property
    def installed(self) -> bool:
        return self.settings.game_command is not None or (
            (self.settings.game_dir / "7DaysToDieServer.x86_64").is_file()
            and (self.settings.game_dir / "serverconfig.xml").is_file()
        )

    @property
    def build_id(self) -> str:
        try:
            text = (self.settings.game_dir / "steamapps" / f"appmanifest_{APP_ID}.acf").read_text("utf-8")
        except OSError:
            return ""
        match = re.search(r'"buildid"\s+"(\d+)"', text)
        return match[1] if match else ""

    def _environment(self, **extra: str) -> dict[str, str]:
        # A short, explicit environment: the game and its mods have no business with the rest.
        base = {"HOME": str(self.settings.home_dir), "LANG": "C.UTF-8", "TERM": "dumb"}
        for key in ("PATH", "TZ", "SYSTEMROOT", "SYSTEMDRIVE", "PROGRAMDATA"):  # the last three: Windows
            if key in os.environ:
                base[key] = os.environ[key]
        return base | extra

    def _steamcmd(self) -> list[str]:
        if self.settings.steamcmd_command:
            return self.settings.steamcmd_command
        script = self.settings.steamcmd_dir / "steamcmd.sh"
        if not script.is_file():
            shutil.copytree(self.settings.steamcmd_dist, self.settings.steamcmd_dir, dirs_exist_ok=True)
        return [str(script)]

    async def _update(self) -> None:
        self.state, self.message = "updating", "Updating SteamCMD and the game server"
        self.loader.unlink()  # so that SteamCMD never writes into a mod
        command = [
            *self._steamcmd(),
            "+@ShutdownOnFailedCommand", "1", "+@NoPromptForPassword", "1",
            "+@sSteamCmdForcePlatformType", "linux",
            "+force_install_dir", str(self.settings.game_dir),
            "+login", "anonymous",
            "+app_update", APP_ID, "-beta", self.settings.branch, "validate",
            "+quit",
        ]  # fmt: skip
        success = disk_full = False

        def on_line(text: str):
            nonlocal success, disk_full
            disk_full = disk_full or "state is 0x202" in text  # Steam's only hint
            if f"Success! App '{APP_ID}'" in text:
                success = True
            if progress := re.search(r"Update state \(0x\w+\) (.+?), progress: ([\d.]+)", text):
                self.message = f"SteamCMD: {progress[1]}, {float(progress[2]):.0f}%"

        # SteamCMD often restarts itself or fails once right after its own update.
        for attempt in range(1, 4):
            self.emit("panel", f"Updating the game with SteamCMD (branch {self.settings.branch}, attempt {attempt})")
            proc = await asyncio.create_subprocess_exec(
                *command,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=self._environment(),
                start_new_session=True,
            )
            try:
                await self._pump(proc.stdout, "steam", on_line)
                await proc.wait()
            finally:
                self._signal(proc, "SIGKILL")
            if success:
                self.message = ""
                self.emit("panel", f"The game server is up to date (build {self.build_id or 'unknown'}).")
                return
            if disk_full:
                free = shutil.disk_usage(self.settings.game_dir).free / 1024**3
                raise OperationError(f"There is not enough disk space for the game ({free:.0f} GB free, about 20 GB needed).")
            await asyncio.sleep(3)
        raise OperationError("SteamCMD could not install or update the game server. See the console for details.")

    # ---- game server ------------------------------------------------------------------------

    def fingerprint(self) -> str:
        return json.dumps([self.config.fingerprint(), self.mods.fingerprint()])

    @property
    def restart_needed(self) -> bool:
        return self.running and self._loaded is not None and self._loaded != self.fingerprint()

    async def _start(self) -> None:
        if not self.installed:
            raise OperationError("The game server is not installed yet. Run an update first.")
        for note in self.config.prepare() + self.loader.link():
            self.emit("panel", note)
        self.state, self.message, self._stopping = "starting", "Loading the world", False
        self._loaded = self.fingerprint()
        command = self.settings.game_command or [
            str(self.settings.game_dir / "7DaysToDieServer.x86_64"),
            "-logfile", "-", "-quit", "-batchmode", "-nographics", "-dedicated",
        ]  # fmt: skip
        self.proc = await asyncio.create_subprocess_exec(
            *command,
            *self.loader.arguments(),
            *([] if self.settings.epic_services else ["-crossplatform=None"]),
            f"-configfile={self.settings.config_file}",
            cwd=self.settings.game_dir,
            env=self._environment(LD_LIBRARY_PATH=".", **self.loader.environment()),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            limit=1024 * 1024,
            start_new_session=True,
        )
        self.started_at = time.time()
        self._cpu_sample = None
        self._closed_door = ""
        self._watch = asyncio.create_task(self._supervise(self.proc))

    def _on_game_line(self, text: str):
        if self.state == "starting" and READY.search(text):
            self.state, self.message = "running", self._closed_door
        if match := VERSION.search(text):
            self.version = match[1]
        if match := NOT_REGISTERED.search(text):
            self._closed_door = (
                f"Players cannot join, because Epic Online Services refused the server ({match[1]}). If you and your "
                "players use Steam, set EPIC_SERVICES=false in .env and recreate the container"
            )
            self.emit("panel", self._closed_door + ".")
            if self.state == "running":
                self.message = self._closed_door
        if match := ADMIN_FILE.search(text):
            path = Path(match[1])  # some overhauls keep their saves in a folder of their own
            if path.is_relative_to(self.settings.user_data) and ".." not in path.parts:
                self.config.admin_file = path
        if NOISE.match(text):
            return False
        # Leave out the panel's own polling of the player list, which would drown the log.
        return not (POLL_ECHO.search(text) and time.monotonic() - self._polled_at < 5)

    async def _supervise(self, proc: asyncio.subprocess.Process) -> None:
        await self._pump(proc.stdout, "game", self._on_game_line)
        code = await proc.wait()
        await self.console.close()
        self.started_at, self._players = None, []
        if self._stopping:
            return
        self.emit("panel", f"The game server exited on its own (code {code}).")
        now = time.time()
        self._crashes = [t for t in self._crashes if now - t < CRASH_WINDOW] + [now]
        loading = self.state == "starting"
        self.state, self.message = "crashed", f"The game server exited unexpectedly (code {code})."
        if loading and self.loader.active and (extras := self.config.extras()):
            # The game crashes on a setting it does not know. V2.6 does so without a word in the log.
            self.message += (
                f" The settings added for mods may be the cause, if none of your mods knows them: {', '.join(extras)}."
            )
            self.emit("panel", self.message)
        if not self.settings.restart_on_crash or self.busy:
            return
        if len(self._crashes) >= MAX_CRASHES:
            self.message += f" It was not restarted because this happened {MAX_CRASHES} times in a short time."
            self.emit("panel", self.message)
            return
        self.emit("panel", "Restarting it in 10 seconds.")
        self._op = asyncio.create_task(self._restart_after_crash())

    async def _restart_after_crash(self) -> None:
        await asyncio.sleep(10)
        await self._guarded("start")

    @staticmethod
    def _signal(proc: asyncio.subprocess.Process, name: str) -> None:
        try:
            if hasattr(os, "killpg"):
                os.killpg(proc.pid, getattr(signal, name))
            elif proc.returncode is None:
                proc.terminate()
        except (ProcessLookupError, PermissionError):
            pass

    async def _stop(self) -> None:
        if not self.running:
            if self.state != "updating":
                self.state, self.message = "stopped", ""
            return
        proc, self._stopping = self.proc, True
        self.state, self.message = "stopping", "Saving the world and stopping"
        self.emit("panel", "Stopping the game server.")
        try:
            await self.console.run("shutdown", timeout=2)
            waits = [("SIGTERM", self.settings.stop_timeout), ("SIGKILL", 15)]
        except ConsoleError:
            waits = [("SIGTERM", 0), ("SIGKILL", 30)]  # still loading, nothing to save yet
        for name, seconds in waits:
            try:
                await asyncio.wait_for(asyncio.shield(proc.wait()), seconds)
                break
            except asyncio.TimeoutError:
                self.emit("panel", f"The game server is still running, sending {name}.")
                self._signal(proc, name)
        await proc.wait()
        self._signal(proc, "SIGKILL")  # helpers that outlived the main process
        if self._watch:
            await self._watch
        self.state, self.message = "stopped", ""
        self.emit("panel", "The game server has stopped.")

    # ---- information ------------------------------------------------------------------------

    async def players(self) -> list[dict]:
        if self.state != "running":
            return []
        if time.monotonic() - self._polled_at > 8:
            self._polled_at = time.monotonic()
            try:
                self._players = parse_players(await self.console.run("lp", timeout=5))
            except ConsoleError:
                pass  # keep the last known list
        return self._players

    def usage(self) -> dict:
        """Memory and CPU of the game process, from /proc."""
        result: dict = {"memory": None, "cpu": None}
        if self.running:
            try:
                with open(f"/proc/{self.proc.pid}/stat", encoding="ascii", errors="replace") as handle:
                    fields = handle.read().rsplit(")", 1)[1].split()
                ticks = (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
                result["memory"] = int(fields[21]) * os.sysconf("SC_PAGE_SIZE")
                now = time.monotonic()
                if self._cpu_sample and now > self._cpu_sample[0]:
                    result["cpu"] = round(100 * (ticks - self._cpu_sample[1]) / (now - self._cpu_sample[0]), 1)
                self._cpu_sample = (now, ticks)
            except (OSError, IndexError, ValueError):
                pass
        try:
            disk = shutil.disk_usage(self.settings.data_dir)
            result["disk_free"], result["disk_total"] = disk.free, disk.total
        except OSError:
            pass
        return result

    def status(self) -> dict:
        return {
            "state": self.state,
            "message": self.message,
            "busy": self.busy,
            "finished": self.finished,
            "running": self.running,
            "installed": self.installed,
            "version": self.version,
            "build": self.build_id,
            "branch": self.settings.branch,
            "started_at": self.started_at,
            "restart_needed": self.restart_needed,
            "game_port": self.settings.game_port,
            "usage": self.usage(),
        }
