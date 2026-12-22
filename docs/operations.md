# Backups, files and troubleshooting

## Where things are

| Path in the container | Volume | Contents |
| --- | --- | --- |
| `/data/userdata/Saves` | `data` | Worlds, player data, `serveradmin.xml` |
| `/data/userdata/GeneratedWorlds` | `data` | Random worlds |
| `/data/userdata/Mods` | `data` | Enabled mods |
| `/data/mods-disabled` | `data` | Disabled mods |
| `/data/config/serverconfig.xml` | `data` | Your settings |
| `/server` | `server` | SteamCMD and the game. Can always be downloaded again |

You can edit `serverconfig.xml` by hand. At every start the file is rebuilt from the one that comes
with the game, with your values filled in. Settings the installed version does not know are removed,
because the game refuses to start with them. The old file is then kept as `serverconfig.xml.old`.

## Backup

Stop the server first, so that the files belong together:

```sh
docker compose stop
docker run --rm -v 7dtd-docker_data:/data:ro -v "$PWD":/backup debian:stable-slim \
  tar -czf "/backup/7dtd-$(date +%F).tar.gz" -C /data .
docker compose start
```

To restore, with the container stopped:

```sh
docker run --rm -v 7dtd-docker_data:/data -v "$PWD":/backup debian:stable-slim \
  sh -c 'find /data -mindepth 1 -delete && tar -xzf /backup/7dtd-2026-01-31.tar.gz -C /data'
```

`docker compose down -v` deletes the volumes, and your worlds with them.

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

**The server crashes after a game update or a new mod.** Disable your mods in the panel, start the
server, and switch them back on a few at a time.

**Friends cannot connect.** Check that the ports are forwarded for the right protocols, that everyone
runs the same game version, and that `ServerDisabledNetworkProtocols` is `SteamNetworking` when the
ports are forwarded.
