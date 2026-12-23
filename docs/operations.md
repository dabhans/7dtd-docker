# Backups, files and troubleshooting

## Where things are

| Path in the container | Volume | Contents |
| --- | --- | --- |
| `/data/userdata/Saves` | `data` | Worlds, player data, `serveradmin.xml`. Undead Legacy uses `/data/userdata/UndeadLegacy` instead |
| `/data/userdata/GeneratedWorlds` | `data` | Random worlds |
| `/data/mods` | `data` | Enabled mods. They are linked into the game folder at every start |
| `/data/mods-disabled` | `data` | Disabled mods |
| `/data/loader` | `data` | The BepInEx mod loader, if a mod brought one |
| `/data/config/serverconfig.xml` | `data` | Your settings |
| `/data/config/mod-settings.json` | `data` | Settings you added for mods |
| `/data/config/whitelist.json` | `data` | Whitelist entries while the whitelist is off |
| `/data/backups` | `data` | Backups made or imported in the panel |
| `/server` | `server` | SteamCMD and the game. Can always be downloaded again |

You can edit `serverconfig.xml` by hand. At every start the file is rebuilt from the one that comes
with the game, with your values filled in. Settings the installed version does not know are removed,
because the game refuses to start with them. While the BepInEx mod loader is on, they are kept, because
a mod may need them. The old file is then kept as `serverconfig.xml.old`.

## Changing the game version

Set `GAME_BRANCH` in `.env`, for example `GAME_BRANCH=v2.6`, and run `docker compose up -d`. The names are
those of the game's betas in Steam. With `public` the server follows the latest stable version. V2.6 also
needs `EPIC_SERVICES=false`, or nobody can join (see [Troubleshooting](#troubleshooting)).

Create and download a backup first, and choose a new `GameName` when you go back to an older version, so
that it does not open a world from a newer one. Settings that the chosen version does not have are removed.
Players need the same version.

## Backups

**Create backup** on the panel's **Backups** page packs everything that makes the server yours into
one file: worlds, players, admin and ban lists, settings and mods, enabled or not. The game's own
files are left out, because every server downloads them from Steam.

The game saves and stops while the backup is made, so that the files belong together, and then starts
again. Backups are stored in `/data/backups`, on the same disk as your worlds. A large
overhaul makes every backup several gigabytes bigger. Download the ones that
matter and keep them somewhere else. They contain your server password, so do not share them.

### Moving to another server

1. On the old server, create a backup and download it.
2. Set up this project on the new server and wait until the game is installed.
3. On the new server, choose **Import backup**, and then **Restore**.

The new server should run the same game version or a newer one. The list shows the version of each
backup. Ports come from the new server's `.env` and are not part of a backup.

Restoring replaces the worlds, players, settings and mods that are there. If it is interrupted, the
old data is put back at the next start.

### Without the panel

```sh
docker compose stop
docker run --rm -v 7dtd-docker_data:/data:ro -v "$PWD":/backup debian:stable-slim \
  tar -czf "/backup/7dtd-$(date +%F).tar.gz" --exclude=./backups --exclude=./tmp -C /data .
docker compose start
```

This makes a plain copy of the data volume. The panel cannot import it.

## Uninstalling

`docker compose down` removes the container and keeps your data. `docker compose down -v` also deletes the
volumes: the game, your worlds and the backups in them. Download the backups you want to keep first.

## Whitelist

The **Players** page shows who is on the whitelist and whether it is on. While it is on, only those players
and admins can join.

The game itself has no such switch: it limits who can join as soon as its list has an entry. When you turn the
whitelist off, the panel therefore empties the game's list and keeps the entries in
`/data/config/whitelist.json`, until you turn it on again. Players that you add in the meantime are kept there
too. An entry added with the game's own `whitelist add` command turns the whitelist on.

## Wiping the world

**Wipe world** at the bottom of the panel's **World** page starts over: it deletes what players have built,
collected and explored in the current world. Settings, mods, admins, bans and other worlds stay. You have to
type `DELETE` to confirm, and a backup is made first unless you turn that off. If the backup fails, nothing is
wiped.

The map stays the same. For another random map, change `WorldGenSeed` in **Settings** before you wipe.

## Folders instead of volumes

To keep the data in a normal folder, replace `data:/data` in `docker-compose.yml` with `./data:/data`
and give the folder to the container's user before the first start:

```sh
mkdir data && sudo chown -R 1000:1000 data
```

## Troubleshooting

Look at the log first, in the panel or with `docker compose logs -f`.

**The panel says "Unknown host name".** Open it by IP address, or add the name to
`PANEL_ALLOWED_HOSTS`.

**The panel says it is only available on the local network.** Your address is not in a private
network. Add your network to `PANEL_ALLOWED_NETWORKS`, together with the default ones you still need.

**"Cannot write to ..." and the container restarts.** A bind-mounted folder belongs to another user.
See above.

**SteamCMD fails again and again.** Check the free disk space. If that is fine, remove its files and
let them be downloaded again: `docker compose down && docker volume rm 7dtd-docker_server`.

**The server crashes while loading after you added mod settings.** The game crashes when no
installed mod knows a setting, and V2.6 does not even log why. Remove the ones you added at the bottom of
the **Settings** page, and check that the mod and the loader are enabled.

**The server crashes after a game update or a new mod.** Disable your mods in the panel, start the
server, and switch them back on a few at a time.

**Players get "Server is still initializing" although the server is running.** The game lets nobody in until
Epic Online Services have accepted the server, even if everybody plays on Steam. In December 2026 they refuse
servers of V2.6 (`MissingFeature` in the log). The panel shows this next to the server's state. Set
`EPIC_SERVICES=false` in `.env` and run `docker compose up -d`. Then:

- Only Steam players can join, and Easy Anti-Cheat cannot be used.
- The server still checks Steam accounts, but no longer the `EOS_` ids that players send along. The game
  files its players under those, so somebody with a modified game could pose as another player. Set a
  `ServerPassword`, and use `Steam_` ids for admins, as the panel does.

**The server password is not accepted.** The game's password box takes 30 characters at most. Letters and
numbers are the safest choice.

**Friends cannot connect.** Check that the panel says **Running**, that the ports are forwarded for the right protocols, that everyone
runs the same game version, and that `ServerDisabledNetworkProtocols` is `SteamNetworking` (the default)
when the ports are forwarded. If you can join through the LAN address but friends cannot, the router is the
place to look. Some internet providers share one public address between customers (CGNAT), which makes port
forwarding impossible. Ask them for an address of your own.
