"""Client for the game's telnet console.

The console listens on loopback inside the container only and is never published.
"""

from __future__ import annotations

import asyncio
import re

LOG_LINE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d ")
PLAYER = re.compile(r"^\d+\. id=(?P<id>\d+), (?P<name>.*?), pos=\((?P<pos>[^)]*)\), (?P<rest>.*)$")
MAX_COMMAND = 1000


class ConsoleError(Exception):
    """The console is unavailable or refused the command."""


def clean_command(command: str) -> str:
    """One call must be one command, so control characters (newlines above all) are refused."""
    command = command.strip()
    if not command:
        raise ConsoleError("The command is empty.")
    if len(command) > MAX_COMMAND or any(ord(c) < 32 or ord(c) == 127 for c in command):
        raise ConsoleError("The command is too long or contains control characters.")
    return command


def quote(text: str) -> str:
    """Quote an argument. The console has no escape for quotes, so they are replaced."""
    return '"' + re.sub(r'["\x00-\x1f\x7f]', "'", text)[:200] + '"'


def parse_players(lines: list[str]) -> list[dict]:
    players = []
    for line in lines:
        match = PLAYER.match(line)
        if not match:
            continue
        rest = dict(item.split("=", 1) for item in match["rest"].split(", ") if "=" in item)
        players.append(
            {
                "entity_id": int(match["id"]),
                "name": match["name"],
                "position": match["pos"],
                "platform_id": rest.get("pltfmid", ""),
                "cross_id": rest.get("crossid", ""),
                **{key: rest.get(key, "") for key in ("level", "health", "deaths", "zombies", "ip", "ping")},
            }
        )
    return players


class Console:
    def __init__(self, port: int):
        self.port = port
        self._lock = asyncio.Lock()
        self._writer: asyncio.StreamWriter | None = None
        self._reader_task: asyncio.Task | None = None
        self._lines: asyncio.Queue[str] = asyncio.Queue(maxsize=10_000)

    @property
    def connected(self) -> bool:
        return self._reader_task is not None and not self._reader_task.done()

    async def connect(self) -> None:
        reader, self._writer = await asyncio.wait_for(
            asyncio.open_connection("127.0.0.1", self.port, limit=1024 * 1024), 5
        )
        self._reader_task = asyncio.create_task(self._read(reader))
        await asyncio.sleep(0.5)  # let the greeting arrive before the first command

    async def _read(self, reader: asyncio.StreamReader) -> None:
        try:
            while line := await reader.readline():
                text = line.decode("utf-8", "replace").strip("\r\n\0")
                # Log lines arrive here too, but they are already read from the game's stdout.
                if not LOG_LINE.match(text) and not self._lines.full():
                    self._lines.put_nowait(text)
        except (OSError, ValueError):
            pass

    async def close(self) -> None:
        if self._reader_task:
            self._reader_task.cancel()
        if self._writer:
            self._writer.close()
        self._reader_task = self._writer = None

    async def run(self, command: str, timeout: float = 10.0, quiet: float = 0.6) -> list[str]:
        """Send a command and return its output, which ends once the console goes quiet."""
        command = clean_command(command)
        async with self._lock:
            try:
                if not self.connected:
                    await self.connect()
                while not self._lines.empty():
                    self._lines.get_nowait()
                self._writer.write(command.encode() + b"\r\n")
                await self._writer.drain()
            except (OSError, asyncio.TimeoutError) as exc:
                await self.close()
                raise ConsoleError("The game console is not reachable yet.") from exc
            output: list[str] = []
            loop = asyncio.get_running_loop()
            deadline = loop.time() + timeout
            while (left := deadline - loop.time()) > 0:
                # Wait a little longer for the first line than between lines.
                wait = min(left, quiet if output else max(quiet, 2.0))
                try:
                    output.append(await asyncio.wait_for(self._lines.get(), wait))
                except asyncio.TimeoutError:
                    break
            return [line for line in output if line]
