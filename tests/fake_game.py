"""Stands in for the game server, modelled on the output of V3.5.0.

ServerName picks the behaviour: "crash" exits by itself, "deaf" ignores the shutdown command.
"""

import os
import re
import socketserver
import sys
import threading
import time
import xml.etree.ElementTree as ET

path = next(a.split("=", 1)[1] for a in sys.argv if a.startswith("-configfile="))
config = {p.get("name"): p.get("value") for p in ET.parse(path).getroot()}
start = time.time()
clock = [3, 14, 30]


def log(text):
    line = f"2026-12-22T20:24:01 {time.time() - start:.3f} INF {text}"
    print(line, flush=True)
    return line


class Telnet(socketserver.StreamRequestHandler):
    def reply(self, text):
        self.wfile.write(text.encode() + b"\r\n")

    def handle(self):
        self.reply("*** Connected with 7DTD server.\r\nServer port: 26900\r\n")
        for raw in self.rfile:
            command = raw.decode().strip()
            self.reply(log(f"Executing command '{command}' by Telnet from 127.0.0.1:40510"))
            if command == "env":
                self.reply(os.environ.get("DOORSTOP_TARGET_ASSEMBLY", "none") + " " + " ".join(sys.argv[1:-1]))
                self.reply("mods " + ",".join(sorted(os.listdir("Mods"))))
            elif command == "lp":
                self.reply(
                    "1. id=171, Bob, the <b>builder</b>, pos=(-1.5, 61.1, 2.0), rot=(0.0, 1.0, 0.0), remote=True, "
                    "health=100, deaths=2, zombies=30, players=0, score=30, level=7, pltfmid=Steam_76561198021925107, "
                    "crossid=EOS_0002604bc42244e099c1bf05145fb71f, ip=192.168.1.9, ping=12"
                )
                self.reply("Total of 1 in the game")
            elif command == "shutdown" and config["ServerName"] != "deaf":
                log("saved and stopped")
                threading.Thread(target=server.shutdown).start()
            elif command == "gettime":
                self.reply("Day {}, {:02}:{:02}".format(*clock))
            elif command.startswith("settime "):
                clock[:] = map(int, command.split()[1:])
                self.reply("Set time to 1")
            elif command == "getgamepref":
                self.reply("GamePref.XPMultiplier = 100\r\nGamePref.ServerName = x\r\nGamePref.LootTimer = ")
            else:
                self.reply(f"You said {command}")


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


if "NoModKnowsThis" in config or ("ModOnly" in config and not os.environ.get("DOORSTOP_ENABLED")):
    sys.exit(139)  # the real game crashes on unknown settings, without a word
print("ERROR: Shader Sprites/Mask shader is not supported on this GPU", flush=True)
log("Version: V 3.5.0 (b16) Compatibility Version: V 3.5.0, Build: LinuxServer 64 Bit")
if config["ServerName"] == "crash":
    sys.exit(3)
assert re.fullmatch(r"\d+", config["TelnetPort"]) and config["TelnetPassword"] == ""
server = Server(("127.0.0.1", int(config["TelnetPort"])), Telnet)
if config["ServerName"] == "refused" and "-crossplatform=None" not in sys.argv:
    log("[EOS] Failed registering session on backend: MissingFeature")
log(f"Loading permissions file at '{config['UserDataFolder']}/Overhaul/Saves/serveradmin.xml'")
log("StartGame done")
server.serve_forever()
