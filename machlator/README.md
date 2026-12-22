# NxNative for Machlator

A small Mac app for [Machlator](https://github.com/K1rAQu/Machlator), which runs Mac apps on Android: it lists the games packed by nxnative that are on the device and starts them.
It has no SwiftUI and starts no other programs beside itself, because Machlator has neither.

- `app/main.m`: the window. Games are found by the `DMTitleID` key of their `Info.plist`, beside the app, in the folder `Games` beside it, and in the folders next to the app's own.
- `profile_table.py`, `profile/machlator/game.tsv`: one engine (`dmhost`) for every game. The constants of all profiles in `dm/games` go into one table, and `dm/host/hle_all_games.c` picks the entry by the app's title ID (or `DM_TITLE`). Applications of several programs (the profile key `programs`) are left out: they run with the engine they were packed with.
- `build_app.sh`: builds the engine, the app and `dist/NxNative-Machlator.dmg` on a Mac. The workflow `machlator` does the same on GitHub for every push to the branch `machlator`.

A packed game keeps its own engine. The box in the window runs a game with the app's shared one instead: the game's own stays beside it as `dmhost.own` and comes back when the box is off.
An engine loads only shaders of its own translation chain (`dm/gfx/nvn/dmsh_chain.h`), so the branch stays on a commit whose chain is that of the games in use.

The app and its disk image hold no game files and no keys.
