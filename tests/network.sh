#!/bin/bash
# Checks what the running container "panel" can reach, with real neighbours. Used by CI.
set -euo pipefail

can_reach() {
  docker exec panel python3 -c 'import socket,sys; socket.create_connection((sys.argv[1], int(sys.argv[2])), 4)' "$1" "$2" 2>/dev/null
}
yes() { can_reach "$1" "$2" && echo "ok: $3 is reachable" || { echo "FAILED: $3 cannot be reached"; exit 1; }; }
no() { ! can_reach "$1" "$2" && echo "ok: $3 is blocked" || { echo "FAILED: $3 can be reached"; exit 1; }; }
address() { docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$1"; }

docker network create other >/dev/null
docker run -d --name neighbour --network other -p 18091:80 nginx:alpine >/dev/null
docker run -d --name roommate --network 7dtd-docker_isolated nginx:alpine >/dev/null
host=$(hostname -I | cut -d' ' -f1)
curl -fs --retry 10 --retry-connrefused --retry-delay 1 -o /dev/null "http://$host:18091/"

echo "== With docker-compose.yml alone"
no "$(address neighbour)" 80 "a container in another network"
no "$(address roommate)" 80 "a container in the same network"
yes "$host" 18091 "a port that another container publishes"
yes api.steampowered.com 443 "the internet"

echo "== With the firewall"
sudo cp extras/7dtd-firewall.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now 7dtd-firewall
sudo systemctl restart 7dtd-firewall # must not pile up rules
test "$(sudo iptables -S | grep -c -- '-j 7DTD')" = 2
no "$(address neighbour)" 80 "a container in another network"
no "$(address roommate)" 80 "a container in the same network"
no "$host" 18091 "a port that another container publishes"
no "$host" 22 "the Docker server"
yes api.steampowered.com 443 "the internet"
curl -fs -o /dev/null "http://$host:18090/healthz" && echo "ok: the panel can be reached from outside"
