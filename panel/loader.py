"""Mods in the game folder, and the BepInEx loader that some overhauls bring along.

Mods are stored on the data volume and linked into the game folder at every start. That is where
players install them by hand, and some mods rely on that exact place.

Most mods are loaded by the game itself. Overhauls such as Undead Legacy also need BepInEx, which
has to be in the process before the game's own code runs. On Linux a small library, Doorstop, does
that through LD_PRELOAD. The archives come with a shell script for it. The panel sets the same
variables itself instead, so that the game stays its direct child and can be stopped and watched.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from .settings import Settings

PRELOADER = Path("BepInEx/core/BepInEx.Preloader.dll")
LIBRARIES = (
    "doorstop_libs/libdoorstop_x64.so",
    "doorstop_libs/x64/libdoorstop.so",
    "libdoorstop.so",
    "libdoorstop_x64.so",
)
MONO_CONFIG = Path("7DaysToDieServer_Data/MonoBleedingEdge/etc/mono/config")
# Mono looks for libdl.so, which only exists where development packages are installed.
MONO_FIX = '<dllmap dll="dl" target="libdl.so.2"/>'


def _belongs(name: str) -> bool:
    name = name.lower()
    return name in ("bepinex", "doorstop_libs", "doorstop_config.ini", ".doorstop_version") or (
        name.startswith("libdoorstop") and name.endswith(".so")
    )


def find_loader(root: Path) -> Path | None:
    """The folder in an unpacked archive that is meant to go over the game folder."""
    for base, dirs, _ in os.walk(root):
        dirs.sort()
        if (Path(base) / PRELOADER).is_file():
            return Path(base)
    return None


class Loader:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.dir = settings.loader_dir
        self._off = self.dir / ".disabled"
        self._stamp = self.dir / ".changed"

    # ---- state ------------------------------------------------------------------------------

    @staticmethod
    def library(root: Path) -> Path | None:
        return next((root / name for name in LIBRARIES if (root / name).is_file()), None)

    @property
    def installed(self) -> bool:
        return (self.dir / PRELOADER).is_file() and self.library(self.dir) is not None

    @property
    def active(self) -> bool:
        return self.installed and not self._off.exists()

    def fingerprint(self) -> list:
        return [self.active, self._stamp.stat().st_mtime_ns if self._stamp.exists() else 0]

    # ---- changes ----------------------------------------------------------------------------

    def install(self, source: Path) -> bool:
        """Move the loader out of an unpacked archive. Returns whether it replaced an older one."""
        replaced = self.installed
        config = self.dir / "BepInEx" / "config"
        if config.is_dir():
            # Settings made on this server win over the ones in the archive.
            shutil.copytree(config, source / "BepInEx" / "config", dirs_exist_ok=True)
        self._clear()
        for entry in list(source.iterdir()):
            if _belongs(entry.name):
                entry.rename(self.dir / entry.name)
        self._stamp.touch()
        return replaced

    def set_enabled(self, enabled: bool) -> None:
        if enabled:
            self._off.unlink(missing_ok=True)
        else:
            self._off.touch()

    def delete(self) -> None:
        self._clear()
        self._off.unlink(missing_ok=True)

    def _clear(self) -> None:
        trash = Path(tempfile.mkdtemp(prefix="trash-", dir=self.settings.tmp_dir))
        for entry in list(self.dir.iterdir()):
            if _belongs(entry.name):
                entry.rename(trash / entry.name)
        shutil.rmtree(trash, ignore_errors=True)

    # ---- the game folder --------------------------------------------------------------------

    def unlink(self) -> None:
        for folder in (self.settings.game_dir, self.settings.game_dir / "Mods"):
            if folder.is_dir():
                for entry in list(folder.iterdir()):
                    if entry.is_symlink():
                        entry.unlink()

    def link(self) -> list[str]:
        """Make the game folder match what is installed and enabled. Returns notes for the log."""
        self.unlink()
        notes = []
        game_mods = self.settings.game_dir / "Mods"
        game_mods.mkdir(exist_ok=True)
        links = [(p, game_mods / p.name) for p in self.settings.mods_dir.iterdir() if p.is_dir()]
        if self.active:
            links += [(p, self.settings.game_dir / p.name) for p in self.dir.iterdir() if _belongs(p.name)]
        for source, target in links:
            if source.name.startswith(".") and target.parent == game_mods:
                continue
            if target.exists():
                notes.append(f"{target.name} is not linked, because the game folder already has one.")
                continue
            os.symlink(source, target, target_is_directory=source.is_dir())
        self._fix_mono()
        if self.active:
            notes.append("Starting the game with the BepInEx mod loader.")
        return notes

    def _fix_mono(self) -> None:
        path = self.settings.game_dir / MONO_CONFIG
        if not path.is_file():
            return
        text = path.read_text("utf-8-sig")
        wanted = text.replace(f"\t{MONO_FIX}\n", "")
        if self.active and 'dll="dl"' not in wanted:
            head, end, tail = wanted.rpartition("</configuration>")
            wanted = f"{head}\t{MONO_FIX}\n{end}{tail}" if end else wanted
        if wanted != text:
            path.write_text(wanted, "utf-8")

    def environment(self) -> dict[str, str]:
        if not self.active:
            return {}
        target = str(self.settings.game_dir / PRELOADER)
        return {
            "LD_PRELOAD": str(self.library(self.dir)),
            # Doorstop 4
            "DOORSTOP_ENABLED": "1",
            "DOORSTOP_TARGET_ASSEMBLY": target,
            "DOORSTOP_IGNORE_DISABLED_ENV": "0",
            # Doorstop 3, used by BepInEx up to 5.4.22
            "DOORSTOP_ENABLE": "TRUE",
            "DOORSTOP_INVOKE_DLL_PATH": target,
        }

    def arguments(self) -> list[str]:
        return ["-noeac"] if self.active else []
