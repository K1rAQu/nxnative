"""A game's settings for NxNative's window: the rows of dm/games/settings.tsv that this game has and that do something under Machlator.

A game packed on a Mac brings its list (dm/launcher.json); for one made on the device dm/games/settings.py makes it from the app's own modules. The window shows the rows, keeps what the
player picked and writes it into the game's dm/env.txt, between the two lines below: the engine reads it at its start.
Machlator's own page of the game shows the same rows and writes the same lines: write_lists() leaves them beside env.txt, since Machlator runs no Python of its own.

What rows() gives, a line per setting, its fields separated by tabs:
  variable, kind (toggle or choice), section, default, needs (<VAR>=<value>: shown only while that row has the value), fixed (the value the player's own line in env.txt gives, else empty), label, note,
  then value=label for each value (a toggle's: on, off)
"""
import json, os, sys
from pathlib import Path
import nxuecvar

ROOT = Path(os.environ.get('NX_SOURCES') or Path(__file__).resolve().parents[2])
BEGIN, END = '# NxNative settings', '# NxNative settings end'   # the window's own lines in env.txt (main.m write_env)
# Rows that do nothing under Machlator, or nothing good. A new row of settings.tsv is shown, in English until it has a text below
HIDDEN = {
    'DM_FRAMEGEN': 'the generated frame is shown on a display link, which Machlator has not (DM_PRESENT_LINK=0)',
    'DM_HDR': 'a grey picture on some phones',
    'DM_FULLSCREEN': 'a Mac window', 'DM_PAUSE_ON_FOCUS_LOSS': 'a Mac window', 'DM_WINDOW_TOP': 'a Mac window', 'DM_KBD_PLAYER': 'Mac keyboards', 'DM_PAD_BACKGROUND': 'a Mac window',
    'DM_SW2': 'no Bluetooth of its own', 'DM_MIC': 'no microphone', 'DM_MIC_GAIN': 'no microphone', 'DM_NETWORK': 'not tried', 'DM_METAL_HUD': 'Machlator has its own',
    'DM_PSO_MTL4': 'the pipelines are kept by Machlator', 'DM_PSO_PREBUILD': 'the same', 'DM_PSO_WARM_MAX': 'the same; the preparing before the first frame stops by itself when memory runs short',
}
NOTES = {'DM_NVN_ANISO': 'Sharper ground and walls seen at an angle.', 'DM_PRESENT_UPSCALE': 'Sharper where the game draws fewer pixels than the screen has. More work for the graphics chip. Needs Machlator 0.5.84.',
         'DM_UPSCALER': 'MetalFX in place of the enlarging the game does itself. Needs Machlator 0.5.84.'}   # in place of a note about Macs
SECTIONS = {'Game': 'Игра', 'Controls': 'Управление', 'Performance': 'Производительность'}
# Russian: label, note, and the options that are not numbers
RUSSIAN = {
    'DM_FPS_TARGET': ('Частота кадров', '', {'30': '30 к/с', '40': '40 к/с', '60': '60 к/с', '120': '120 к/с'}),
    'DM_DYNAMIC_RESOLUTION': ('Динамическое разрешение', 'Игра сама снижает разрешение, когда не успевает. Выключено: всегда полное разрешение выбранного режима.', {}),
    'DM_RENDER_SCALE': ('Масштаб картинки', 'Меньше: быстрее и холоднее, но мутнее.', {}),
    'DM_PRESENT_UPSCALE': ('Увеличение картинки до экрана', 'MetalFX чётче, когда игра рисует меньше точек, чем у экрана. Видеочипу работы больше. Нужен Machlator 0.5.84.', {'off': 'Простое', 'metalfx': 'MetalFX'}),
    'DM_UPSCALER': ('Увеличение внутри игры', 'MetalFX вместо собственного увеличения игры. Нужен Machlator 0.5.84.', {'game': 'Как в игре', 'metalfx': 'MetalFX'}),
    'DM_OPMODE': ('Режим консоли', 'Портативный режим рисует в меньшем разрешении: он быстрее.', {'1': 'В доке', '0': 'Портативный'}),
    'DM_DISPLAY_RES': ('Разрешение телевизора', 'Чем выше, тем медленнее и горячее.', {'auto': 'Автоматически'}),
    'DM_NVN_ANISO': ('Фильтрация текстур', 'Чётче пол и стены, видимые под углом.', {'0': 'Как в игре'}),
    'DM_LANG': ('Язык игры', '', {}),
    'DM_AUDIO_MUTE': ('Без звука', '', {}),
    'DM_RUMBLE': ('Вибрация', '', {}),
    'DM_RUMBLE_GAIN': ('Сила вибрации', '', {}),
    'DM_RUMBLE_MIN': ('Не замечать вибрацию слабее', '', {}),
    'DM_PAD_PRESS_TO_JOIN': ('Геймпад подключается по нажатию кнопки', '', {}),
    'DM_PAD_LETTERS': ('Кнопки по буквам, а не по местам', 'A, B, X и Y игры там, где эти буквы на вашем геймпаде.', {}),
    'DM_STICK_DEADZONE_L': ('Мёртвая зона левого стика', '', {'default': 'Как в игре', '0': 'Нет'}),
    'DM_STICK_DEADZONE_R': ('Мёртвая зона правого стика', '', {'default': 'Как в игре', '0': 'Нет'}),
    'DM_UE_RESOLUTION': ('Размер 3D-картинки', 'Меньше точек в 3D, меню остаются чёткими: видеочипу меньше работы и нагрева, картинка мягче.', {'game': 'Как в игре'}),
    'DM_UE_SHADOWS': ('Тени', 'Низкие: тени видны ближе, мелкие предметы их не отбрасывают.', {'game': 'Как в игре', 'low': 'Низкие', 'off': 'Выключены'}),
    'DM_UE_FOG': ('Объёмный туман', 'Выключен: без лучей света в тумане, обычный туман остаётся.', {'game': 'Как в игре', 'off': 'Выключен'}),
    'DM_UE_TRANSLUCENCY': ('Свет в дыму и стекле', 'Низкий: свет без сглаживания. Выключен: лампы не освещают дым и прозрачные предметы, они могут стать темнее.', {'game': 'Как в игре', 'low': 'Низкий', 'off': 'Выключен'}),
    'DM_UE_AO': ('Затенение в углах', 'Выключено: углы и щели без мягкой тени.', {'game': 'Как в игре', 'off': 'Выключено'}),
    'DM_UE_REFLECTIONS': ('Отражения', 'Выключены: вода и полы отражают меньше.', {'game': 'Как в игре', 'off': 'Выключены'}),
    'DM_UE_EFFECTS': ('Эффекты объектива', 'Выключены: без размытия движения, глубины резкости, бликов, цветной каймы и лучей света, если они есть в игре.', {'game': 'Как в игре', 'off': 'Выключены'}),
    'DM_NVN_DRS_HOLD': ('Размер 3D-картинки', 'Низкий и постоянный: больше всего кадров и без скачков картинки, но она мягче. Полный и постоянный: чётче всего, но видеочипу намного больше работы.',
                        {'low': 'Низкий, постоянный', 'game': 'Меняется от нагрузки', 'full': 'Полный, постоянный'}),
    'DM_PRESENT_SNAP': ('Запас кадров', 'Ровнее, но картинка запаздывает до одного кадра.', {}),
    'DM_NVN_ENC_THREAD': ('Отдельный поток для графики', 'Выключать только для проверки: без него обычно медленнее.', {}),
    'DM_FPS_HOLD': ('Держать ровный шаг, когда кадры опаздывают', '', {}),
}
LANGUAGES = {'en-US': 'Английский (США)', 'en-GB': 'Английский (Великобритания)', 'ja': 'Японский', 'fr': 'Французский', 'de': 'Немецкий', 'es-419': 'Испанский (Латинская Америка)', 'es': 'Испанский',
             'it': 'Итальянский', 'nl': 'Нидерландский', 'fr-CA': 'Французский (Канада)', 'pt': 'Португальский', 'ru': 'Русский', 'ko': 'Корейский', 'zh-Hant': 'Китайский (традиционный)',
             'zh-Hans': 'Китайский (упрощённый)', 'pt-BR': 'Португальский (Бразилия)', 'pl': 'Польский', 'th': 'Тайский'}
UNKNOWN_LANGUAGES = 'Игра не говорит, какие языки в ней есть: некоторых из списка может не быть.'


def first_line(p):
    try: return p.read_text(encoding='utf-8').split('\n')[0].strip()
    except OSError: return ''


def own_lines(path):
    """The variables the player's own lines of an env.txt set, the window's left out → {variable: value}; the first line of a variable counts, as for the engine's launcher"""
    try: text = Path(path).read_text(encoding='utf-8', errors='replace')
    except OSError: return {}
    out, ours = {}, False
    for ln in text.splitlines():
        s = ln.strip()
        if s == BEGIN: ours = True
        elif s == END: ours = False
        elif not ours and s and not s.startswith('#'):
            k, eq, v = s.partition('=')
            if eq and k: out.setdefault(k.strip(), v)
    return out


def listed(app):
    """The game's settings as docs/launcher.schema.json has them"""
    res = Path(app) / 'Contents/Resources'; dm = res / 'dm'
    if (dm / 'launcher.json').is_file(): return json.loads((dm / 'launcher.json').read_text(encoding='utf-8'))['settings']
    title = first_line(dm / 'title.txt')
    if not title: raise ValueError('the game brings no list of settings')
    nxuecvar.ensure(dm)   # a game prepared before there was such a file
    sys.path[:0] = [p for p in (str(ROOT / 'dm/games'), str(ROOT / 'dm/tools')) if p not in sys.path]
    import settings
    want = {'SETTINGS_PLATFORM': 'mac', 'GFXAPI': 'nvn', 'DM_LANG': first_line(dm / 'language.txt') or 'en-US'}
    was = {k: os.environ.get(k) for k in want}
    all_rows, microphone = settings.rows, settings.nso_syms.audio_input_capable
    os.environ.update(want)
    # Hidden rows ask the game's modules questions whose answers nobody reads: a large game's are some hundred MB
    settings.nso_syms.audio_input_capable = lambda _: False
    settings.rows = lambda: ((n, [*c[:4], 'always', *c[5:]] if c[0] in HIDDEN and c[4].startswith(('vi-', 'mac-')) else c) for n, c in all_rows() if c[0] != 'DM_HDR')
    try: return settings.build(title, dm, res / 'control.nacp')['settings']
    except SystemExit as e: raise ValueError(str(e.code)) from None
    finally:
        settings.rows, settings.nso_syms.audio_input_capable = all_rows, microphone
        for k, v in was.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v


def steps(s):
    """A range as a list of choices: [value, label in per cent]"""
    n = round((s['max'] - s['min']) / s['step']); base = s.get('base')
    out = []
    for i in range(n + 1):
        v = round(s['min'] + i * s['step'], 4); label = f'{v * 100:.0f}%'
        if base: label += ' ({}, {})'.format(*('x'.join(str(round(x * v)) for x in base[k]) for k in ('docked', 'handheld')))
        out.append([f'{v:g}', label])
    return out


def rows(app, language, own=True):
    """language: ru or anything else for English; own: with the values of the player's own lines → the lines described above"""
    russian, fixed, out = language == 'ru', own_lines(Path(app) / 'Contents/Resources/dm/env.txt') if own else {}, []
    for s in listed(app):
        var = s['env']
        if var in HIDDEN: continue
        label, note, default = s['label'], NOTES.get(var, s.get('note', '')), str(s['default'])
        toggle = s['kind'] == 'toggle'
        if toggle: options = [[s['on'], 'on'], [s['off'], 'off']]
        elif s['kind'] == 'range':
            options = steps(s)
            default = min(options, key=lambda o: abs(float(o[0]) - float(default)))[0]
        else: options = [list(map(str, o)) for o in s['options']]
        if russian and var in RUSSIAN:
            label, text, names = RUSSIAN[var]
            note = UNKNOWN_LANGUAGES if var == 'DM_LANG' and note else text
            if var == 'DM_LANG': names = LANGUAGES
            options = [[v, names.get(v, n)] for v, n in options]
        value = fixed.get(var, '')
        if value and value not in [v for v, _ in options] and not toggle: options.append([value, value])
        if not toggle: options = [[v, n + (' - обычно' if russian else ' - default') if v == default != 'default' else n] for v, n in options]
        section = SECTIONS.get(s['section'], s['section']) if russian else s['section']
        line = [var, 'toggle' if toggle else 'choice', section, default, s.get('needs', ''), value, label, note, *(f'{v}={n}' for v, n in options)]
        out.append('\t'.join(' '.join(str(f).split()) for f in line))
    return '\n'.join(out)


LISTS = {'en': 'nxnative-settings.en.tsv', 'ru': 'nxnative-settings.ru.tsv'}


def write_lists(app, version):
    """The rows in both languages for Machlator's page of the game, in dm; the first line: '# ' and the version of NxNative they are from. The player's own lines are left out: Machlator
    reads env.txt itself, which may change after this"""
    dm = Path(app) / 'Contents/Resources/dm'
    for language, name in LISTS.items():
        part = dm / (name + '.part')
        part.write_text(f'# {version}\n{rows(app, language, own=False)}\n', encoding='utf-8', newline='\n')
        os.replace(part, dm / name)
