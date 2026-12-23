from test_backups import backups
from test_server import post, wait_for

GAME = "Navezgane/MyGame"


def fill(settings):
    """The stand-in game keeps its saves in Overhaul/Saves, like Undead Legacy does."""
    root = settings.user_data / "Overhaul" / "Saves"
    for save in (GAME, "Navezgane/Other", "Old World/MyGame"):
        (root / save / "Player").mkdir(parents=True, exist_ok=True)
        (root / save / "main.ttw").write_text("x")
    (root / "serveradmin.xml").write_text("<adminTools/>")
    vanilla = settings.user_data / "Saves" / "Navezgane" / "MyGame"
    vanilla.mkdir(parents=True, exist_ok=True)
    return root


def left(root):
    return sorted(f"{p.parent.name}/{p.name}" for p in root.glob("*/*") if p.is_dir())


async def test_wipe(make_client, settings):
    client = await make_client(boot=True)
    await wait_for(client, "running")
    root = fill(settings)
    saves = (await (await client.get("/api/world/saves")).json())["saves"]
    assert saves == [GAME]

    # Nothing happens without the word, or when the dialog showed another world.
    for data in ({}, {"confirm": "delete"}, {"confirm": "DELETE "}, {"confirm": True}):
        status, result = await post(client, "world/wipe", saves=saves, **data)
        assert status == 400 and "DELETE" in result["error"]
    assert (await post(client, "world/wipe", confirm="DELETE", saves=["Navezgane/Other"]))[0] == 400
    assert (await post(client, "world/wipe", confirm="DELETE"))[0] == 400
    assert len(left(root)) == 3

    assert (await post(client, "world/wipe", confirm="DELETE", saves=saves))[0] == 202
    await wait_for(client, "running")
    assert left(root) == ["Navezgane/Other", "Old World/MyGame"]
    assert (root / "serveradmin.xml").exists() and (settings.user_data / "Saves" / "Navezgane" / "MyGame").exists()
    assert list(settings.tmp_dir.iterdir()) == []

    # The backup that was made first brings it back.
    (backup,) = await backups(client)
    await post(client, "backups/restore", file=backup["file"])
    await wait_for(client, "running")
    assert (root / GAME / "main.ttw").exists()

    # Random worlds have their own names, and the backup can be left out.
    await client.put("/api/config", json={"values": {"GameWorld": "RWG"}})
    saves = (await (await client.get("/api/world/saves")).json())["saves"]
    assert saves == [GAME, "Old World/MyGame"]
    await post(client, "world/wipe", confirm="DELETE", saves=saves, backup=False)
    await wait_for(client, "running")
    assert left(root) == ["Navezgane/Other"] and len(await backups(client)) == 1
    status, result = await post(client, "world/wipe", confirm="DELETE", saves=[])
    assert status == 400 and "no saved world" in result["error"]


async def test_a_failed_backup_prevents_the_wipe(make_client, settings):
    client = await make_client(boot=True)
    await wait_for(client, "running")
    root = fill(settings)

    def fail(*_):
        raise OSError("disk full")

    client.app["backups"].create = fail
    await post(client, "world/wipe", confirm="DELETE", saves=[GAME])
    await wait_for(client, "running")
    assert GAME in left(root)
