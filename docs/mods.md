# Mods

## Installing

1. Download the mod for the game version your server runs. The **Console** page shows the version.
2. Drop the archive on the **Mods** page. Zip, 7z, rar and tar work, and one archive can hold
   several mods.
3. Restart the server.

The panel looks for every folder with a `ModInfo.xml`, wherever it is in the archive, and installs
each as a mod. Archives with neither a mod nor the BepInEx loader (see below) are refused. If an archive
offers alternative versions of the same mod, unpack it and upload the one you want.

Uploading a mod again replaces its folder, including settings you changed inside it. A disabled mod
stays disabled.

After the restart, type `version` in the console to list the loaded mods. Search the log for `[MODS]`
if one is missing.

## Which side needs the mod?

- **XML only, no new items or art:** usually only the server. It sends its changes to the players.
- **New models, icons, sounds, interface or code (DLL):** usually every player as well, in the same
  version. The mod's own page says so.

Easy Anti-Cheat blocks players who run mods with code. If players need such a mod, turn off
`EACEnabled`. The Mods page offers this when it applies, and players then have to start the game
without EAC too.

## Large overhauls

Overhaul mods work the same way, but note:

- Start a new world for them. A world made with an overhaul usually does not load without it.
- Have about three times the size of the archive free on the disk while installing it.
- Raise `MAX_UPLOAD_MB` or `MAX_UNPACKED_MB` if the archive is refused for its size.
- If the mod comes with worlds, they appear as suggestions for `GameWorld` in **Settings**.
- Pin the game with `GAME_BRANCH` (for example `v3.5.0`), so an update does not break the mod.
- Mods that replace files of the game itself, instead of using a mod folder or the BepInEx loader, are
  not supported. SteamCMD restores those files at every start.

### Mods with the BepInEx loader

Some overhauls contain a `BepInEx` folder and tell you to unpack everything into the game's folder.
Upload the archive like any other. The panel installs the loader and shows it at the top of the mod
list. It starts the game with the loader by itself, so ignore the instructions about `run_bepinex.sh`
and about editing Mono's `config` file. An archive with the loader for Windows only is refused.

Such mods can have settings of their own. Choose **Add mod settings** on the **Settings** page and paste
the `<property .../>` lines from the mod's instructions. They are passed to the game only while the
loader is on.

With the loader on, the log shows an error about loading types from `MonoMod.RuntimeDetour`. The loader
and the game bring different versions of it. The game started and ran normally with it in our tests.

### Undead Legacy

For version 2.7.40, which is made for the game's version 2.6. The loader and a small test mod have been
tested on V2.6 (b14). Undead Legacy itself starts and loads its world on Linux.

1. Create a backup if the server has a world you want to keep, and download it.
2. Set `GAME_BRANCH=v2.6` and `EPIC_SERVICES=false` in `.env` ([why](operations.md#troubleshooting)) and
   run `docker compose up -d`. Check on the **Console** page that the game version is V 2.6 (b14).
3. Upload `UndeadLegacy_2.7.40.zip` on the **Mods** page, as downloaded, and choose **Turn off Easy
   Anti-Cheat** there.
4. On the **Settings** page, enter a new `GameName` so that a new world is made. If you want to change the
   [mod's own settings](https://ul.subquake.com/servers/setup-and-configuration), add them here.
5. Restart the server.

Every player needs the `v2.6` branch in Steam (**Properties > Betas**), the same version of Undead Legacy
and the game started without EAC. Plan for 12 GB of memory or more, and about 25 GB of free disk space for
the installation. The mod is not part of this project: download it from its own site.

## Load order

The game loads mods in alphabetical order by folder name. To change it, rename the folder in the
archive before uploading, for example with a leading `1_` or `Z_`.

## Without the panel

```sh
docker cp ./MyMod 7dtd:/data/mods/
docker compose restart
```

## Trust

A mod with a DLL is a program. It runs inside the container with the same rights as the game: it can
change the world, the settings and the other mods, and it can use the network. It does not get root
or your Docker server's files. Install mods only from sources you trust.
