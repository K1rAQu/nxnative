# NxNative for Machlator

A small Mac app for [Machlator](https://github.com/K1rAQu/Machlator), which runs Mac apps on Android: it lists the games packed by nxnative that are on the device and starts them.
It also unpacks the player's own game files on the device (Add a game) and makes a game that starts from them (Prepare).
It has no SwiftUI and starts no other programs beside itself, because Machlator has neither.

- `app/main.m`: the window. Games are found by the `DMTitleID` key of their `Info.plist`, beside the app, in the folder `Games` beside it, and in the folders next to the app's own.
- `unpack/`: `libnxunpack.dylib`, which unpacks NSP, NSZ, XCI and XCZ files (the base game, its update, DLC) with the player's own `prod.keys` (both picked in the window, or found in Download and the like) into the build folder of `scripts/build_ipa_from_nsp.py`: `<title ID>_build/extract/v<version>/` and `aoc/`. It is .NET compiled to a native library around `dm/tools/nx_extract/Program.cs`, which is not changed. `aes.c`, `nocancel.c` and `kernel.c` are there because Machlator has no CommonCrypto AES, no `read$NOCANCEL` and the like, and refuses `sysctlnametomib` and `task_threads`, all of which .NET calls. `test_unpack.py` checks it with a made-up game and made-up keys.
- `translate/`: `libnxtranslate.dylib`, which does on the device what a packing Mac does. It is Python (python-build-standalone, `host.c`) with nxnative's own sources beside it (`stage.py`), and
  the shader translator and spirv-cross as libraries (`lib/`), all in one process, because Machlator starts no second one.
  - `nxt_prepare` (the window): `dm/tools/patch_nso.py` rewrites the game's code (`nxcode.py`), and its files become `<title ID>_build/<name>.app` (`nxpack.py`), laid out as `dm/mac/pack_app.py` does. The files are moved, not copied.
    Capstone's Python binding took most of the time of a decoded instruction, so `nxcs.c` (put in place by `nxcapstone.py`) makes the same objects in C; without it the binding is used as it is. It also makes the searches over the whole text (words of a pattern, branches into a range, cut points, undecodable words) that `dm/tools/nso_code.py` otherwise makes in Python. `nxwatch.py` watches the rewriter from another thread for the window's progress and its Stop button; `stage.py` refuses a rewriter whose steps it no longer finds.
  - `nxt_nup_scan`, `nxt_nup_unpack` (the window): a NUP file (Switch 2 games, not encrypted, no keys) into the same build folder. `scripts/pack_nup.py` does the work, unchanged; `nxnup.py` around it reads the
    container in pieces instead of mapping it, takes its hashes on a second thread, shows how far it is, stops at once, asks for the space first and never keeps two copies of a game. After a Stop or an error nothing half made stays;
    when the system ended the app, the images that were finished are kept for the next try. Of a Switch 2 Edition the list offers the Switch 2 program, whose app also gets the Switch 1 program's files
    (`romfs_programs/0.img` beside `romfs.img`), and the Switch 1 program as a game of its own. Refused before anything is unpacked: 32-bit games, games without a profile, and those whose programs start one another
    (the profile keys `programs` and `program_of`). `test_nup.py` checks it with made-up files against what `scripts/pack_nup.py` makes of them.
  - `nxt_settings` (the window's Settings): the rows of `dm/games/settings.tsv` a game has (`nxsettings.py`), from its `dm/launcher.json` or, for a game made on the device, from its own modules. Rows that do nothing under
    Machlator are left out, each with its reason (`HIDDEN`). `test_settings.py` checks the list of every profile.
     An Unreal game also gets settings for its picture quality: `nxuecvar.py` looks for the console variables by name in `main` and writes those it finds to `dm/main.ue_vars.tsv`, when the game is
     prepared or its settings are first opened; `dm/host/hle_uecvar.c` lowers them. What is not found has no row (`test_uecvar.py`).
  - `nx_live_translate` (the engine, `DM_NVN_RUNTIME_LIBRARY`, `dm/gfx/nvn/nvn_live.inc`): one shader when the game first asks for it (`nxshaders.py`), kept in the game's temp folder for later starts. NVN2 (Switch 2) shaders of every stage, task and mesh included, go the same way.
    A vertex or mesh shader gets the outputs its pixel shaders read and it does not write only from the pixel shaders the engine has met by then. `test_nvn2.py` translates made-up shaders of every stage and compares them with the packer's build.
  - `launcher.c`: such a game's program. It sets what the engine wants to know and becomes the engine. NxNative puts its own engine into the game at every start.
  - Not covered: 32-bit games, NVN2 (Switch 2) ray tracing modules (their dispatches are skipped), games without a profile, code a game unpacks while it runs.
- `profile_table.py`, `profile/machlator/game.tsv`: one engine (`dmhost`) for every game. The constants of all profiles in `dm/games` go into one table, and `dm/host/hle_all_games.c` picks the entry by the app's title ID (or `DM_TITLE`). Applications of several programs (the profile key `programs`) are left out: they run with the engine they were packed with.
- `build_app.sh`: builds the engine, the app and `dist/NxNative-Machlator.dmg` on a Mac. The workflow `machlator` does the same on GitHub for every push to the branch `machlator`.

Files to add are looked for in `Download`, in the folder `NxNative Games` beside the app's own folder, and in the folders `NxNative` and `switch` of the phone's storage; `prod.keys` lies in any of them.
They are only read; NUP files need no `prod.keys`. The result goes into `NxNative Games`, which stays when the app is deleted, with `unpack-log.txt` (file names and key names, never a key's value).

Settings beside Play shows what nxnative lets a player choose for that game: frame rate, console mode, render scale, language, rumble and so on. Only what differs from the game's default is kept, in the
game's `Contents/Resources/dm/env.txt` between the lines `# NxNative settings` and `# NxNative settings end`. A variable that another line of that file sets is shown and cannot be changed.

Machlator shows the games made here as games of its own, with the same settings on its page of the game. For that each game holds its icon (`Contents/Resources/icon.jpg`) and the rows of its settings in two languages
(`dm/nxnative-settings.en.tsv`, `.ru.tsv`: the version of NxNative in the first line, then the rows as `nxsettings.py` describes them), written when the game is prepared and when NxNative of another version is opened.
Machlator reads and writes the same lines of `env.txt`, and puts this app's engine into the game before it starts it, as Play here does.

A packed game keeps its own engine. The box in the window runs a game with the app's shared one instead: the game's own stays beside it as `dmhost.own` and comes back when the box is off.
An engine loads only shaders of its own translation chain (`dm/gfx/nvn/dmsh_chain.h`), so the branch stays on a commit whose chain is that of the games in use.

The app and its disk image hold no game files and no keys.
