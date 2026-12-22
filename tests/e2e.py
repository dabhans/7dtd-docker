"""End-to-end test against the running container and the real game. See full-test.yml."""

import io
import json
import subprocess
import time
import urllib.request
import zipfile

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
for action, key in (("admin", "admins"), ("whitelist", "whitelist"), ("ban", "bans")):
    print(call(f"players/{action}", {"player": steam, "reason": "just a test"}))
    time.sleep(2)
    assert [e["id"] for e in call("players")[key]] == [steam], call("players")
    print(call(f"players/un{action}", {"player": steam}))
    time.sleep(2)
    assert call("players")[key] == []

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

# Backup, then change something, then restore
call("backups", b"")
wait_for("running", 10)
(backup,) = call("backups")["backups"]
print(backup)
assert backup["server_name"] == "Panel test server" and backup["game_version"] == status["version"]
call("mods/delete", {"folder": "PanelTestMod"})
call("config", {"values": {"ServerName": "Something else"}}, "PUT")
call("backups/restore", {"file": backup["file"]})
wait_for("running", 10)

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
print("All good.")
