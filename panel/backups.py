"""Backups that can be restored here or imported on another server.

A backup is a .tar.gz with a manifest and everything that makes the server yours: worlds, players,
admin and ban lists, settings and mods. The game itself is left out, because SteamCMD can always
download it again.

Restoring swaps whole folders. The current ones are parked in restore-old until the swap is
complete, so an interrupted restore is rolled back at the next start.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import tarfile
import tempfile
import threading
import time
from pathlib import Path, PurePosixPath
from typing import Callable

from .settings import Settings

MANIFEST = "backup.json"
FOLDERS = ("userdata", "mods", "mods-disabled", "loader", "config")
SUFFIX = ".tar.gz"
MARGIN = 1024**3  # leave some room for the game to keep saving


class BackupError(Exception):
    """A problem with a backup that should be shown to the user."""


class BackupStore:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.dir = settings.data_dir / "backups"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.cancelled = threading.Event()
        self._manifests: dict[tuple, dict] = {}
        self._parked = settings.data_dir / "restore-old"
        self._roll_back()

    # ---- listing ----------------------------------------------------------------------------

    def _files(self) -> list[Path]:
        return [p for p in self.dir.iterdir() if p.name.endswith(SUFFIX) and p.is_file() and not p.is_symlink()]

    def find(self, name: str) -> Path:
        # Matching against real directory entries means the name can never act as a path.
        for path in self._files():
            if path.name == name:
                return path
        raise BackupError(f"There is no backup called {name!r}.")

    def list(self) -> list[dict]:
        result = []
        for path in self._files():
            stat = path.stat()
            key = (path.name, stat.st_size, stat.st_mtime_ns)
            if key not in self._manifests:
                try:
                    self._manifests[key] = self.read_manifest(path)
                except BackupError as exc:
                    self._manifests[key] = {"error": str(exc)}
            result.append({"file": path.name, "size": stat.st_size, "modified": stat.st_mtime, **self._manifests[key]})
        return sorted(result, key=lambda b: b.get("created", b["modified"]), reverse=True)

    @staticmethod
    def read_manifest(path: Path) -> dict:
        try:
            with tarfile.open(path, "r:gz") as tar:
                member = tar.next()
                if member is None or member.name != MANIFEST or not member.isfile() or member.size > 65536:
                    raise ValueError
                data = json.loads(tar.extractfile(member).read())
            if data["format"] != 1:
                raise BackupError("This backup was made by a newer version of the panel.")
            return {
                "created": float(data["created"]),
                **{key: str(data.get(key, ""))[:200] for key in ("server_name", "world", "game_version")},
            }
        except (tarfile.TarError, OSError, EOFError, ValueError, KeyError, TypeError) as exc:
            raise BackupError("This file is not a backup made by this panel.") from exc

    def delete(self, name: str) -> None:
        self.find(name).unlink()

    def add(self, upload: Path, filename: str) -> str:
        """Take over an uploaded backup file."""
        self.read_manifest(upload)
        stem = re.sub(r"[^A-Za-z0-9._-]+", "-", filename.removesuffix(SUFFIX)).strip("-.")[:120] or "imported"
        name, number = f"{stem}{SUFFIX}", 1
        while (self.dir / name).exists():
            number += 1
            name = f"{stem}-{number}{SUFFIX}"
        upload.rename(self.dir / name)
        return name

    # ---- creating ---------------------------------------------------------------------------

    def _check(self) -> None:
        if self.cancelled.is_set():
            raise BackupError("Interrupted because the container is stopping.")

    def create(self, info: dict, progress: Callable[[float], None]) -> str:
        root = self.settings.data_dir
        paths = [root / name for name in FOLDERS]
        for folder in FOLDERS:
            for base, dirs, files in os.walk(root / folder):
                paths += [Path(base, name) for name in sorted(dirs) + sorted(files)]
        total = sum(p.lstat().st_size for p in paths if p.is_file()) or 1
        done = 0

        def portable(member: tarfile.TarInfo) -> tarfile.TarInfo | None:
            if not (member.isfile() or member.isdir()):
                return None
            member.uid = member.gid = 0
            member.uname = member.gname = ""
            return member

        now = time.time()
        label = re.sub(r"[^A-Za-z0-9]+", "-", info.get("server_name", "")).strip("-")[:40] or "server"
        name = f"7dtd-{label}-{time.strftime('%Y-%m-%d-%H%M%S', time.localtime(now))}{SUFFIX}"
        handle, temporary = tempfile.mkstemp(prefix="backup-", dir=self.settings.tmp_dir)
        try:
            with os.fdopen(handle, "wb") as out:
                with tarfile.open(fileobj=out, mode="w:gz", compresslevel=3, dereference=False) as tar:
                    manifest = json.dumps({"format": 1, "created": now, **info}).encode()
                    member = tarfile.TarInfo(MANIFEST)
                    member.size, member.mtime = len(manifest), int(now)
                    tar.addfile(member, io.BytesIO(manifest))
                    for path in paths:
                        self._check()
                        tar.add(path, path.relative_to(root).as_posix(), recursive=False, filter=portable)
                        done += path.lstat().st_size if path.is_file() else 0
                        progress(done / total)
                out.flush()
                os.fsync(out.fileno())
            os.chmod(temporary, 0o644)
            os.rename(temporary, self.dir / name)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
        return name

    # ---- restoring --------------------------------------------------------------------------

    def restore(self, name: str, progress: Callable[[float], None]) -> None:
        source = self.find(name)
        self.read_manifest(source)
        staging = Path(tempfile.mkdtemp(prefix="restore-", dir=self.settings.tmp_dir))
        try:
            self._unpack(source, staging, progress)
            for folder in FOLDERS:
                (staging / folder).mkdir(exist_ok=True)
            self._check()
            self._swap(staging)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        self.settings.make_dirs()

    def _unpack(self, source: Path, staging: Path, progress: Callable[[float], None]) -> None:
        room = shutil.disk_usage(staging).free - MARGIN
        size = source.stat().st_size or 1
        try:
            with open(source, "rb") as raw, tarfile.open(fileobj=raw, mode="r:gz") as tar:
                for member in tar:
                    self._check()
                    if member.name == MANIFEST:
                        continue
                    if PurePosixPath(member.name).parts[:1] not in {(f,) for f in FOLDERS}:
                        raise BackupError(f"The backup contains something unexpected: {member.name[:200]!r}")
                    if not (member.isfile() or member.isdir()):
                        raise BackupError("The backup contains links or special files, which are not allowed.")
                    room -= member.size
                    if room < 0:
                        raise BackupError("There is not enough disk space to restore this backup.")
                    # The data filter refuses absolute paths and "..", and drops owners and odd modes.
                    tar.extract(member, staging, filter="data")
                    progress(raw.tell() / size)
        except (tarfile.TarError, EOFError, ValueError) as exc:
            raise BackupError(f"The backup is damaged: {exc}") from exc

    def _swap(self, staging: Path) -> None:
        root = self.settings.data_dir
        self._parked.mkdir()
        try:
            for folder in FOLDERS:
                (root / folder).rename(self._parked / folder)
                (staging / folder).rename(root / folder)
        except BaseException:
            self._roll_back()
            raise
        # This rename completes the restore. Until here, a restart brings the old data back.
        done = Path(tempfile.mkdtemp(prefix="replaced-", dir=self.settings.tmp_dir))
        self._parked.rename(done / "old")
        shutil.rmtree(done, ignore_errors=True)

    def _roll_back(self) -> None:
        if not self._parked.is_dir():
            return
        root = self.settings.data_dir
        for folder in FOLDERS:
            if (self._parked / folder).is_dir():
                if (root / folder).exists():
                    aside = Path(tempfile.mkdtemp(prefix="unfinished-", dir=self.settings.tmp_dir))
                    (root / folder).rename(aside / folder)
                (self._parked / folder).rename(root / folder)
        self._parked.rmdir()
