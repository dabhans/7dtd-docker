"""End-to-end test against the running container and the real game. See full-test.yml."""

import io
import json
import os
import subprocess
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

URL = "http://127.0.0.1:8090/api/"


def call(path, data=None, method=None, headers=None):
    body = data if isinstance(data, bytes) or data is None else json.dumps(data).encode()
    request = urllib.request.Request(URL + path, body, {"X-Panel-Request": "1", **(headers or {})}, method=method)
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def command(text):
    output = call("command", {"command": text})["output"]
    print(f"> {text}", *output, sep="\n    ", flush=True)
    return "\n".join(output)


def docker(*args, check=True):
    result = subprocess.run(["docker", *args], capture_output=True, text=True, check=check)
    return result.stdout + result.stderr


def wait_for(state, minutes):
    end, shown = time.time() + minutes * 60, None
    while time.time() < end:
        try:
            status = call("status")
        except OSError:
            time.sleep(2)
            continue
        if (now := (status["state"], status["message"].split(",")[0])) != shown:
            shown = now
            print(time.strftime("%X"), status["state"], status["message"], flush=True)
        if status["state"] == state and not status["busy"]:
            return status
        assert status["state"] not in ("crashed", "error"), status
        time.sleep(2)
    raise SystemExit(f"Timed out waiting for {state}: {status}")


status = wait_for("running", 40)
print(json.dumps(status, indent=1))
assert status["version"].startswith("V ") and status["build"] and not status["restart_needed"]
assert status["usage"]["memory"] > 500e6
branch = os.environ.get("GAME_BRANCH", "public")
assert status["branch"] == branch and (branch == "public" or status["version"].startswith(f"V {branch[1:]}")), status

# Hardening
assert docker("exec", "7dtd", "id", "-u").strip() == "1000"
proc = docker("exec", "7dtd", "cat", "/proc/1/status")
assert "CapEff:\t0000000000000000" in proc and "NoNewPrivs:\t1" in proc
print(docker("port", "7dtd"))
listening = docker("exec", "7dtd", "cat", "/proc/net/tcp")
assert "0100007F:1F91" in listening and "00000000:1F91" not in listening, "telnet must listen on loopback only"

# Settings, console and mods
command("version")
for topic in (
    "settime", "weather", "spawnwandering", "setgamepref", "give", "sayplayer", "ban", "admin", "whitelist",
):  # fmt: skip
    command(f"help {topic}")
for text in (
    "getsandboxoptions", "say \"Hello there\"", "saveworld", "spawnairdrop", "killall",
):  # fmt: skip
    command(text)

steam = "Steam_76561198021925107"
for action, key in (("admin", "admins"), ("ban", "bans")):
    print(call(f"players/{action}", {"player": steam, "reason": "just a test"}))
    time.sleep(2)
    assert [e["id"] for e in call("players")[key]] == [steam], call("players")
    print(call(f"players/un{action}", {"player": steam}))
    time.sleep(2)
    assert call("players")[key] == []

# The whitelist, and the off switch that the panel adds to it
group = "103582791434672565"
command(f'whitelist addgroup {group} "A group"')
time.sleep(2)
print(call("whitelist/add", {"player": steam, "name": "Some 'one"}))
before = call("players")["whitelist"]
assert before["on"] and {(e["id"], e["name"], e["group"]) for e in before["entries"]} == {
    (steam, "Some 'one", False), (group, "A group", True),
}, before  # fmt: skip
print(call("whitelist/off", {}))
assert "whitelist only mode not enabled" in command("whitelist list")
after = call("players")["whitelist"]
assert not after["on"] and [e["id"] for e in after["entries"]] == [e["id"] for e in before["entries"]], after
print(call("whitelist/on", {}))
assert "Whitelist only mode active" in command("whitelist list")
assert call("players")["whitelist"] == before
for entry in (steam, group):
    print(call("whitelist/remove", {"player": entry}))
assert call("players")["whitelist"] == {"on": False, "entries": []}

# What the World page relies on
command("settime 12 14 30")
assert "Day 12, 14:3" in command("gettime")
for text in ("spawnwandering h", "weather Rain 1", "weather Fog 0.5", "weather defaults"):
    command(text)
assert "GamePref.XPMultiplier = 100" in command("getgamepref")
command("setgamepref XPMultiplier 200")
assert "= 200" in command("getgamepref XPMultiplier")

buffer = io.BytesIO()
with zipfile.ZipFile(buffer, "w") as archive:
    archive.writestr(
        "PanelTestMod/modinfo.xml",
        '<?xml version="1.0" encoding="UTF-8"?><xml><Name value="PanelTestMod"/><DisplayName value="Panel test"/>'
        '<Version value="1.2.3"/><Author value="x"/><Description value="d"/><Website value=""/></xml>',
    )
print(call("mods", buffer.getvalue(), headers={"X-Filename": "PanelTestMod.zip"}))
call("config", {"values": {"ServerName": "Panel test server", "ServerMaxPlayerCount": "4"}}, "PUT")
assert call("status")["restart_needed"]
call("server/restart", b"")
wait_for("running", 10)
assert "PanelTestMod: 1.2.3" in command("version")
assert not call("status")["restart_needed"]
assert "= 100" in command("getgamepref XPMultiplier"), "the page says a restart undoes this"

# An overhaul with the BepInEx loader, packed like Undead Legacy, including the same loader release
RELEASES = "https://github.com/BepInEx/"
work = Path(tempfile.mkdtemp())
libs = work / "libs"
libs.mkdir()
docker("cp", "7dtd:/server/7dtd/7DaysToDieServer_Data/Managed", str(work))
for name in ("UnityEngine.dll", "UnityEngine.CoreModule.dll"):
    (work / "Managed" / name).rename(libs / name)
with urllib.request.urlopen(RELEASES + "BepInEx/releases/download/v5.4.23.5/BepInEx_linux_x64_5.4.23.5.zip") as reply:
    bepinex = zipfile.ZipFile(io.BytesIO(reply.read()))
for name in ("BepInEx.dll", "0Harmony.dll"):
    (libs / name).write_bytes(bepinex.read(f"BepInEx/core/{name}"))
build = ["dotnet", "build", "-c", "Release", "-o", str(work / "out"), f"-p:Libs={libs}", "tests/plugin"]
subprocess.run(build, check=True)
finder = "BepInEx.MultiFolderLoader"
with urllib.request.urlopen(f"{RELEASES}{finder}/releases/download/v1.3.1/{finder}.dll") as reply:
    finder_dll = reply.read()
buffer = io.BytesIO()
with zipfile.ZipFile(buffer, "w") as archive:
    for name in bepinex.namelist():
        if name.startswith("BepInEx/") and not name.endswith("/"):
            archive.writestr(name, bepinex.read(name))
    archive.writestr("doorstop_libs/libdoorstop_x64.so", bepinex.read("libdoorstop.so"))
    archive.writestr("doorstop_config.ini", "[MultiFolderLoader]\nbaseDir = Mods/\n")
    archive.writestr(f"BepInEx/patchers/{finder}.dll", finder_dll)
    archive.writestr(
        "Mods/Overhaul/ModInfo.xml",
        '<?xml version="1.0" encoding="UTF-8" ?>\n<xml>\n<Version value="9.9.9"/><Name value="Overhaul"/>'
        '<DisplayName value="Overhaul - Core Module"/><Author value="x"/><Website value="http://localhost"/>\n</xml>',
    )
    archive.write(work / "out" / "PanelPlugin.dll", "Mods/Overhaul/plugins/PanelPlugin.dll")
print(call("mods", buffer.getvalue(), headers={"X-Filename": "Overhaul.zip"}))


def log_since_start():
    return docker("logs", "7dtd").rpartition("Stopping the game server.")[2]


def mods_in_use():
    version, log = command("version"), log_since_start()
    print(*[line[:250] for line in log.splitlines() if any(word in line for word in ("BepInEx", "PanelPlugin", "Overhaul"))], sep="\n")
    assert "Overhaul: 9.9.9" in version
    assert "PanelPlugin started from /server/7dtd/Mods/Overhaul/plugins/PanelPlugin.dll" in log
    assert "PanelPlugin patched: yes" in log


def door():
    """What the game itself says about letting players in, some time after it is up."""
    time.sleep(20)
    answer = [line for line in log_since_start().splitlines() if "PanelPlugin door:" in line][-1]
    print(answer, "|", call("status")["message"], flush=True)
    return answer


call("server/restart", b"")
wait_for("running", 10)
mods_in_use()
if branch == "v2.6":
    # Epic Online Services refuse this version. The panel has to say so, and the option has to help.
    assert "still initializing" in door() and "EPIC_SERVICES=false" in call("status")["message"]
    os.environ["EPIC_SERVICES"] = "false"
    docker("compose", "up", "-d")
    wait_for("running", 15)
    mods_in_use()
assert "still initializing" not in (answer := door()) and "Allow" in answer
assert not call("status")["message"]
assert "libdl.so.2" in docker("exec", "7dtd", "cat", "/server/7dtd/7DaysToDieServer_Data/MonoBleedingEdge/etc/mono/config")

# A setting that no installed mod knows: the game does not start, and the panel says why.
call("config/extra/add", {"text": '<property name="NoModKnowsThis" value="1"/>'})
call("server/restart", b"")
for _ in range(120):
    time.sleep(1)
    if "NoModKnowsThis" in (message := call("status")["message"]):
        break
print(message)
print(*log_since_start().splitlines()[-25:], sep="\n")
assert "NoModKnowsThis" in message
call("config/extra/remove", {"name": "NoModKnowsThis"})
wait_for_recovery = time.time() + 300
while call("status")["state"] != "running" and time.time() < wait_for_recovery:
    time.sleep(2)
mods_in_use()

# Without the loader the mod's code must not run.
call("loader/disable", b"")
call("server/restart", b"")
wait_for("running", 10)
assert "PanelPlugin started" not in log_since_start()
assert not docker("exec", "7dtd", "find", "/server/7dtd", "-maxdepth", "1", "-type", "l")
call("loader/enable", b"")

# Backup, then change something, then restore
call("backups", b"")
wait_for("running", 10)
(backup,) = call("backups")["backups"]
print(backup)
assert backup["server_name"] == "Panel test server" and backup["game_version"] == status["version"]
call("mods/delete", {"folder": "PanelTestMod"})
call("loader/delete", b"")
call("config", {"values": {"ServerName": "Something else"}}, "PUT")
call("backups/restore", {"file": backup["file"]})
wait_for("running", 10)

# Wipe: the world starts over, with admins kept
(save,) = call("world/saves")["saves"]
command("settime 40 12 00")
command("admin add Steam_76561198021925107 0")
command("saveworld")
time.sleep(3)
call("world/wipe", {"confirm": "DELETE", "saves": [save], "backup": False})
wait_for("running", 10)
print(command("gettime"))
assert "Day 1," in command("gettime")
assert [entry["id"] for entry in call("players")["admins"]] == ["Steam_76561198021925107"]

# Stopping the container saves the world, and everything is still there afterwards.
started = time.time()
docker("compose", "stop")
print(f"Stopped in {time.time() - started:.0f} s")
assert docker("inspect", "-f", "{{.State.ExitCode}}", "7dtd").strip() == "0"
log = docker("logs", "--tail", "400", "7dtd")
assert "The game server has stopped." in log and "sending SIG" not in log
docker("compose", "up", "-d")
wait_for("running", 15)
assert "PanelTestMod: 1.2.3" in command("version")
values = {s["name"]: s["value"] for s in call("config")["settings"]}
assert values["ServerName"] == "Panel test server"
mods_in_use()
print("All good.")
