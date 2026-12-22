import os

import pytest
from test_mods import MODINFO, make_zip, upload
from test_server import post, wait_for

UL_LIKE = {
    "BepInEx/core/BepInEx.Preloader.dll": b"MZ",
    "BepInEx/config/BepInEx.cfg": "shipped",
    "BepInEx/patchers/BepInEx.MultiFolderLoader.dll": b"MZ",
    "doorstop_libs/libdoorstop_x64.so": b"ELF",
    "doorstop_config.ini": "[MultiFolderLoader]\nbaseDir = Mods/\n",
    "winhttp.dll": b"MZ",
    "run_bepinex.sh": "#!/bin/sh\n",
    "README.md": "hi",
    "Mods/Overhaul/ModInfo.xml": MODINFO.format("Overhaul"),
}
links = pytest.mark.skipif(os.name == "nt", reason="needs symlinks")


async def settings_of(client):
    data = await (await client.get("/api/config")).json()
    return data, {s["name"]: s for s in data["settings"]}


async def test_install_switch_delete(make_client, settings):
    client = await make_client()
    status, result = await upload(client, make_zip(UL_LIKE))
    assert (status, result["installed"]) == (200, ["BepInEx mod loader", "Overhaul"])
    names = {p.name for p in settings.loader_dir.iterdir()}
    assert names == {"BepInEx", "doorstop_libs", "doorstop_config.ini", ".changed"}
    loader = client.app["loader"]
    assert loader.active and loader.environment()["LD_PRELOAD"].endswith("libdoorstop_x64.so")

    # An update replaces the loader but keeps its settings.
    (settings.loader_dir / "BepInEx" / "config" / "BepInEx.cfg").write_text("mine")
    (settings.loader_dir / "BepInEx" / "old.dll").write_text("x")
    status, result = await upload(client, make_zip(UL_LIKE))
    assert result["updated"] == ["BepInEx mod loader", "Overhaul"]
    assert (settings.loader_dir / "BepInEx" / "config" / "BepInEx.cfg").read_text() == "mine"
    assert not (settings.loader_dir / "BepInEx" / "old.dll").exists()

    assert (await post(client, "loader/disable"))[0] == 200
    assert loader.installed and not loader.active and loader.environment() == {} and loader.arguments() == []
    assert (await post(client, "loader/enable"))[0] == 200
    assert loader.active
    assert (await post(client, "loader/delete"))[0] == 200
    assert (await (await client.get("/api/mods")).json())["loader"] == {"installed": False, "active": False}
    assert (await post(client, "loader/enable"))[0] == 400


async def test_windows_only_loader_is_refused(make_client, settings):
    client = await make_client()
    files = {k: v for k, v in UL_LIKE.items() if not k.endswith(".so")}
    status, result = await upload(client, make_zip(files))
    assert status == 400 and "Windows only" in result["error"]
    assert list(settings.mods_dir.iterdir()) == [] and not client.app["loader"].installed


async def test_mod_settings_follow_the_loader(make_client, settings):
    client = await make_client()
    pasted = '''<!-- from the guide --> <property name="ModOnly" value="16"/> <!-- hours -->
        <property name="EACEnabled" value="false"/>
        <property name="OnOff" value="True" />'''
    status, result = await post(client, "config/extra/add", text=pasted)
    assert (status, result) == (200, {"added": ["ModOnly", "EACEnabled", "OnOff"]})
    data, found = await settings_of(client)
    assert not data["extras_active"]
    assert found["EACEnabled"]["value"] == "false" and not found["EACEnabled"].get("extra")
    assert found["ModOnly"]["extra"] and found["ModOnly"]["type"] == "int" and found["OnOff"]["type"] == "bool"

    # Without the loader the game must not see them, or it refuses to start.
    assert "ModOnly" not in settings.config_file.read_text()
    await upload(client, make_zip(UL_LIKE))
    client.app["config"].prepare()
    assert '<property name="ModOnly" value="16"/>' in settings.config_file.read_text()
    response = await client.put("/api/config", json={"values": {"ModOnly": "20"}})
    assert response.status == 200 and 'name="ModOnly" value="20"' in settings.config_file.read_text()
    await post(client, "loader/disable")
    assert client.app["config"].prepare() == []
    assert "ModOnly" not in settings.config_file.read_text()
    assert (await settings_of(client))[1]["ModOnly"]["value"] == "20"

    assert (await post(client, "config/extra/remove", name="ModOnly"))[0] == 200
    assert "ModOnly" not in (await settings_of(client))[1]
    for text in ("nothing here", '<property name="a b" value="1"/>', '<property name="TelnetPassword" value="x"/>'):
        assert (await post(client, "config/extra/add", text=text))[0] == 400
    assert (await post(client, "config/extra/remove", name="Nope"))[0] == 400


async def test_old_mods_folder_is_moved(settings):
    old = settings.user_data / "Mods" / "ByHand"
    old.mkdir(parents=True)
    settings.make_dirs()
    assert (settings.mods_dir / "ByHand").is_dir() and not old.exists()


async def test_restoring_a_backup_from_before_the_mods_folder_moved(make_client, settings):
    client = await make_client()
    store = client.app["backups"]
    (settings.user_data / "Mods" / "Old").mkdir(parents=True)
    name = store.create({"server_name": "x"}, lambda share: None)
    settings.make_dirs()
    (settings.mods_dir / "Newer").mkdir()
    store.restore(name, lambda share: None)
    assert [p.name for p in settings.mods_dir.iterdir()] == ["Old"]


@links
async def test_the_game_gets_the_loader_and_the_mods(make_client, settings):
    mono = settings.game_dir / "7DaysToDieServer_Data" / "MonoBleedingEdge" / "etc" / "mono"
    mono.mkdir(parents=True)
    (mono / "config").write_text("<configuration>\n</configuration>\n")
    client = await make_client()
    del UL_LIKE["doorstop_libs/libdoorstop_x64.so"]
    UL_LIKE["libdoorstop.so"] = b""  # the linker only warns about a file it cannot preload
    await upload(client, make_zip(UL_LIKE))
    await post(client, "config/extra/add", text='<property name="ModOnly" value="1"/>')
    await post(client, "server/start")
    status = await wait_for(client, "running")
    assert not status["restart_needed"]
    output = (await post(client, "command", command="env"))[1]["output"]
    assert output[0].endswith("BepInEx/core/BepInEx.Preloader.dll -noeac")
    assert output[1] == "mods 0_TFP_Harmony,Overhaul"
    assert (settings.game_dir / "BepInEx").is_symlink() and "libdl.so.2" in (mono / "config").read_text()
    # What the mod writes in its own folder is no reason for a restart.
    (settings.mods_dir / "Overhaul" / "ModSettings.ini").write_text("x")
    assert not (await wait_for(client, "running"))["restart_needed"]

    await post(client, "loader/disable")
    await post(client, "mods/disable", folder="Overhaul")
    assert (await wait_for(client, "running"))["restart_needed"]
    await post(client, "server/restart")
    await wait_for(client, "running")
    output = (await post(client, "command", command="env"))[1]["output"]
    assert output == ["none ", "mods 0_TFP_Harmony"]
    assert not (settings.game_dir / "BepInEx").exists() and "libdl" not in (mono / "config").read_text()


async def test_the_reason_for_a_failed_start_is_shown(make_client, settings):
    settings.restart_on_crash = False
    client = await make_client()
    client.app["config"].prepare()
    text = settings.config_file.read_text()
    # As if the loader were active but the mod that knows the setting were gone.
    client.app["config"].prepare = lambda: []
    settings.config_file.write_text(text.replace("</ServerSettings>", '<property name="ModOnly" value="1"/></ServerSettings>'))
    await post(client, "server/start")
    status = await wait_for(client, "crashed")
    assert "Unknown config option: ModOnly" in status["message"]
