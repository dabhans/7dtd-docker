# Mods

## Installing

1. Download the mod for the game version your server runs. The **Console** page shows the version.
2. Drop the archive on the **Mods** page. Zip, 7z, rar and tar work, and one archive can hold
   several mods.
3. Restart the server.

The panel looks for every folder with a `ModInfo.xml`, wherever it is in the archive, and installs
each as a mod. Archives without one are refused, because the game could not load them. If an archive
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
- Raise `MAX_UPLOAD_MB` or `MAX_UNPACKED_MB` if the archive is refused for its size.
- If the mod comes with worlds, they appear as suggestions for `GameWorld` in **Settings**.
- Pin the game with `GAME_BRANCH` (for example `v3.5.0`), so an update does not break the mod.
- Mods that replace files of the game itself, instead of using a mod folder, are not supported.
  SteamCMD restores those files at every start.

## Load order

The game loads mods in alphabetical order by folder name. To change it, rename the folder in the
archive before uploading, for example with a leading `1_` or `Z_`.

## Without the panel

```sh
docker cp ./MyMod 7dtd:/data/userdata/Mods/
docker compose restart
```

## Trust

A mod with a DLL is a program. It runs inside the container with the same rights as the game: it can
change the world, the settings and the other mods, and it can use the network. It does not get root
or your Docker server's files. Install mods only from sources you trust.
