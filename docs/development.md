# How it works, and how to work on it

The container runs one Python program, the panel. It supervises SteamCMD and the game as child
processes, so nothing needs access to Docker.

| File | Purpose |
| --- | --- |
| `panel/supervisor.py` | SteamCMD, starting and stopping the game, crashes, log |
| `panel/telnet.py` | Client for the game's console on loopback |
| `panel/config.py` | Reads and writes `serverconfig.xml` |
| `panel/mods.py` | Unpacks, checks and manages mods |
| `panel/loader.py` | Links mods into the game folder and starts the BepInEx loader |
| `panel/backups.py` | Creates and restores backups |
| `panel/whitelist.py` | Turns the whitelist off and on, which the game cannot do itself |
| `panel/security.py` | Checks on every request, in place of a login |
| `panel/app.py` | HTTP API |
| `panel/static/` | The web page: plain HTML, CSS and JavaScript, with no build step |

The only dependency is [aiohttp](https://docs.aiohttp.org/). `requirements.txt` pins it, and what it
needs, by hash.

## Tests

```sh
pip install -r requirements.txt pytest pytest-aiohttp
pytest
```

The tests use small stand-ins for SteamCMD and the game, so they take seconds. They need `bsdtar`
(`libarchive-tools` on Debian and Ubuntu).

GitHub Actions runs them on every push, starts the hardened image and checks what it can reach on the
network. The workflow *Full test with
the real game* is started by hand: it installs the game in the container and drives it through the
panel, with the latest version and with V2.6. It also builds a small plugin (`tests/plugin`) and loads it
through BepInEx.
