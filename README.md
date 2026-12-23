# 7 Days to Die server for Docker

A 7 Days to Die dedicated server in one hardened container, with a small web panel for running it
and support for mods.

- **Always up to date.** Every start updates SteamCMD and the game. To update your server, redeploy
  the container.
- **Web panel.** Start, stop, restart and update the server, use the live console, control the
  world, manage players, change every server setting and install mods.
- **Mods.** Upload a zip, 7z, rar or tar archive as you downloaded it. Overhauls that need the BepInEx
  loader, such as Undead Legacy, work too.
- **Backups.** Pack worlds, players, settings and mods into one file, and restore it here or on
  another server.
- **Locked down.** No root, no Linux capabilities, a read-only system, and no access to Docker or to
  other containers. Only the game ports are meant for the internet.

> **The panel has no login.** Anyone on your LAN can use it. Never forward its port (8090) in your
> router. See [Security](docs/security.md).

## Requirements

- A 64-bit x86 Linux server with [Docker Engine](https://docs.docker.com/engine/install/), which includes
  Docker Compose, and `git`
- 8 GB of memory, or 12 GB and up for large worlds, many players or overhaul mods
- 40 GB of free disk space (the game takes 16 GB, and updates need room to work), and more for
  large overhauls

You do not need a Steam account for the server. Players need the game.

## Getting started

### 1. Start the server

```sh
git clone https://github.com/dabhans/7dtd-docker.git
cd 7dtd-docker
cp .env.example .env
docker compose up -d --build
```

If Docker answers "permission denied", put `sudo` in front of the `docker` commands.

The defaults in `.env` work as they are. To run an older version of the game, or Undead Legacy, change
`.env` first: see [Changing the game version](docs/operations.md#changing-the-game-version) and
[Undead Legacy](docs/mods.md#undead-legacy).

### 2. Set it up in the panel

Open `http://<server address>:8090` on a computer in the same network. `hostname -I` on the server
shows its address, which is usually the first one.

The first start downloads about 14 GB. When the panel says **Running**, open **Settings** and choose at least:

- `ServerName`, the name in the server list
- `ServerPassword`, up to 30 letters and numbers. Without one, anybody can join
- `GameWorld` and `GameName`: the map, and the name of your saved game

Save, and choose **Restart** at the top.

### 3. Join

In the game, choose **Join a Game**, then **Connect to IP...**, and enter the server's address and port
26900. At home, use its LAN address.

To give yourself admin rights, join once and choose **Make admin** next to your name on the panel's
**Players** page.

### 4. Let friends join over the internet

Forward these ports in your router to the Docker server. Your friends then connect to your public IP
address, or find the server by name in the server browser.

| Port | Protocol | Purpose |
| --- | --- | --- |
| 26900 | TCP and UDP | Game and server list |
| 26901-26902 | UDP | Game |

Never forward 8090 (TCP), the panel. If your router sends every port to the server (often called "DMZ" or
"exposed host"), set `PANEL_BIND_IP` in `.env` to an address that only your LAN can reach, or block 8090 from
the internet.

If something does not work, see [Troubleshooting](docs/operations.md#troubleshooting).

## Using the panel

| Page | What it does |
| --- | --- |
| Console | Live server log and a command line for every console command the game has |
| World | Save, message everyone, set the time and weather, call airdrops and hordes, try out values live, wipe the world |
| Players | Message, give items, kick, ban, make admin, manage the whitelist and turn it on or off, and see who has which access |
| Mods | Upload, switch on and off, and delete mods. See [Mods](docs/mods.md) |
| Settings | Every setting in the game's `serverconfig.xml`, with the game's own descriptions, and settings that mods add |
| Backups | Create, download, import and restore backups. See [Backups](docs/operations.md#backups) |

Changes to settings and mods take effect at the next restart. The panel tells you when one is due.

The settings page is built from the `serverconfig.xml` that comes with the installed game, so it
always matches your version. Since version 3 the game keeps difficulty, day length, loot, blood
moons and similar rules in a single `SandboxCode`. To change them, start a new game in your own
client, set the sandbox options, press the copy button and paste the code into **Settings**. Older
versions have them as separate settings.

## Updating

```sh
docker compose up -d --force-recreate
```

That updates SteamCMD and the game. **Update game** in the panel does the same without recreating
the container. If Steam cannot be reached, the installed version is started instead.

To run another version of the game, see [Changing the game version](docs/operations.md#changing-the-game-version).

To update this project and the base system as well, run this in the project's folder. Your worlds,
settings and mods stay:

```sh
git pull
docker compose build --pull --no-cache
docker compose up -d
```

## Options

Set these in `.env`. All of them are optional.

| Variable | Default | Meaning |
| --- | --- | --- |
| `PANEL_BIND_IP` | `0.0.0.0` | Address the panel is published on. The server's LAN address is best |
| `PANEL_PORT` | `8090` | Port of the panel |
| `PANEL_ALLOWED_HOSTS` | | More host names the panel may be opened with, comma separated |
| `PANEL_ALLOWED_NETWORKS` | private networks | Networks that may use the panel, for example `192.168.1.0/24,172.16.0.0/12` |
| `GAME_PORT` | `26900` | First game port. Change `GAME_PORT_RANGE` with it |
| `GAME_PORT_RANGE` | `26900-26902` | The game's UDP ports |
| `GAME_BRANCH` | `public` | Steam branch, such as `latest_experimental`, `v3.5.0` or `v2.6` |
| `UPDATE_ON_START` | `true` | Update SteamCMD and the game at every start |
| `AUTO_START` | `true` | Start the game with the container |
| `RESTART_ON_CRASH` | `true` | Restart the game after a crash, up to three crashes in 30 minutes |
| `EPIC_SERVICES` | `true` | Use Epic Online Services, which crossplay and Easy Anti-Cheat need. `false` is for Steam players only. See ["Server is still initializing"](docs/operations.md#troubleshooting) |
| `STOP_TIMEOUT` | `90` | Seconds the game gets to save and stop |
| `MAX_UPLOAD_MB` | `20480` | Largest mod archive |
| `MAX_UNPACKED_MB` | `40960` | Largest unpacked size of a mod archive |
| `TZ` | `UTC` | Time zone |

## More

- [Mods](docs/mods.md)
- [Security](docs/security.md)
- [Backups, files and troubleshooting](docs/operations.md)
- [How it works, and how to work on it](docs/development.md)

Released under the [MIT license](LICENSE). This project is not affiliated with The Fun Pimps. The game is downloaded from Steam and is not part
of this repository. The idea of updating at every start comes from
[didstopia/7dtd-server](https://github.com/Didstopia/7dtd-server).
