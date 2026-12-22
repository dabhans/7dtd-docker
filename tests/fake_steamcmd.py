"""Stands in for SteamCMD: checks the arguments and reports success."""

import sys

args = sys.argv[1:]
assert args[args.index("+app_update") + 1] == "294420", args
assert "validate" in args, args
print("Update state (0x61) downloading, progress: 42.00 (42 / 100)")
print("\x1b[0mWaiting for user info...\x1b[0mOK")
print("Success! App '294420' fully installed.", flush=True)
