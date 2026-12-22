"""How far dm/tools/patch_nso.py is, seen from beside it: twice a second its thread is looked at, which step of the file it is in and what address of the game's code that step has reached.
The rewriter itself says nothing while it works (many minutes for a large game) and is not changed for this. The same look carries the player's Stop into it."""
import ctypes, sys, threading, time

TOOL = 'patch_nso.py'
# (name for the log, the text its first line begins with, share of the whole time). The window has the same steps in the same order (main.m rewriting_step)
STEPS = (('engine patches', '', .08),
         ('all instructions', '# ---- Linear scan to find all rewrite points', .06),
         ('jump tables', 'import jump_solver', .53),
         ('patching', 'def put_branch(at, to)', .02),
         ('spin waits', '# ---- Spin waits (every module)', .29),
         ('writing', "with open(os.path.join(outdir, 'build_src.sha256')", .02))
# The loops with an address to go by: (step, the text the loop begins with, the global name that holds it)
LOOPS = ((1, 'for o in sorted({o for s, e in CODE_RANGES for o in nso_code.words_like_any(', 'o'), (2, 'for fa, fb in funcs:\n    if bisect.bisect_left(apart, fa)', 'fa'), (3, 'for a in sorted(kinds):\n    if a in done: continue\n    use_area(a)', 'a'))


def places(text):
    """→ (the line each step begins at, {step: (its loop's line, name)}); ValueError when the rewriter has changed so that one is not found once (stage.py asks when the app is built)"""
    def line(what):
        if not what: return 1
        at = ('\n' + text).find('\n' + what)
        if at < 0 or ('\n' + text).find('\n' + what, at + 1) >= 0: raise ValueError(f'{TOOL}: no single line begins with {what!r}')
        return text.count('\n', 0, at) + 1
    begin = [line(s[1]) for s in STEPS]
    if begin != sorted(begin): raise ValueError(f'{TOOL}: its steps are in another order')
    for need in ('def spin_heads_with_region(first, step):', 'def spin_region(T, '):
        if ('\n' + text).count('\n' + need) != 1: raise ValueError(f'{TOOL}: no single {need!r}')
    return begin, {s: (line(what), name) for s, what, name in LOOPS}


class Watch:
    """with Watch(path of the tool, tell): tell(step from 0, share of the whole done) from another thread; what tell raises is raised in the tool"""
    def __init__(self, path, tell, log=None):
        self.tell, self.log, self.thread = tell, log, None
        self.me, self.end, self.lock, self.raised, self.on = threading.get_ident(), threading.Event(), threading.Lock(), False, True
        self.step, self.best, self.began = -1, 0.0, time.monotonic()
        try: self.throw = ctypes.pythonapi.PyThreadState_SetAsyncExc
        except AttributeError: self.throw = lambda *_: 0   # not to be found from here: Stop then waits for the end of the module
        try:
            with open(path, encoding='utf-8') as f: self.begin, self.loops = places(f.read())
        except ValueError as e:
            self.begin, self.loops = None, {}   # still there to stop it
            if log: print(f'[YELLOW] translate: {e}', file=log, flush=True)

    def __enter__(self):
        self.thread = threading.Thread(target=self.run, daemon=True); self.thread.start()
        return self

    def __exit__(self, *_):
        try: self.end.set()
        finally:
            with self.lock:
                self.on = False
                if self.raised: self.throw(ctypes.c_ulong(self.me), None)   # one that has not come through yet must not come later
        return False

    def run(self):
        while not self.end.wait(0.5):
            try: self.tell(*self.look())
            except BaseException as e:
                with self.lock:
                    if self.on: self.raised = True; self.throw(ctypes.c_ulong(self.me), ctypes.py_object(type(e)))
                return

    def look(self):
        try: self.best = max(self.best, self.share())
        except (LookupError, TypeError, ValueError, AttributeError, ZeroDivisionError): pass   # between two states of the tool: the next look will do
        return max(self.step, 0), self.best

    def share(self):
        f = sys._current_frames().get(self.me); head = region = None
        while f and not (f.f_code.co_name == '<module>' and f.f_code.co_filename.endswith(TOOL)):
            if f.f_code.co_name == 'spin_region': head = f.f_locals.get('T')
            elif f.f_code.co_name == 'spin_heads_with_region': region = f.f_locals.get('first'), f.f_locals.get('step')
            f = f.f_back
        if not f or not self.begin: return 0.0
        at, names = f.f_lineno, f.f_globals
        step = max(i for i, b in enumerate(self.begin) if b <= at)
        if step > self.step:
            self.step = step
            if self.log: print(f'[translate] {STEPS[step][0]} from {time.monotonic() - self.began:.0f} s on', file=self.log, flush=True)
        size, part = names.get('TEXT_END') or 0, 0.0
        if step in self.loops and size:
            line, name = self.loops[step]
            if at >= line: part = names[name] / size
        elif step == 4 and head is not None: part = (region[0] + head / size) / region[1] if region else head / size   # with several workers every step-th head at a time (spin_heads_with_region)
        elif step == 0: part = at / self.begin[1]
        return sum(s[2] for s in STEPS[:step]) + STEPS[step][2] * min(max(part, 0.0), 1.0)
