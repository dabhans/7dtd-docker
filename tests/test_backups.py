import io
import json
import tarfile

import pytest
from test_server import log_text, post, wait_for

from panel.backups import FOLDERS, BackupStore


def fill(settings, text):
    world = settings.user_data / "Saves" / "Navezgane" / "MyGame"
    world.mkdir(parents=True, exist_ok=True)
    (world / "main.ttw").write_text(text)
    mod = settings.mods_dir / "Mod"
    mod.mkdir(exist_ok=True)
    (mod / "ModInfo.xml").write_text(f'<xml><Name value="{text}"/></xml>')
    return world / "main.ttw"


async def backups(client):
    return (await (await client.get("/api/backups")).json())["backups"]


def make_tar(entries, manifest={"format": 1, "created": 1}):  # noqa: B006
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, content in [("backup.json", json.dumps(manifest)), *entries]:
            if isinstance(content, tarfile.TarInfo):
                tar.addfile(content)
                continue
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content.encode()))
    return buffer.getvalue()


async def upload(client, data, name="b.tar.gz"):
    response = await client.post("/api/backups/import", data=data, headers={"X-Filename": name})
    return response.status, await response.json()


async def test_move_to_another_server(make_client, settings):
    """Create, download, delete, import, restore: the whole trip, with the game running."""
    client = await make_client(boot=True)
    await wait_for(client, "running")
    save = fill(settings, "original")
    assert (await client.put("/api/config", json={"values": {"ServerName": "My Säker/Server"}})).status == 200

    assert (await post(client, "backups"))[0] == 202
    assert (await post(client, "backups"))[0] == 409
    await wait_for(client, "running")
    (backup,) = await backups(client)
    assert backup["server_name"] == "My Säker/Server" and backup["game_version"] == "V 3.5.0 (b16)"
    assert backup["file"].startswith("7dtd-My-S-ker-Server-") and backup["size"] > 100
    response = await client.get(f"/api/backups/{backup['file']}")
    assert "attachment" in response.headers["Content-Disposition"]
    data = await response.read()
    assert len(data) == backup["size"]
    assert (await post(client, "backups/delete", file=backup["file"]))[0] == 200
    assert await backups(client) == []

    fill(settings, "changed")
    (settings.mods_dir / "Newer").mkdir()
    await client.put("/api/config", json={"values": {"ServerName": "Other"}})
    status, result = await upload(client, data, "my backup.tar.gz")
    assert (status, result) == (200, {"file": "my-backup.tar.gz"})
    assert save.read_text() == "changed"
    assert (await post(client, "backups/restore", file="my-backup.tar.gz"))[0] == 202
    await wait_for(client, "running")
    assert save.read_text() == "original"
    assert not (settings.mods_dir / "Newer").exists()
    assert client.app["config"].value("ServerName") == "My Säker/Server"
    assert "Backup restored" in log_text(client)
    assert list(settings.tmp_dir.iterdir()) == [] and not (settings.data_dir / "restore-old").exists()


async def test_foreign_files_are_refused(make_client, settings):
    client = await make_client()
    save = fill(settings, "original")
    for data, name in (
        (b"junk", "b.tar.gz"), (b"", "b.tar.gz"), (make_tar([]), "b.zip"),
        (make_tar([], {"format": 2, "created": 1}), "b.tar.gz"), (make_tar([], []), "b.tar.gz"),
    ):  # fmt: skip
        assert (await upload(client, data, name))[0] == 400
    link = tarfile.TarInfo("userdata/link")
    link.type, link.linkname = tarfile.SYMTYPE, "/etc"
    good = make_tar([("userdata/a", "x" * 5000)])
    for data in (
        make_tar([("userdata/../../evil", "x")]), make_tar([("/etc/evil", "x")]), make_tar([("tmp/evil", "x")]),
        make_tar([("x", link)]), good[: len(good) - 20],
    ):  # fmt: skip
        status, result = await upload(client, data)
        assert status == 200
        await post(client, "backups/restore", file=result["file"])
        status = await wait_for(client, "error")
        assert "backup" in status["message"], status
        assert save.read_text() == "original"
        assert not (settings.data_dir / "evil").exists() and not (settings.data_dir.parent / "evil").exists()
    assert list(settings.tmp_dir.iterdir()) == []


async def test_names_are_not_paths(make_client, settings):
    client = await make_client()
    (settings.data_dir / "secret.tar.gz").write_text("x")
    for name in ("../secret.tar.gz", "..", "", "nope.tar.gz"):
        assert (await post(client, "backups/delete", file=name))[0] == 400
        assert (await post(client, "backups/restore", file=name))[0] == 400
    assert (await client.get("/api/backups/..%2Fsecret.tar.gz")).status == 400
    assert (settings.data_dir / "secret.tar.gz").exists()


@pytest.mark.parametrize("steps", range(2 * len(FOLDERS)))
def test_interrupted_restore_is_rolled_back(settings, steps):
    """Cut the power after any number of renames: the old data must be back at the next start."""
    save = fill(settings, "original")
    root, parked, staging = settings.data_dir, settings.data_dir / "restore-old", settings.tmp_dir / "new"
    for folder in FOLDERS:
        (staging / folder).mkdir(parents=True)
    parked.mkdir()
    moves = [m for f in FOLDERS for m in ((root / f, parked / f), (staging / f, root / f))]
    for source, target in moves[: steps + 1]:
        source.rename(target)
    BackupStore(settings)
    assert save.read_text() == "original" and not parked.exists()
    assert all((root / f).is_dir() for f in FOLDERS)


def test_cancelled_backup_leaves_nothing(settings):
    fill(settings, "x")
    store = BackupStore(settings)
    store.cancelled.set()
    with pytest.raises(Exception, match="stopping"):
        store.create({"server_name": "x"}, lambda _: None)
    assert store.list() == [] and list(settings.tmp_dir.iterdir()) == []
