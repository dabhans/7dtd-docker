from __future__ import annotations

import os
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from panel.app import create_app  # noqa: E402
from panel.loader import Loader  # noqa: E402
from panel.settings import Settings  # noqa: E402

HERE = Path(__file__).parent


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def settings(tmp_path):
    result = Settings(
        data_dir=tmp_path / "data",
        server_dir=tmp_path / "server",
        telnet_port=free_port(),
        stop_timeout=10,
        game_command=[sys.executable, str(HERE / "fake_game.py")],
        steamcmd_command=[sys.executable, str(HERE / "fake_steamcmd.py")],
        # Windows ships bsdtar as tar.exe, which lets the tests run there too.
        bsdtar=r"C:\Windows\System32\tar.exe" if os.name == "nt" else "bsdtar",
    )
    result.make_dirs()
    (result.game_dir / "serverconfig.xml").write_bytes((HERE / "serverconfig.xml").read_bytes())
    (result.game_dir / "Mods" / "0_TFP_Harmony").mkdir(parents=True)
    return result


@pytest.fixture(autouse=True)
def no_links_on_windows(monkeypatch):
    if os.name == "nt":  # needs a privilege there; the container is what counts
        monkeypatch.setattr(Loader, "link", lambda self: [])


@pytest.fixture
def make_client(settings, aiohttp_client):
    async def make(boot=False):
        client = await aiohttp_client(
            create_app(settings, boot=boot), headers={"X-Panel-Request": "1"}
        )
        return client

    return make
