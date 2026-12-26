"""nxsettings.py: every profile's rows make sense, a made-up game's too, and the player's own lines are kept apart from the window's.  test_settings.py"""
import json, os, sys, tempfile, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path[:0] = [str(HERE), str(HERE.parents[1] / 'dm/games'), str(HERE.parents[1] / 'dm/tools')]
import game, nxmain, nxsettings, settings

VAR, KIND, SECTION, DEFAULT, NEEDS, FIXED, LABEL, NOTE, VALUES = range(9)


def app(folder, title, header='', env=None, lang='ru'):
    dm = Path(folder) / f'{title}.app/Contents/Resources/dm'; dm.mkdir(parents=True, exist_ok=True)
    (dm / 'title.txt').write_text(title + '\n'); (dm / 'language.txt').write_text(lang + '\n'); (dm / 'main.fixups.tsv').write_text(header)
    if env is not None: (dm / 'env.txt').write_text(env, encoding='utf-8')
    return dm.parents[2]


def check(text, russian):
    rows = [ln.split('\t') for ln in text.split('\n')]; seen = set()
    for r in rows:
        assert len(r) > VALUES and r[VAR] not in seen and r[VAR] not in nxsettings.HIDDEN, r
        seen.add(r[VAR]); values = [v.partition('=') for v in r[VALUES:]]
        assert r[KIND] in ('toggle', 'choice') and r[LABEL] and r[SECTION], r
        assert all(v and n for v, _, n in values) and r[DEFAULT] in [v for v, _, _ in values], r
        assert len({n for _, _, n in values}) == len(values), ('two values read the same (a pop-up drops one)', r)
        assert r[KIND] != 'toggle' or len(values) == 2, r
        if russian: assert not set('abcdefghijklmnopqrstuvwxyz') & set(r[LABEL]), ('no Russian text', r)
    return {r[VAR]: r for r in rows}


def main():
    rows = {c[0] for _, c in settings.rows()}
    assert set(nxsettings.LANGUAGES) == {c for c, _ in settings.nacp.LANGUAGES}, 'the languages are others now'
    assert set(nxsettings.HIDDEN) <= rows and set(nxsettings.RUSSIAN) <= rows, 'a row nxsettings.py names is not in settings.tsv any more'
    both = '# RENDER_SCALE\t1\n# DYNAMIC_RESOLUTION\t1\n'
    with tempfile.TemporaryDirectory() as t:
        titles = [g.id for g in game.all_games()]; began = time.monotonic(); before = dict(os.environ)
        for title in titles:
            a = app(t, title, both)
            for lang in ('ru', 'en'): check(nxsettings.rows(a, lang), lang == 'ru')
        assert dict(os.environ) == before, 'the environment is changed'
        print(f'{len(titles)} profiles in two languages: {time.monotonic() - began:.1f} s')

        title = titles[0]
        d = check(nxsettings.rows(app(t, title, both, f'DM_OWN=1\n{nxsettings.BEGIN}\nDM_AUDIO_MUTE=1\n{nxsettings.END}\n#DM_RUMBLE=0\n DM_OPMODE = 0\nDM_OPMODE=1\nDM_RENDER_SCALE=0.33\n'), 'ru'), True)
        assert d['DM_AUDIO_MUTE'][FIXED] == '' and d['DM_RUMBLE'][FIXED] == '', 'the window\'s own line or a comment counts as the player\'s'
        assert d['DM_OPMODE'][FIXED].strip() == '0', d['DM_OPMODE']
        assert d['DM_RENDER_SCALE'][FIXED] == '0.33' and '0.33=0.33' in d['DM_RENDER_SCALE'], d['DM_RENDER_SCALE']
        assert d['DM_RUMBLE_GAIN'][NEEDS] == 'DM_RUMBLE=1' and d['DM_LANG'][DEFAULT] == 'ru', (d['DM_RUMBLE_GAIN'], d['DM_LANG'])
        assert 'DM_RENDER_SCALE' not in check(nxsettings.rows(app(t, title, '', ''), 'ru'), True), 'a scale the game cannot do'

        packed = app(t, 'packed', both); (packed / 'Contents/Resources/dm/launcher.json').write_text(json.dumps({'schema': 1, 'settings': [
            {'env': 'DM_HDR', 'kind': 'toggle', 'section': 'Game', 'label': 'HDR', 'note': '', 'default': '0', 'on': '1', 'off': '0'},
            {'env': 'DM_NEW_ONE', 'kind': 'range', 'section': 'Game', 'label': 'Something new', 'note': '', 'default': '1.0', 'min': 0.5, 'max': 1.0, 'step': 0.25}]}))
        assert nxsettings.rows(packed, 'ru').split('\t') == ['DM_NEW_ONE', 'choice', 'Игра', '1', '', '', 'Something new', '', '0.5=50%', '0.75=75%', '1=100% - обычно']
        code, text = nxmain.settings(f'{packed}\nen', 0); assert code == 0 and text.startswith('DM_NEW_ONE')
        code, text = nxmain.settings('/nowhere\nen', 0); assert code == 1 and text, (code, text)

        # What Machlator's library shows: the same rows in both languages without the player's own lines, and the icon
        a = app(t, title, both, 'DM_OPMODE=0\n'); dm = a / 'Contents/Resources/dm'
        for v, name in (('v1', 'old'), ('v2', 'new')):
            (Path(t) / 'extract' / v).mkdir(parents=True); (Path(t) / 'extract' / v / 'icon.jpg').write_text(name)
        os.utime(Path(t) / 'extract/v1/icon.jpg', (1, 1))
        assert nxmain.settings(f'{a}\nen\n0.1.25', 0) == (0, '')
        for lang in ('ru', 'en'):
            first, *rest = (dm / nxsettings.LISTS[lang]).read_text(encoding='utf-8').rstrip('\n').split('\n')
            assert first == '# 0.1.25' and check('\n'.join(rest), lang == 'ru')['DM_OPMODE'][FIXED] == '', first
        assert (a / 'Contents/Resources/icon.jpg').read_text() == 'new' and not list(dm.glob('*.part'))
        packing(Path(t) / 'pack')
    print('settings: ok')


def packing(t):
    """An app made twice: its icon is in it, and what the player set for the first one is in the second (nxpack.py)"""
    import nxpack, plistlib
    build = t / '0100000000010000_build'; info = {'title': '0100000000010000', 'version': '0', 'name': 'A game'}
    extract = build / 'extract/v0'; code = t / 'code'; extract.mkdir(parents=True); code.mkdir()
    (extract / 'RomFS.img').write_text('files'); (extract / 'icon.jpg').write_text('icon'); (code / 'main.fixups.tsv').write_text(''); (t / 'launcher').write_text('x')
    make = lambda: nxpack.pack(build, info, code, ['main'], t, t / 'launcher', 'ru')
    a = make(); env = a / 'Contents/Resources/dm/env.txt'
    assert not env.exists() and (a / 'Contents/Resources/icon.jpg').read_text() == 'icon'
    assert plistlib.loads((a / 'Contents/Info.plist').read_bytes())['CFBundleIconFile'] == 'icon.jpg'
    env.write_text('DM_OWN=1\n')
    assert make() == a and env.read_text() == 'DM_OWN=1\n' and nxpack.find(build, info)[0].read_text() == 'files'
    (extract / 'icon.jpg').unlink()
    assert 'CFBundleIconFile' not in plistlib.loads((make() / 'Contents/Info.plist').read_bytes()) and not nxpack.give_icon(a)


if __name__ == '__main__': main()