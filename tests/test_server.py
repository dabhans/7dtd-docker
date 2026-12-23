import asyncio
import json
import os

import pytest

from panel.settings import Settings
from panel.telnet import ConsoleError, clean_command, quote


async def wait_for(client, state, seconds=20):
    for _ in range(seconds * 10):
        status = await (await client.get("/api/status")).json()
        if status["state"] == state and not status["busy"]:
            return status
        await asyncio.sleep(0.1)
    raise AssertionError(f"still {status['state']}: {status['message']}")


async def post(client, path, **data):
    response = await client.post(f"/api/{path}", json=data)
    return response.status, await response.json()


def log_text(client):
    return "\n".join(line["text"] for line in client.app["supervisor"].lines)


async def test_lifecycle(make_client):
    client = await make_client(boot=True)
    status = await wait_for(client, "running")
    assert status["version"] == "V 3.5.0 (b16)" and not status["restart_needed"]
    assert "Waiting for user info...OK" in log_text(client)
    assert "Success! App '294420'" in log_text(client) and "Shader" not in log_text(client)

    assert await post(client, "command", command="hello") == (200, {"output": ["You said hello"]})
    assert (await post(client, "command", command="a\nshutdown"))[0] == 409
    assert (await post(client, "server/start"))[0] == 202

    result = await (await client.get("/api/players")).json()
    player = result["players"][0]
    assert player["name"] == "Bob, the <b>builder</b>" and player["level"] == "7"
    assert player["platform_id"] == "Steam_76561198021925107"
    assert "Executing command 'lp'" not in log_text(client)

    await wait_for(client, "running")
    first = client.app["supervisor"].proc.pid
    assert (await post(client, "server/restart"))[0] == 202
    assert (await post(client, "server/restart"))[0] == 409
    await wait_for(client, "running")
    assert client.app["supervisor"].proc.pid != first
    assert "saved and stopped" in log_text(client)

    # Typing "shutdown" is a stop, not a crash.
    assert (await post(client, "command", command="shutdown"))[0] == 200
    assert not (await wait_for(client, "stopped"))["running"]
    assert "on its own" not in log_text(client)
    assert (await post(client, "command", command="version"))[0] == 409


async def test_changes_ask_for_a_restart(make_client):
    client = await make_client(boot=True)
    await wait_for(client, "running")
    response = await client.put("/api/config", json={"values": {"ServerMaxPlayerCount": "12"}})
    assert response.status == 200
    assert (await wait_for(client, "running"))["restart_needed"]
    await post(client, "server/restart")
    assert not (await wait_for(client, "running"))["restart_needed"]


async def test_crash_loop_ends(make_client, settings, monkeypatch):
    real_sleep = asyncio.sleep
    monkeypatch.setattr("panel.supervisor.asyncio.sleep", lambda s: real_sleep(min(s, 0.05)))
    client = await make_client()
    await client.put("/api/config", json={"values": {"ServerName": "crash"}})
    await post(client, "server/start")
    for _ in range(200):
        await real_sleep(0.1)
        if "not restarted" in client.app["supervisor"].message:
            break
    assert log_text(client).count("exited on its own (code 3)") == 3
    assert client.app["supervisor"].state == "crashed"


async def test_a_server_that_will_not_stop_is_ended(make_client, settings):
    settings.stop_timeout = 1
    client = await make_client()
    await client.put("/api/config", json={"values": {"ServerName": "deaf"}})
    await post(client, "server/start")
    await wait_for(client, "running")
    await post(client, "server/stop")
    await wait_for(client, "stopped")
    assert "sending SIGTERM" in log_text(client)


async def test_failed_update_still_starts_an_installed_server(make_client, settings, monkeypatch):
    real_sleep = asyncio.sleep
    monkeypatch.setattr("panel.supervisor.asyncio.sleep", lambda s: real_sleep(min(s, 0.05)))
    settings.steamcmd_command = [settings.game_command[0], "-c", "raise SystemExit(8)"]
    client = await make_client(boot=True)
    await wait_for(client, "running")
    assert "Update failed" in log_text(client)


async def test_full_disk_is_explained(make_client, settings):
    message = "Error! App '294420' state is 0x202 after update job."
    settings.steamcmd_command = [settings.game_command[0], "-c", f"print({message!r})"]
    client = await make_client()
    await post(client, "server/update")
    status = await wait_for(client, "error")
    assert "not enough disk space" in status["message"] and "attempt 2" not in log_text(client)


async def test_log_stream(make_client):
    client = await make_client()
    supervisor = client.app["supervisor"]
    supervisor.emit("panel", "first")
    async with client.get("/api/log") as response:
        assert response.content_type == "text/event-stream"
        await response.content.readline()
        assert json.loads((await response.content.readline())[6:])["text"] == "first"
        supervisor.emit("game", "second")
        await response.content.readline()
        await response.content.readline()
        assert json.loads((await response.content.readline())[6:])["text"] == "second"


async def test_player_actions_cannot_inject_commands(make_client):
    client = await make_client(boot=True)
    await wait_for(client, "running")
    steam = "Steam_76561198021925107"
    cases = {
        "kick": ({"reason": 'be "nice"\n'}, f"kick {steam} \"be 'nice''\""),
        "ban": ({"amount": 2, "unit": "weeks"}, f'ban add {steam} 2 weeks "No reason given"'),
        "unban": ({}, f"ban remove {steam}"),
        "admin": ({}, f"admin add {steam} 0"),
        "whitelist": ({}, f"whitelist add {steam}"),
    }
    for action, (data, expected) in cases.items():
        assert await post(client, f"players/{action}", player=steam, **data) == (200, {"output": [f"You said {expected}"]})
    for player in ("a b", "1; shutdown", "Steam_1\nshutdown", "", 7):
        assert (await post(client, "players/kick", player=player))[0] == 400
    assert (await post(client, "players/ban", player=steam, amount=True))[0] == 400
    assert (await post(client, "players/ban", player=steam, unit="days 1"))[0] == 400


async def test_config(make_client, settings):
    client = await make_client()

    async def config():
        return {s["name"]: s for s in (await (await client.get("/api/config")).json())["settings"]}

    before = await config()
    assert before["ServerName"]["section"] == "Server representation"
    assert before["ServerPort"]["locked"] and before["EACEnabled"]["type"] == "bool"
    assert [o["value"] for o in before["PlayerKillingMode"]["options"]] == ["0", "1", "2", "3"]
    assert before["PlayerKillingMode"]["options"][3]["label"] == "Kill Everyone"
    assert before["LandClaimDecayMode"]["options"][2]["label"].startswith("None (Full protection")
    assert before["Region"]["suggestions"] == ["NorthAmericaEast", "Europe", "Asia"]
    assert before["GameWorld"]["suggestions"][0] == "RWG"

    name = "Bob's \"best\" <server> & more"
    assert (await client.put("/api/config", json={"values": {"ServerName": name}})).status == 200
    assert (await config())["ServerName"]["value"] == name
    text = settings.config_file.read_text("utf-8")
    assert "<!-- Maximum Concurrent Players -->" in text and 'name="UserDataFolder"' in text

    for values in (
        {"Nope": "1"}, {"ServerPort": "1"}, {"TelnetPassword": "x"}, {"ServerName": "a\nb"},
        {"ServerName": 5}, {"EACEnabled": "maybe"}, {"ServerMaxPlayerCount": "many"},
    ):  # fmt: skip
        assert (await client.put("/api/config", json={"values": values})).status == 400

    # A game update that drops one setting and adds another.
    shipped = settings.game_dir / "serverconfig.xml"
    shipped.write_text(shipped.read_text("utf-8").replace("ServerMaxPlayerCount", "BrandNew"), "utf-8")
    notes = client.app["config"].prepare()
    assert "ServerMaxPlayerCount" in notes[0]
    after = await config()
    assert after["ServerName"]["value"] == name and after["BrandNew"]["value"] == "8"
    assert "ServerMaxPlayerCount" not in settings.config_file.read_text("utf-8")
    assert client.app["config"].prepare() == []


async def test_access_lists(make_client, settings):
    client = await make_client()
    folder = settings.user_data / "Saves"
    folder.mkdir()
    (folder / "serveradmin.xml").write_text(
        '<adminTools><users><user platform="Steam" userid="7" name="Ann" permission_level="0"/></users>'
        '<whitelist/><blacklist><blacklisted platform="EOS" userid="ab" name="" unbandate="2027-01-01" reason="r"/>'
        "</blacklist></adminTools>",
        "utf-8-sig",
    )
    result = await (await client.get("/api/players")).json()
    assert result["admins"][0]["id"] == "Steam_7" and result["bans"][0]["until"] == "2027-01-01"


def test_commands():
    assert clean_command("  lp ") == "lp"
    for bad in ("", " ", "a\nb", "a\rb", "a\0b", "x" * 1001):
        with pytest.raises(ConsoleError):
            clean_command(bad)
    assert quote('a"b\nc') == "\"a'b'c\""


def test_settings_are_checked(monkeypatch):
    monkeypatch.setitem(os.environ, "GAME_BRANCH", "v3.5.0")
    assert Settings.from_env().branch == "v3.5.0"
    for name, value in (("GAME_BRANCH", "+quit x"), ("GAME_PORT", "80"), ("AUTO_START", "maybe"), ("GAME_PORT", "x")):
        with monkeypatch.context() as patch:
            patch.setitem(os.environ, name, value)
            with pytest.raises(ValueError):
                Settings.from_env()


async def test_a_refusal_by_epic_is_explained_and_can_be_avoided(make_client, settings):
    client = await make_client()
    await client.put("/api/config", json={"values": {"ServerName": "refused"}})
    await post(client, "server/start")
    status = await wait_for(client, "running")
    assert "Players cannot join" in status["message"] and "MissingFeature" in status["message"]
    settings.epic_services = False
    await post(client, "server/restart")
    status = await wait_for(client, "running")
    assert status["message"] == ""


async def test_access_lists_follow_the_overhaul(make_client, settings):
    client = await make_client()
    await post(client, "server/start")
    await wait_for(client, "running")
    folder = settings.user_data / "Overhaul" / "Saves"
    folder.mkdir(parents=True)
    (folder / "serveradmin.xml").write_text(
        '<adminTools><users><user platform="Steam" userid="8" name="" permission_level="0"/></users></adminTools>'
    )
    assert (await (await client.get("/api/players")).json())["admins"][0]["id"] == "Steam_8"
