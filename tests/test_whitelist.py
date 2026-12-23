import json

from test_server import post, wait_for

ANN, BEN = "Steam_76561198021925107", "Steam_76561198021925108"
GROUP = "103582791434672565"


async def shown(client):
    listed = (await (await client.get("/api/players")).json())["whitelist"]
    return listed["on"], [(e["id"], e["name"], e["active"]) for e in listed["entries"]]


async def test_whitelist(make_client, settings):
    client = await make_client(boot=True)
    await wait_for(client, "running")
    game_file = settings.user_data / "Overhaul" / "Saves" / "serveradmin.xml"
    assert await shown(client) == (False, [])
    assert (await post(client, "whitelist/on"))[0] == 400  # the game cannot do that

    # Adding someone does not lock the others out.
    status, result = await post(client, "whitelist/add", player=ANN, name='Ann "the\nfirst"')
    assert status == 200 and "still off" in result["message"]
    assert (await post(client, "whitelist/add", player=BEN))[0] == 200
    assert not game_file.exists()
    name = 'Ann "the\nfirst"'
    assert await shown(client) == (False, [(ANN, name, False), (BEN, "", False)])

    assert (await post(client, "whitelist/on"))[0] == 200
    assert await shown(client) == (True, [(ANN, "Ann 'the'first'", True), (BEN, "", True)])

    # Groups count too, and switching off and on brings everything back.
    await post(client, "command", command=f'whitelist addgroup {GROUP} "Friends"')
    await client.app["whitelist"]._settle(lambda ids: GROUP in ids)
    before = await shown(client)
    assert before[0] and len(before[1]) == 3
    assert (await post(client, "whitelist/off"))[0] == 200
    assert "Steam" not in game_file.read_text() and GROUP not in game_file.read_text()
    on, entries = await shown(client)
    assert not on and [e[:2] for e in entries] == [e[:2] for e in before[1]]
    await post(client, "server/restart")
    await wait_for(client, "running")
    assert not (await shown(client))[0]
    await post(client, "whitelist/on")
    assert await shown(client) == before

    # A removed player does not come back.
    await post(client, "whitelist/remove", player=ANN)
    await post(client, "whitelist/remove", player=GROUP)
    status, result = await post(client, "whitelist/remove", player=BEN)
    assert status == 200 and "off now" in result["message"]
    assert await shown(client) == (False, [])
    assert (await post(client, "whitelist/remove", player=BEN))[0] == 400


async def test_whitelist_refuses_bad_entries(make_client, settings):
    client = await make_client(boot=True)
    await wait_for(client, "running")
    for player in ("", "7", "Steam_7", f"{ANN}\nshutdown", f"{ANN} x", 7):
        assert (await post(client, "whitelist/add", player=player))[0] == 400
    # Not even from a file, such as one in an imported backup.
    file = settings.config_file.with_name("whitelist.json")
    file.write_text(json.dumps([{"id": "x_1 & shutdown", "name": "", "group": False}]))
    assert (await post(client, "whitelist/on"))[0] == 400
    file.write_text("[1]")
    assert (await post(client, "whitelist/add", player=ANN))[0] == 400
    assert file.read_text() == "[1]"

    await post(client, "server/stop")
    await wait_for(client, "stopped")
    assert (await (await client.get("/api/players")).json())["whitelist"] is None
    assert (await post(client, "whitelist/off"))[0] >= 400
