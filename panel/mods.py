"""Installing, listing, switching and removing mods.

Enabled mods are linked into the game folder at every start (see loader.py). Disabled mods are parked
in another directory. Both are on the data volume, so SteamCMD never touches them.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import stat
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from .loader import Loader, find_loader
from .settings import Settings

ARCHIVE_SUFFIXES = (".zip", ".7z", ".rar", ".tar", ".tar.gz", ".tgz", ".tar.xz", ".tar.bz2")
MODINFO = "modinfo.xml"
MAX_MODINFO = 256 * 1024


class ModError(Exception):
    """A problem with a mod that should be shown to the user."""


def clean_name(name: str) -> str:
    name = re.sub(r"[^\w .+()&'\[\]-]", "_", name).strip(" .")
    return name[:100].strip(" .")


def archive_stem(filename: str) -> str | None:
    lower = filename.lower()
    for suffix in sorted(ARCHIVE_SUFFIXES, key=len, reverse=True):
        if lower.endswith(suffix) and len(filename) > len(suffix):
            return filename[: -len(suffix)]
    return None


def _find_modinfo(folder: Path) -> Path | None:
    try:
        for entry in folder.iterdir():
            if entry.name.lower() == MODINFO and entry.is_file():
                return entry
    except OSError:
        pass
    return None


def read_modinfo(folder: Path) -> dict:
    """Read ModInfo.xml in either the old (<ModInfo> wrapper) or the current layout."""
    info = {"name": "", "display_name": "", "version": "", "author": "", "description": "", "website": ""}
    path = _find_modinfo(folder)
    if path is None:
        return info | {"error": "ModInfo.xml is missing, so the game will not load this mod."}
    try:
        if path.stat().st_size > MAX_MODINFO:
            raise ValueError("file is too large")
        raw = path.read_bytes()
        if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
            raise ValueError("document type declarations are not allowed")
        root = ET.fromstring(raw)
    except (OSError, ValueError, LookupError, ET.ParseError) as exc:
        return info | {"error": f"ModInfo.xml cannot be read: {exc}"}
    keys = {key.replace("_", ""): key for key in info}
    for element in root.iter():
        key = keys.get(str(element.tag).lower())
        if key and not info[key]:
            info[key] = (element.get("value") or "").strip()[:2000]
    return info


def _has_code(folder: Path) -> bool:
    for _, _, files in os.walk(folder):
        if any(f.lower().endswith(".dll") for f in files):
            return True
    return False


def _tree_size(root: Path) -> tuple[int, int]:
    total = count = 0
    for base, dirs, files in os.walk(root):
        count += len(dirs) + len(files)
        for name in files:
            try:
                total += os.lstat(os.path.join(base, name)).st_size
            except OSError:
                pass
    return total, count


def _sanitize_tree(root: Path) -> None:
    """Refuse anything but plain files and directories, and drop special permission bits."""
    for base, dirs, files in os.walk(root):
        for name in dirs + files:
            path = os.path.join(base, name)
            mode = os.lstat(path).st_mode
            if stat.S_ISDIR(mode):
                os.chmod(path, 0o755)
            elif stat.S_ISREG(mode):
                os.chmod(path, 0o644)
            else:
                raise ModError("The archive contains links or special files, which are not allowed.")


def _find_mods(root: Path) -> list[Path]:
    """Return the outermost folders that hold a ModInfo.xml."""
    found = []
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in ("__MACOSX", "BepInEx"))
        if any(f.lower() == MODINFO for f in files):
            found.append(Path(base))
            dirs.clear()
    return found


class ModStore:
    def __init__(self, settings: Settings, loader: Loader):
        self.settings = settings
        self.loader = loader
        self.lock = asyncio.Lock()

    def _builtin_dir(self) -> Path:
        return self.settings.game_dir / "Mods"

    @staticmethod
    def _folders(root: Path) -> list[Path]:
        try:
            entries = [p for p in root.iterdir() if p.is_dir() and not p.is_symlink()]
        except FileNotFoundError:
            return []
        return sorted((p for p in entries if not p.name.startswith(".")), key=lambda p: p.name.lower())

    def list(self) -> list[dict]:
        result = []
        for root, enabled, builtin in (
            (self.settings.mods_dir, True, False),
            (self.settings.disabled_mods_dir, False, False),
            (self._builtin_dir(), True, True),
        ):
            for folder in self._folders(root):
                info = read_modinfo(folder)
                result.append(
                    {
                        "folder": folder.name,
                        "enabled": enabled,
                        "builtin": builtin,
                        "has_code": _has_code(folder),
                        **info,
                    }
                )
        return result

    def fingerprint(self) -> list:
        """Changes whenever the set of mods the game would load changes."""
        # The inode, not the time: mods may write into their own folder while they run.
        mods = [[p.name, p.stat().st_ino] for p in self._folders(self.settings.mods_dir)]
        return [mods, self.loader.fingerprint()]

    def _locate(self, folder: str) -> tuple[Path, bool]:
        # Matching against real directory entries means the name can never act as a path.
        for root, enabled in ((self.settings.mods_dir, True), (self.settings.disabled_mods_dir, False)):
            for path in self._folders(root):
                if path.name == folder:
                    return path, enabled
        raise ModError(f"There is no installed mod called {folder!r}.")

    async def set_enabled(self, folder: str, enabled: bool) -> None:
        async with self.lock:
            path, current = self._locate(folder)
            if current == enabled:
                return
            root = self.settings.mods_dir if enabled else self.settings.disabled_mods_dir
            path.rename(root / path.name)

    async def delete(self, folder: str) -> None:
        async with self.lock:
            path, _ = self._locate(folder)
            await asyncio.to_thread(self._discard, path)

    def _discard(self, path: Path) -> None:
        # Renaming first makes the removal atomic as far as the game is concerned.
        trash = Path(tempfile.mkdtemp(prefix="trash-", dir=self.settings.tmp_dir))
        path.rename(trash / path.name)
        shutil.rmtree(trash, ignore_errors=True)

    def clear_tmp(self) -> None:
        """Remove leftovers of uploads that were cut off by a restart."""
        for entry in self.settings.tmp_dir.iterdir():
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink(missing_ok=True)

    async def install(self, archive: Path, filename: str) -> dict:
        """Unpack an archive and install every mod in it, replacing older copies."""
        stem = archive_stem(filename)
        if stem is None:
            raise ModError(f"Unsupported file type. Use one of: {', '.join(ARCHIVE_SUFFIXES)}")
        async with self.lock:
            staging = Path(tempfile.mkdtemp(prefix="unpack-", dir=self.settings.tmp_dir))
            try:
                await self._extract(archive, staging)
                return await asyncio.to_thread(self._install_tree, staging, stem)
            finally:
                await asyncio.to_thread(shutil.rmtree, staging, True)

    async def _extract(self, archive: Path, target: Path) -> None:
        # bsdtar reads zip, 7z, rar and tar. Without -P it refuses absolute paths, ".." and
        # writing through symlinks.
        proc = await asyncio.create_subprocess_exec(
            self.settings.bsdtar, "-x", "--no-same-owner", "--no-same-permissions",
            "-f", str(archive), "-C", str(target),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )  # fmt: skip
        reader = asyncio.create_task(proc.communicate())
        try:
            # Sizes in archive headers can lie, so measure what is really being written.
            while not reader.done():
                await asyncio.wait({reader}, timeout=0.5)
                size, count = await asyncio.to_thread(_tree_size, target)
                if size > self.settings.max_unpacked or count > self.settings.max_files:
                    raise ModError("The archive unpacks to more data than the configured limit allows.")
            _, stderr = await reader
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        if proc.returncode != 0:
            detail = stderr.decode("utf-8", "replace").strip().splitlines()
            raise ModError(f"The archive could not be unpacked: {detail[0][:300] if detail else 'unknown error'}")

    def _install_tree(self, staging: Path, stem: str) -> dict:
        _sanitize_tree(staging)
        loader = find_loader(staging)
        if loader and not Loader.library(loader):
            raise ModError(
                "This archive brings the BepInEx loader for Windows only. Look for a version for "
                "Linux or for dedicated servers."
            )
        sources = _find_mods(staging)
        if not sources and not loader:
            raise ModError(
                "No ModInfo.xml was found in the archive, so it is not a mod the game can load. "
                "If it contains further archives, unpack it and upload those."
            )
        builtin = {p.name.lower() for p in self._folders(self._builtin_dir())}
        planned: dict[str, tuple[Path, str]] = {}
        skipped = []
        for source in sources:
            name = clean_name(stem if source == staging else source.name)
            if not name:
                raise ModError("A mod folder in the archive has an unusable name.")
            if name.lower() in builtin:
                skipped.append(name)
                continue
            if name.lower() in planned:
                raise ModError(
                    f"The archive contains {name!r} more than once, probably as alternative "
                    "versions. Upload only the one you want."
                )
            planned[name.lower()] = (source, name)
        installed, updated = [], []
        if loader:
            (updated if self.loader.install(loader) else installed).append("BepInEx mod loader")
        for key, (source, name) in planned.items():
            modinfo = _find_modinfo(source)
            if modinfo and modinfo.name != "ModInfo.xml":
                # Written on Windows, where case does not matter. It does here.
                modinfo.rename(source / "ModInfo.xml")
            root = self.settings.mods_dir
            old = [
                (parent, path)
                for parent in (self.settings.mods_dir, self.settings.disabled_mods_dir)
                for path in self._folders(parent)
                if path.name.lower() == key
            ]
            if old and all(parent == self.settings.disabled_mods_dir for parent, _ in old):
                root = self.settings.disabled_mods_dir  # an update must not switch a mod back on
            for _, path in old:
                self._discard(path)
            if source == staging:
                # The staging folder itself is the mod: move its contents, it is removed later.
                inner = Path(tempfile.mkdtemp(prefix="mod-", dir=self.settings.tmp_dir))
                for entry in list(staging.iterdir()):
                    entry.rename(inner / entry.name)
                source = inner
            os.chmod(source, 0o755)
            source.rename(root / name)
            (updated if old else installed).append(name)
        return {"installed": installed, "updated": updated, "skipped": skipped}
