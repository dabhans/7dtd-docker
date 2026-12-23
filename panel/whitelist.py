"""The whitelist, with the off switch that the game itself does not have.

The game limits who can join as soon as its whitelist has an entry, and has no other setting for it.
So while the whitelist is off, its entries wait in a file of the panel and the game's list is empty.
"""

from __future__ import annotations

import asyncio
import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Awaitable, Callable

from .config import ConfigError, ServerConfig
from .telnet import quote

PLAYER = re.compile(r"Steam_\d{17}|(?!Steam_)[A-Za-z]{2,10}_[A-Za-z0-9]{1,64}")
GROUP = re.compile(r"\d{18}")


class Whitelist:
    def __init__(self, config: ServerConfig, run: Callable[[str], Awaitable[list[str]]]):
        self.config = config
        self._run = run
        self._file = config.settings.config_file.with_name("whitelist.json")
        self._lock = asyncio.Lock()

    async def describe(self) -> dict:
        active = await self._active()
        ids = {entry["id"] for entry in active}
        waiting = [entry for entry in self._saved() if entry["id"] not in ids]
        entries = [entry | {"active": True} for entry in active] + [entry | {"active": False} for entry in waiting]
        return {"on": bool(active), "entries": entries}

    async def add(self, player: str, name: str) -> str:
        if not PLAYER.fullmatch(player):
            raise ConfigError("That is not a valid player id. It looks like Steam_76561198021925107.")
        entry = {"id": player, "name": name.strip()[:100], "group": False}
        async with self._lock:
            if await self._active():
                await self._add([entry])
                return "The player is on the whitelist."
            self._save([e for e in self._saved() if e["id"] != player] + [entry])
            return "The player is on the list. The whitelist is still off."

    async def remove(self, player: str) -> str:
        async with self._lock:
            active, saved = await self._active(), self._saved()
            if player not in {entry["id"] for entry in active + saved}:
                raise ConfigError("That is not on the whitelist.")
            self._save([entry for entry in saved if entry["id"] != player])
            await self._remove([entry for entry in active if entry["id"] == player])
            if active and not await self._active():
                return "Removed. That was the last entry, so the whitelist is off now."
            return "Removed from the whitelist."

    async def turn_off(self) -> str:
        async with self._lock:
            active = await self._active()
            ids = {entry["id"] for entry in active}
            # Saved first, so that nothing is lost if the game stops halfway.
            self._save(active + [entry for entry in self._saved() if entry["id"] not in ids])
            await self._remove(active)
            return "The whitelist is off. Its entries are kept."

    async def turn_on(self) -> str:
        async with self._lock:
            saved = self._saved()
            if not saved and not await self._active():
                raise ConfigError("Add a player first. The game cannot turn on an empty whitelist.")
            await self._add(saved)
            self._save([])
            return "The whitelist is on."

    async def _add(self, entries: list[dict]) -> None:
        for entry in entries:
            name = f" {quote(entry['name'])}" if entry["name"] else ""
            await self._run(f"whitelist {'addgroup' if entry['group'] else 'add'} {self._id(entry)}{name}")
        await self._settle(lambda ids: all(entry["id"] in ids for entry in entries))

    async def _remove(self, entries: list[dict]) -> None:
        for entry in entries:
            await self._run(f"whitelist {'removegroup' if entry['group'] else 'remove'} {self._id(entry)}")
        await self._settle(lambda ids: not any(entry["id"] in ids for entry in entries))

    @staticmethod
    def _id(entry: dict) -> str:
        """Entries also come from files, so check them before they become part of a command."""
        if not (GROUP if entry["group"] else re.compile(r"[A-Za-z]{2,10}_[A-Za-z0-9]{1,64}")).fullmatch(entry["id"]):
            raise ConfigError(f"The whitelist has an entry that is not valid: {entry['id'][:100]!r}")
        return entry["id"]

    async def _settle(self, done: Callable[[set[str]], bool]) -> None:
        """The game writes its file a moment after the command."""
        for _ in range(25):
            if done({entry["id"] for entry in await self._active()}):
                return
            await asyncio.sleep(0.2)
        raise ConfigError("The game did not take over all changes to the whitelist. The console shows its answers.")

    async def _active(self) -> list[dict]:
        for _ in range(10):
            try:
                return self.config.read_access()["whitelist"]
            except FileNotFoundError:
                return []
            except (ET.ParseError, PermissionError):  # being written right now
                await asyncio.sleep(0.2)
        raise ConfigError("The game's list of players cannot be read right now. Try again.")

    def _saved(self) -> list[dict]:
        try:
            data = json.loads(self._file.read_text("utf-8"))
            return [{"id": str(e["id"]), "name": str(e["name"]), "group": e["group"] is True} for e in data]
        except FileNotFoundError:
            return []
        except (ValueError, KeyError, TypeError) as exc:
            raise ConfigError(f"{self._file.name} in the config folder is damaged. Repair or delete it.") from exc

    def _save(self, entries: list[dict]) -> None:
        keep = [{key: entry[key] for key in ("id", "name", "group")} for entry in entries]
        if keep != self._saved():
            self.config.replace_file(self._file, json.dumps(keep, indent=1, ensure_ascii=False))
