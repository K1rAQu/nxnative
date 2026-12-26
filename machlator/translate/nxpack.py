"""An unpacked game made into an app the engine starts from: the last stage of scripts/build_ipa_from_nsp.py --platform mac-app (dm/mac/pack_app.py), on the device.

The app has the same places as pack_app.py's, so NxNative's window and the engine take it for one. Different is:
  - its shader library is empty and so is its shader map: each shader is translated when the game first asks for it (nxshaders.py) and kept;
  - its launcher is launcher.c beside this file, and the engine is put in by NxNative's window, which has it;
  - the game's files are moved into it, not copied: a second copy of 16 GB has no place on a phone.
"""
import os, plistlib, re, shutil, sys
from pathlib import Path
import nxuecvar

ROOT = Path(os.environ.get('NX_SOURCES') or Path(__file__).resolve().parents[2])
MARKER = 'nxnative-game.txt'   # the unpacking library's (machlator/unpack/Unpack.cs)
LAUNCHER = 'nxnative-game'
PROGRAMS = 'romfs_programs'   # beside romfs.img: there the engine looks for <program index>.img (dm/host/hle_fs.c program_romfs)
MAP = '# order\tsource index\tstage\tkey\tsource; no shader is in a library: each is translated when the game asks for it\n'
# The standard shared font (DM_FONT_DIR, dm/tools/make_shared_fonts.py): the app carries none, and the phone's own has Latin, Greek and Cyrillic
FONTS = ('/System/Library/Fonts/Supplemental/Arial Unicode.ttf', '/system/fonts/Roboto-Regular.ttf', '/system/fonts/DroidSans.ttf')


def read_marker(build):
    d = {}
    for ln in (Path(build) / MARKER).read_text(encoding='utf-8').splitlines():
        k, eq, v = ln.partition('=')
        if eq: d[k] = v
    return d


def write_marker(build, d):
    p = Path(build) / MARKER; part = p.with_name(p.name + '.part')
    part.write_text(''.join(f'{k}={v}\n' for k, v in d.items()), encoding='utf-8')
    os.replace(part, p)


def app_name(name, title):   # a folder's name out of the game's own
    s = re.sub(r'[\x00-\x1f/\\:*?"<>|]', ' ', name)
    return (' '.join(s.split()).strip('. ')[:80] or title) + '.app'


def bundle(app, name): return Path(app) / 'Contents/PlugIns' / f'{name}.bundle/Contents/Resources'


def places(build, info):
    """The app folders of this build where the game's files may be: made, or left by a pack that was cut off"""
    app = Path(build) / app_name(info.get('name', ''), info['title'])
    return app, app.with_name(app.name + '.part')


def find(build, info):
    """(the RomFS image, the folder of the add-on images or None), wherever a pack before this one left them"""
    build = Path(build); app, part = places(build, info)
    romfs = [build / 'extract' / f'v{info["version"]}' / 'RomFS.img', bundle(part, 'GameData') / 'romfs.img', bundle(app, 'GameData') / 'romfs.img']
    aoc = [build / 'aoc', bundle(part, 'AddOnContent') / 'aoc', bundle(app, 'AddOnContent') / 'aoc']
    return next((p for p in romfs if p.is_file()), None), next((p for p in aoc if p.is_dir() and any(p.iterdir())), None)


def programs(build, info):
    """The folder with the game files of the application's other programs (a Switch 2 Edition's Switch 1 program, nxnup.py), wherever it is now, or None"""
    build = Path(build); app, part = places(build, info)
    return next((p for p in (build / 'extract' / f'v{info["version"]}' / PROGRAMS, bundle(part, 'GameData') / PROGRAMS, bundle(app, 'GameData') / PROGRAMS) if p.is_dir()), None)


def language(control, want):
    """The game's language: the player's when the game has it, else American English or the first it lists"""
    sys.path[:0] = [p for p in (str(ROOT / 'dm/tools'),) if p not in sys.path]
    import nacp
    have = nacp.languages(control) if Path(control).is_file() else []
    return next((c for c in (want, 'en-US', 'en-GB', *have) if c in have), 'en-US')


def move(src, dst):
    if src == dst: return
    dst.parent.mkdir(parents=True, exist_ok=True)
    os.replace(src, dst)


ICON = 'icon.jpg'   # the unpacking library's name for it, and its place in the app's Resources


def give_icon(app):
    """Puts the game's icon into an app made before the packing did → whether the app has one"""
    to = Path(app) / 'Contents/Resources' / ICON
    if to.is_file(): return True
    found = sorted(Path(app).parent.glob(f'extract/v*/{ICON}'), key=lambda p: p.stat().st_mtime)
    if found: shutil.copyfile(found[-1], to)
    return bool(found)


def pack(build, info, code, mods, profile, launcher, want):
    """The app of an unpacked game, whole or not at all → its path. code: the rewritten modules (moved in); mods: their names for the engine; launcher: the program that starts it"""
    build = Path(build); app, part = places(build, info)
    extract = build / 'extract' / f'v{info["version"]}'
    (romfs, aoc), others = find(build, info), programs(build, info)
    if not romfs: raise FileNotFoundError(f'the game\'s files are not in {build}')
    c = part / 'Contents'; res = c / 'Resources'; dm = res / 'dm'
    for d in (c / 'MacOS', dm / 'font', bundle(part, 'ShaderLibraries') / 'msl'): d.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(launcher, c / 'MacOS' / LAUNCHER); os.chmod(c / 'MacOS' / LAUNCHER, 0o755)
    for p in dm.iterdir():
        if p.is_file(): p.unlink()
    for p in Path(code).iterdir(): shutil.copyfile(p, dm / p.name)
    nxuecvar.ensure(dm)
    (dm / 'modules.txt').write_text(''.join(m + '\n' for m in mods))
    (dm / 'shader_map.tsv').write_text(MAP)
    control = extract / 'control.nacp'; lang = language(control, want)
    (dm / 'title.txt').write_text(info['title'].upper() + '\n'); (dm / 'language.txt').write_text(lang + '\n')   # for the launcher, which reads no plist
    for n in ('game.tsv', 'bf_want.tsv', 'shader_facts_manual.tsv'):
        if (Path(profile) / n).is_file(): shutil.copyfile(Path(profile) / n, dm / n)
    font = next((f for f in FONTS if os.path.isfile(f)), None)
    if font: shutil.copyfile(font, dm / 'font/standard.ttf')
    else: print('[YELLOW] no font for the games that ask the console for one', file=sys.stderr)
    if control.is_file(): shutil.copyfile(control, res / 'control.nacp')
    icon = extract / ICON
    if icon.is_file(): shutil.copyfile(icon, res / ICON)
    before = app / 'Contents/Resources/dm/env.txt'   # what the player set for the game prepared before
    if before.is_file() and not (dm / 'env.txt').is_file(): shutil.copyfile(before, dm / 'env.txt')
    version = info.get('display') or '1.0'
    (c / 'Info.plist').write_bytes(plistlib.dumps({
        'CFBundleName': info.get('name') or info['title'], 'CFBundleDisplayName': info.get('name') or info['title'], 'CFBundleIdentifier': f'org.nxnative.{info["title"].lower()}',
        'CFBundleVersion': version, 'CFBundleShortVersionString': version, 'CFBundlePackageType': 'APPL', 'CFBundleExecutable': LAUNCHER, 'CFBundleInfoDictionaryVersion': '6.0',
        'LSMinimumSystemVersion': '15.0', 'NSHighResolutionCapable': True, 'LSApplicationCategoryType': 'public.app-category.games',
        'DMTitleID': info['title'].upper(), 'DMLanguage': lang, 'DMModuleFiles': sorted(p.name for p in Path(code).iterdir()), 'NXOnDevice': True,
        **({'CFBundleIconFile': ICON} if icon.is_file() else {})}))
    (c / 'PkgInfo').write_text('APPL????')
    move(romfs, bundle(part, 'GameData') / 'romfs.img')   # from here on the files are the app's; find() knows both places
    if others: move(others, bundle(part, 'GameData') / PROGRAMS)
    if aoc: move(aoc, bundle(part, 'AddOnContent') / 'aoc')
    if app.is_dir(): shutil.rmtree(app)   # an app of this build made earlier; its files are in the new one already
    os.replace(part, app)
    return app
