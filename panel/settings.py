"""Runtime settings, read once from the environment."""

from __future__ import annotations

import ipaddress
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

APP_ID = "294420"

# Loopback, RFC 1918, carrier-grade NAT (used by some VPNs), link-local and the IPv6 equivalents.
PRIVATE_NETS = (
    "127.0.0.0/8,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10,169.254.0.0/16,"
    "::1/128,fc00::/7,fe80::/10"
)


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be true or false, got {raw!r}")


def _int(name: str, default: int, low: int, high: int) -> int:
    raw = os.environ.get(name, "").strip()
    value = int(raw) if raw else default
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}, got {value}")
    return value


def _list(name: str, default: str) -> list[str]:
    raw = os.environ.get(name, "").strip() or default
    return [item.strip() for item in raw.split(",") if item.strip()]


@dataclass
class Settings:
    data_dir: Path = Path("/data")
    server_dir: Path = Path("/server")
    steamcmd_dist: Path = Path("/opt/steamcmd")
    listen_host: str = "0.0.0.0"
    listen_port: int = 8090
    game_port: int = 26900
    telnet_port: int = 8081
    branch: str = "public"
    update_on_start: bool = True
    auto_start: bool = True
    restart_on_crash: bool = True
    epic_services: bool = True
    stop_timeout: int = 90
    max_upload: int = 20480 * 1024**2
    max_unpacked: int = 40960 * 1024**2
    max_files: int = 200_000
    allowed_nets: list = field(
        default_factory=lambda: [ipaddress.ip_network(n) for n in PRIVATE_NETS.split(",")]
    )
    allowed_hosts: list[str] = field(default_factory=list)
    # Overridden by the tests, which use small stand-ins for these programs.
    game_command: list[str] | None = None
    steamcmd_command: list[str] | None = None
    bsdtar: str = "bsdtar"

    @classmethod
    def from_env(cls) -> "Settings":
        branch = os.environ.get("GAME_BRANCH", "").strip() or "public"
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", branch):
            raise ValueError(f"GAME_BRANCH is not a valid Steam branch name: {branch!r}")
        return cls(
            game_port=_int("GAME_PORT", 26900, 1024, 65533),
            branch=branch,
            update_on_start=_bool("UPDATE_ON_START", True),
            auto_start=_bool("AUTO_START", True),
            restart_on_crash=_bool("RESTART_ON_CRASH", True),
            epic_services=_bool("EPIC_SERVICES", True),
            stop_timeout=_int("STOP_TIMEOUT", 90, 5, 3600),
            max_upload=_int("MAX_UPLOAD_MB", 20480, 1, 1_000_000) * 1024**2,
            max_unpacked=_int("MAX_UNPACKED_MB", 40960, 1, 1_000_000) * 1024**2,
            allowed_nets=[
                ipaddress.ip_network(n) for n in _list("PANEL_ALLOWED_NETWORKS", PRIVATE_NETS)
            ],
            allowed_hosts=[h.lower() for h in _list("PANEL_ALLOWED_HOSTS", "")],
        )

    @property
    def game_dir(self) -> Path:
        return self.server_dir / "7dtd"

    @property
    def steamcmd_dir(self) -> Path:
        return self.server_dir / "steamcmd"

    @property
    def home_dir(self) -> Path:
        return self.server_dir / "home"

    @property
    def user_data(self) -> Path:
        return self.data_dir / "userdata"

    @property
    def mods_dir(self) -> Path:
        return self.data_dir / "mods"

    @property
    def loader_dir(self) -> Path:
        return self.data_dir / "loader"

    @property
    def disabled_mods_dir(self) -> Path:
        return self.data_dir / "mods-disabled"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    @property
    def config_file(self) -> Path:
        return self.data_dir / "config" / "serverconfig.xml"

    def make_dirs(self) -> None:
        for path in (
            self.server_dir,
            self.game_dir,
            self.home_dir,
            self.user_data,
            self.mods_dir,
            self.loader_dir,
            self.disabled_mods_dir,
            self.tmp_dir,
            self.config_file.parent,
        ):
            path.mkdir(parents=True, exist_ok=True)
        # The game would load mods from here too, but some only work from the game folder.
        other = self.user_data / "Mods"
        if other.is_dir():
            for mod in other.iterdir():
                if mod.is_dir() and not (self.mods_dir / mod.name).exists():
                    mod.rename(self.mods_dir / mod.name)
