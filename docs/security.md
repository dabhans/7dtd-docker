# Security

## What is exposed

| Port | Where | Login |
| --- | --- | --- |
| 26900 TCP, 26900-26902 UDP | Forward these to the internet | `ServerPassword`, whitelist, bans |
| 8090 TCP, the panel | LAN only, never forward | None |
| 8081 TCP, the game's telnet console | Inside the container only | Not reachable |
| 8080 TCP, the game's own web dashboard | Off, and not published | - |

## The panel has no login

Everybody who can reach the panel controls the server, and can run code in the container by uploading
a mod or importing a backup with mods. That is a deliberate choice for a trusted LAN. Two things to do:

1. Do not forward port 8090, and do not put the panel behind a public reverse proxy. Behind a proxy
   every visitor appears to come from your LAN, which defeats the check below.
2. Set `PANEL_BIND_IP` to the server's LAN address. Docker's published ports **bypass `ufw`** and
   similar firewalls, so a firewall rule alone does not protect the panel.

If guests or untrusted devices share your network, limit the panel with `PANEL_ALLOWED_NETWORKS`, or
set `PANEL_BIND_IP=127.0.0.1` and connect through SSH: `ssh -L 8090:127.0.0.1:8090 you@server`.

As a safety net, the panel itself refuses:

- clients with a public address, so a port forwarded by mistake does not open it
- requests for a host name that is not local, which stops DNS rebinding
- changes sent by other web sites that someone on the LAN has open (cross-site request forgery)

On native Linux Docker the first check sees the real client address. With Docker Desktop, rootless
Docker, or IPv6 without an IPv6 Docker network, all clients can look local. The other checks still
work there.

If you open the panel by a name such as `games.example.com`, add it to `PANEL_ALLOWED_HOSTS`. Names
without a dot and names ending in `.local`, `.lan`, `.home`, `.internal` or `.home.arpa` work as they
are.

## The container

- Everything runs as an unprivileged user (uid 1000). There is no root process.
- All Linux capabilities are dropped, and `no-new-privileges` is set.
- The system is read-only. Only the two volumes and a small `/tmp` can be written to.
- The Docker socket is not used, so a break-in does not give access to Docker.
- The panel's Python packages are pinned by hash. SteamCMD and the game come from Valve over its own
  update system.
- Uploaded archives are unpacked with size limits. Links, special files and paths that point outside
  the mod folder are refused.

## What the container can reach

| From the game container to | As shipped | With the firewall below |
| --- | --- | --- |
| Internet, for Steam, Epic services and players | Yes | Yes |
| Other containers | No | No |
| Ports that other containers publish on the Docker server | Yes | No |
| The Docker server and the rest of your LAN | Yes | Only name lookups (port 53) |

The container has a Docker network of its own, in which containers cannot talk to each other. Docker
itself cannot block the last two rows, so that takes a firewall on the Docker server. On a system with
systemd and iptables, such as Ubuntu or Debian, run this in the project's folder:

```sh
sudo cp extras/7dtd-firewall.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now 7dtd-firewall
```

It stays on after a reboot. Players and the panel are not affected, because it only stops connections
that the container opens itself. To remove it, run `sudo systemctl disable --now 7dtd-firewall`.
