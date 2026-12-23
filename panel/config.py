"""The game's serverconfig.xml.

Nothing about the game's settings is hard-coded: the serverconfig.xml that ships with the installed
version provides the names, defaults, descriptions and grouping. The admin's own values are kept
in a copy on the data volume, which is rebuilt from the shipped file before every start. Settings
that a game update adds therefore appear by themselves, and settings it removes disappear.

Mods that use the BepInEx loader can add settings of their own. The game refuses to start with a
setting it does not know, so these are kept in a separate file and only passed on with the loader.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import xml.etree.ElementTree as ET
from html import unescape
from pathlib import Path
from xml.sax.saxutils import quoteattr

from .loader import Loader
from .settings import Settings

TOKEN = re.compile(r"<!--(?P<comment>.*?)-->|<property\s+(?P<attrs>[^>]*?)/>|(?P<newline>\n)", re.S)
ATTRIBUTE = re.compile(r"(\w+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')")


class ConfigError(Exception):
    """A problem with the configuration that should be shown to the user."""


def _attributes(text: str) -> dict[str, str]:
    return {m[1]: unescape(m[2] if m[2] is not None else m[3]) for m in ATTRIBUTE.finditer(text)}


def _tidy(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip(" \t-=")


def parse_shipped(text: str) -> list[dict]:
    """List the properties of the shipped file with their comments and section headings."""
    result: list[dict] = []
    current: dict | None = None  # the property that a comment on the same line describes
    section = ""
    for token in TOKEN.finditer(text):
        if token["newline"]:
            current = None
        elif token["attrs"] is not None:
            attrs = _attributes(token["attrs"])
            if "name" in attrs:
                current = {"name": attrs["name"], "default": attrs.get("value", ""), "section": section, "description": ""}
                result.append(current)
        elif "<property" in token["comment"]:
            current = None  # an example that is switched off
        elif current:
            current["description"] = f"{current['description']} {_tidy(token['comment'])}".strip()
        elif heading := _tidy(token["comment"]):
            # Continuation comments under a property are long; headings are short.
            if len(heading) <= 60:
                section = heading
            elif result:
                result[-1]["description"] = f"{result[-1]['description']} {heading}".strip()
    return result


def _options(item: dict) -> list[dict]:
    """Read choices such as "0 = Disabled, 1 = Always" from the description of a number."""
    pairs = re.findall(r"(?<![\w.])(\d)\s?=\s?(.+?)(?=\s*,\s*\d\s?=|\.\s|\)?\.?$)", item["description"])
    options = [{"value": value, "label": label.strip()} for value, label in pairs]
    values = [option["value"] for option in options]
    complete = len(values) > 1 and len(set(values)) == len(values) and item["default"] in values
    return options if complete else []


def _kind(default: str) -> str:
    if default.lower() in ("true", "false"):
        return "bool"
    return "int" if re.fullmatch(r"-?\d+", default) else "text"


class ServerConfig:
    def __init__(self, settings: Settings, loader: Loader):
        self.settings = settings
        self.loader = loader
        self.admin_file = settings.user_data / "Saves" / "serveradmin.xml"
        self._extras_file = settings.config_file.with_name("mod-settings.json")

    def extras(self) -> dict[str, str]:
        try:
            data = json.loads(self._extras_file.read_text("utf-8"))
            return {str(name): str(value) for name, value in data.items()}
        except (FileNotFoundError, ValueError, AttributeError):
            return {}

    def _write_extras(self, extras: dict[str, str]) -> None:
        self.replace_file(self._extras_file, json.dumps(extras, indent=1, ensure_ascii=False))

    def add_extras(self, text: str) -> list[str]:
        """Take over <property .../> lines, as printed in the instructions of a mod."""
        found = {}
        for token in TOKEN.finditer(text):
            attrs = _attributes(token["attrs"] or "")
            if attrs.get("name"):
                found[attrs["name"]] = attrs.get("value", "")
        if not found:
            raise ConfigError('No settings were found. They look like this: <property name="..." value="..."/>')
        for name, value in found.items():
            if not re.fullmatch(r"\w{1,100}", name):
                raise ConfigError(f"{name[:100]!r} is not a valid setting name.")
            self._check_text(name, value)
        known = {item["name"] for item in parse_shipped(self._shipped_text() or "")} | set(self._managed())
        regular = {name: value for name, value in found.items() if name in known}
        if regular:
            self.save(regular)
        self._write_extras(self.extras() | {n: v for n, v in found.items() if n not in known})
        self._refresh()
        return list(found)

    def remove_extra(self, name: str) -> None:
        extras = self.extras()
        if name not in extras:
            raise ConfigError(f"There is no added setting called {name!r}.")
        del extras[name]
        self._write_extras(extras)
        self._refresh()

    def _refresh(self) -> None:
        if text := self._shipped_text():
            self._write(self._render(text, self._own_values()))

    @staticmethod
    def _check_text(name: str, value) -> None:
        if not isinstance(value, str) or len(value) > 4000:
            raise ConfigError(f"{name} is not valid text.")
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ConfigError(f"{name} must not contain line breaks or control characters.")

    def _managed(self) -> dict[str, str]:
        """Values the container depends on. They are not up for editing."""
        return {
            "ServerPort": str(self.settings.game_port),
            "UserDataFolder": str(self.settings.user_data),
            "AdminFileName": "serveradmin.xml",
            # Without a password the game only accepts telnet connections from its own machine,
            # which here means from inside the container.
            "TelnetEnabled": "true",
            "TelnetPort": str(self.settings.telnet_port),
            "TelnetPassword": "",
        }

    def _shipped_text(self) -> str | None:
        try:
            return (self.settings.game_dir / "serverconfig.xml").read_text("utf-8-sig")
        except FileNotFoundError:
            return None

    def _own_values(self) -> dict[str, str]:
        try:
            root = ET.fromstring(self.settings.config_file.read_bytes())
        except FileNotFoundError:
            return {}
        except ET.ParseError as exc:
            raise ConfigError(f"{self.settings.config_file} is not valid XML: {exc}") from exc
        return {
            p.get("name"): p.get("value", "") for p in root.iter("property") if p.get("name")
        }

    def describe(self) -> dict:
        text = self._shipped_text()
        if text is None:
            return {"settings": [], "extras_active": False}
        own, managed = self._own_values(), self._managed()
        result = []
        for item in parse_shipped(text):
            name = item["name"]
            kind = _kind(item["default"])
            value = managed.get(name, own.get(name, item["default"]))
            if kind == "bool" and value.lower() in ("true", "false"):
                value, item["default"] = value.lower(), item["default"].lower()
            elif kind != _kind(value):
                kind = "text"  # hand-edited to something else: show it as it is
            entry = {**item, "type": kind, "value": value, "locked": name in managed}
            if kind == "int":
                options = _options(item)
                if value in [option["value"] for option in options]:
                    entry["options"] = options
            elif name == "GameWorld":
                entry["suggestions"] = self._worlds()
            elif listed := re.search(r"Values: ((?:\w+, )+\w+)$", item["description"]):
                entry["suggestions"] = listed[1].split(", ")
            result.append(entry)
        shipped = {item["name"] for item in result}
        for name, value in self.extras().items():
            if name not in shipped:
                kind = _kind(value)
                result.append(
                    {"name": name, "section": "Added for mods", "description": "", "default": value, "type": kind,
                     "value": value.lower() if kind == "bool" else value, "locked": False, "extra": True}
                )  # fmt: skip
        return {"settings": result, "extras_active": self.loader.active}

    def _worlds(self) -> list[str]:
        """RWG (generate a new one) and every world that is present, mods included."""
        roots = [
            self.settings.game_dir / "Data" / "Worlds",
            self.settings.user_data / "GeneratedWorlds",
            *self.settings.user_data.glob("*/GeneratedWorlds"),  # Undead Legacy has its own
            *self.settings.mods_dir.glob("*/Worlds"),
        ]
        names = {p.name for root in roots if root.is_dir() for p in root.iterdir() if p.is_dir()}
        return ["RWG", *sorted(names - {"Empty", "Playtesting"})]

    def value(self, name: str) -> str:
        return next((s["value"] for s in self.describe()["settings"] if s["name"] == name), "")

    def save(self, values: dict) -> None:
        text = self._shipped_text()
        if text is None:
            raise ConfigError("The game is not installed yet.")
        known = {item["name"]: item for item in self.describe()["settings"]}
        for name, value in values.items():
            if name not in known:
                raise ConfigError(f"The game has no setting called {name!r}.")
            if known[name]["locked"]:
                raise ConfigError(f"{name} is managed by the container.")
            self._check_text(name, value)
            if known[name]["type"] == "bool" and value not in ("true", "false"):
                raise ConfigError(f"{name} must be true or false.")
            if known[name]["type"] == "int" and not re.fullmatch(r"-?\d{1,9}", value):
                raise ConfigError(f"{name} must be a whole number.")
        extras = {name: value for name, value in values.items() if known[name].get("extra")}
        if extras:
            self._write_extras(self.extras() | extras)
        self._write(self._render(text, self._own_values() | values))

    def prepare(self) -> list[str]:
        """Rebuild the file for the installed game version. Returns notes for the log."""
        text = self._shipped_text()
        if text is None:
            return []
        own = self._own_values()
        known = {item["name"] for item in parse_shipped(text)} | set(self._managed())
        notes = []
        extras = self.extras()
        if known & set(extras):  # the game has caught up with the mod
            extras = {name: value for name, value in extras.items() if name not in known}
            self._write_extras(extras)
        unknown = sorted(set(own) - known - set(extras))
        if unknown and self.loader.active:  # added by hand for a mod
            self._write_extras(extras | {name: own[name] for name in unknown})
        dropped = [] if self.loader.active else unknown
        if dropped:
            backup = self.settings.config_file.with_suffix(".xml.old")
            backup.write_bytes(self.settings.config_file.read_bytes())
            notes.append(
                f"This game version has no setting called {', '.join(dropped)}. "
                f"The previous configuration was kept as {backup.name}."
            )
        self._write(self._render(text, own))
        return notes

    def _render(self, text: str, own: dict[str, str]) -> str:
        """The shipped file, comments included, with our values filled in."""
        managed = self._managed()
        values = own | managed
        written = set()

        def fill(token: re.Match) -> str:
            if token["attrs"] is None:
                return token[0]
            name = _attributes(token["attrs"]).get("name")
            if name not in values:
                return token[0]
            written.add(name)
            return f"<property name={quoteattr(name)} value={quoteattr(values[name])}/>"

        result = TOKEN.sub(fill, text)
        added = self.extras() if self.loader.active else {}
        missing = "".join(
            f"\t<property name={quoteattr(name)} value={quoteattr(value)}/>\n"
            for name, value in (added | managed).items()
            if name not in written
        )
        head, end, tail = result.rpartition("</ServerSettings>")
        if not end:
            raise ConfigError("The game's serverconfig.xml has an unexpected format.")
        result = head + missing + end + tail
        ET.fromstring(result.encode())  # never hand the game something it cannot read
        return result

    def _write(self, text: str) -> None:
        path = self.settings.config_file
        if path.is_file() and path.read_text("utf-8") == text:
            return
        self.replace_file(path, text)

    @staticmethod
    def replace_file(path, text: str) -> None:
        temporary = path.with_name(path.name + ".new")
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)

    def access_lists(self) -> dict[str, list[dict]]:
        """Admins, whitelist and bans from the game's own file. Changes go through its console."""
        try:
            return self.read_access()
        except (FileNotFoundError, ET.ParseError):  # not created yet, or being written right now
            return {"admins": [], "whitelist": [], "bans": []}

    def read_access(self) -> dict[str, list[dict]]:
        root = ET.fromstring(self.admin_file.read_bytes())
        lists: dict[str, list[dict]] = {"admins": [], "bans": []}
        lists["whitelist"] = [
            {"id": f"{e.get('platform', '')}_{e.get('userid', '')}", "name": e.get("name", ""), "group": False}
            for e in root.iterfind("whitelist/user")
        ] + [
            {"id": e.get("steamID", ""), "name": e.get("name", ""), "group": True}
            for e in root.iterfind("whitelist/group")
        ]
        for key, path in (("admins", "users/user"), ("bans", "blacklist/blacklisted")):
            for entry in root.iterfind(path):
                lists[key].append(
                    {
                        "id": f"{entry.get('platform', '')}_{entry.get('userid', '')}",
                        "name": entry.get("name", ""),
                        "level": entry.get("permission_level", ""),
                        "until": entry.get("unbandate", ""),
                        "reason": entry.get("reason", ""),
                    }
                )
        return lists

    def saves(self) -> list[Path]:
        """The save folders of the game that is set up now: <saves>/<world>/<GameName>."""
        world, game = self.value("GameWorld"), self.value("GameName")
        root = self.admin_file.parent
        if not root.is_dir() or not game:
            return []
        # A random world has a name of its own, so any world with a save called GameName counts.
        return sorted(
            save
            for folder in root.iterdir()
            if folder.is_dir() and not folder.is_symlink() and world in ("RWG", folder.name)
            for save in folder.iterdir()
            if save.name == game and save.is_dir() and not save.is_symlink()
        )

    def fingerprint(self) -> str:
        try:
            return hashlib.sha256(self.settings.config_file.read_bytes()).hexdigest()
        except FileNotFoundError:
            return ""
