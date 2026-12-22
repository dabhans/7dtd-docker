import io
import os
import shutil
import subprocess
import tarfile
import zipfile

import pytest

MODINFO = (
    '<?xml version="1.0" encoding="UTF-8"?><xml><Name value="{0}"/><DisplayName value="The {0}"/>'
    '<Version value="1.2"/><Author value="Someone"/><Description value="A &lt;b&gt;test&lt;/b&gt;"/></xml>'
)
OLD_MODINFO = '<xml><ModInfo><Name value="{0}"/><Version value="0.1"/></ModInfo></xml>'


def make_zip(files: dict) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


async def upload(client, data, name="mod.zip"):
    response = await client.post("/api/mods", data=data, headers={"X-Filename": name})
    return response.status, await response.json()


async def installed(client):
    mods = (await (await client.get("/api/mods")).json())["mods"]
    return {mod["folder"]: mod for mod in mods if not mod["builtin"]}


async def test_install_disable_enable_delete(make_client, settings):
    client = await make_client()
    data = make_zip({"MyMod/ModInfo.xml": MODINFO.format("MyMod"), "MyMod/Config/items.xml": "<x/>", "MyMod/My.dll": b"MZ"})
    assert await upload(client, data) == (200, {"installed": ["MyMod"], "updated": [], "skipped": []})
    mod = (await installed(client))["MyMod"]
    assert mod["display_name"] == "The MyMod" and mod["enabled"] and mod["has_code"] and "error" not in mod
    assert mod["description"] == "A <b>test</b>"

    for action, enabled in (("disable", False), ("enable", True), ("disable", False)):
        assert (await client.post(f"/api/mods/{action}", json={"folder": "MyMod"})).status == 200
        assert (await installed(client))["MyMod"]["enabled"] is enabled
        assert (settings.mods_dir / "MyMod").exists() is enabled

    # An update keeps a disabled mod disabled and leaves no old files behind.
    status, result = await upload(client, make_zip({"MyMod/ModInfo.xml": MODINFO.format("MyMod")}))
    assert result["updated"] == ["MyMod"]
    mod = (await installed(client))["MyMod"]
    assert not mod["enabled"] and not mod["has_code"]

    assert (await client.post("/api/mods/delete", json={"folder": "MyMod"})).status == 200
    assert await installed(client) == {}
    assert list(settings.tmp_dir.iterdir()) == []


async def test_layouts(make_client, settings):
    client = await make_client()
    # Files at the top level: the archive's name becomes the folder name.
    await upload(client, make_zip({"modinfo.XML": OLD_MODINFO.format("Flat"), "Config/a.xml": "<x/>"}), "Flat Mod-1.0.zip")
    assert (settings.mods_dir / "Flat Mod-1.0" / "ModInfo.xml").is_file()
    assert (settings.mods_dir / "Flat Mod-1.0" / "Config" / "a.xml").is_file()
    # Several mods in a wrapper folder, one of which the game already has, one holding a nested copy.
    data = make_zip(
        {
            "Pack/Mods/A/ModInfo.xml": MODINFO.format("A"),
            "Pack/Mods/A/Extra/ModInfo.xml": MODINFO.format("Nested"),
            "Pack/Mods/B/ModInfo.xml": MODINFO.format("B"),
            "Pack/Mods/0_TFP_Harmony/ModInfo.xml": MODINFO.format("Harmony"),
            "Pack/readme.txt": "hello",
        }
    )
    status, result = await upload(client, data, "pack.zip")
    assert result == {"installed": ["A", "B"], "updated": [], "skipped": ["0_TFP_Harmony"]}
    # tar.gz
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        content = MODINFO.format("T").encode()
        info = tarfile.TarInfo("T/ModInfo.xml")
        info.size = len(content)
        tar.addfile(info, io.BytesIO(content))
    assert (await upload(client, buffer.getvalue(), "t.tar.gz"))[0] == 200
    assert set(await installed(client)) == {"Flat Mod-1.0", "A", "B", "T"}


@pytest.mark.skipif(not (shutil.which("7z") or os.name == "nt"), reason="needs a program that writes 7z")
async def test_7z(make_client, settings, tmp_path):
    (tmp_path / "Seven").mkdir()
    (tmp_path / "Seven" / "ModInfo.xml").write_text(MODINFO.format("Seven"))
    if os.name == "nt":
        create = [settings.bsdtar, "-a", "-cf", "seven.7z", "Seven"]
    else:
        create = ["7z", "a", "seven.7z", "Seven"]
    subprocess.run(create, cwd=tmp_path, check=True, stdout=subprocess.DEVNULL)
    client = await make_client()
    status, result = await upload(client, (tmp_path / "seven.7z").read_bytes(), "seven.7z")
    assert (status, result["installed"]) == (200, ["Seven"]), result


async def test_bad_archives(make_client, settings):
    client = await make_client()
    good = {"M/ModInfo.xml": MODINFO.format("M")}
    cases = [
        (b"not an archive", "x.zip", "could not be unpacked"),
        (make_zip({"readme.txt": "hi"}), "x.zip", "No ModInfo.xml"),
        (make_zip(good), "x.exe", "Unsupported"),
        (make_zip({"1/M/ModInfo.xml": "", "2/M/ModInfo.xml": ""}), "x.zip", "more than once"),
        (b"", "x.zip", "empty"),
    ]
    for data, name, message in cases:
        status, result = await upload(client, data, name)
        assert status == 400 and message in result["error"], result
    assert await installed(client) == {}
    assert list(settings.tmp_dir.iterdir()) == []


async def test_archive_cannot_write_outside(make_client, settings):
    client = await make_client()
    outside = settings.data_dir / "tmp" / "evil.txt"
    await upload(client, make_zip({"M/ModInfo.xml": MODINFO.format("M"), "../evil.txt": "x", "M/../../evil.txt": "x"}))
    assert not outside.exists() and not (settings.data_dir / "evil.txt").exists()
    # The uploaded file name is not a path either.
    await upload(client, make_zip({"ModInfo.xml": MODINFO.format("M")}), "..%2F..%2Fescape.zip")
    assert set(await installed(client)) <= {"M", "escape"}
    assert not (settings.data_dir / "escape").exists()


@pytest.mark.skipif(os.name == "nt", reason="needs symlinks")
async def test_links_are_refused(make_client, settings):
    client = await make_client()
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        content = MODINFO.format("L").encode()
        info = tarfile.TarInfo("L/ModInfo.xml")
        info.size = len(content)
        tar.addfile(info, io.BytesIO(content))
        link = tarfile.TarInfo("L/passwd")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        tar.addfile(link)
    status, result = await upload(client, buffer.getvalue(), "l.tar")
    assert status == 400 and "links" in result["error"]
    assert await installed(client) == {}


async def test_limits(make_client, settings):
    settings.max_unpacked = 5 * 1024**2
    client = await make_client()
    bomb = make_zip({"M/ModInfo.xml": MODINFO.format("M"), "M/zero": b"\0" * 20 * 1024**2})
    status, result = await upload(client, bomb)
    assert status == 400 and "limit" in result["error"]
    settings.max_upload = 1000
    assert (await upload(client, b"x" * 5000))[0] == 400
    assert list(settings.tmp_dir.iterdir()) == []


async def test_mod_names_are_not_paths(make_client, settings):
    client = await make_client()
    (settings.data_dir / "keep").mkdir()
    for folder in ("../../keep", "..", ".", "", str(settings.data_dir / "keep"), "0_TFP_Harmony", 5, None):
        response = await client.post("/api/mods/delete", json={"folder": folder})
        assert response.status == 400
    assert (settings.data_dir / "keep").exists()


async def test_modinfo_with_entities_is_not_parsed(make_client, settings):
    client = await make_client()
    evil = '<!DOCTYPE x [<!ENTITY a "aaaa">]><xml><Name value="&a;"/></xml>'
    assert (await upload(client, make_zip({"E/ModInfo.xml": evil})))[0] == 200
    assert "cannot be read" in (await installed(client))["E"]["error"]


