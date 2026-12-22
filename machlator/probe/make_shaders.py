#!/usr/bin/env python3
"""The probe's shaders: small compute programs assembled here from the instruction encoders of dm/gfx/tests (no game's code), and what the translation chain's own programs make of them.
Usage: make_shaders.py <output folder> <dmsh_xlate> <spirv-cross>"""
import hashlib, json, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'dm/gfx/tests'))
from test_dmsh_maxwell_prmt import program   # noqa: E402

out, xlate, cross = Path(sys.argv[1]).resolve(), sys.argv[2], sys.argv[3]
out.mkdir(parents=True, exist_ok=True)
jobs = []
for form in ('r', 'i', 'c', 'rc'):
    for mode in range(7):
        for inv, pred in ((False, 7), (True, 0)):
            key = f'prmt_{form}{mode}{"_p" if inv else ""}'
            (out / f'{key}.bin').write_bytes(program(form, mode, pred=pred, inv=inv))
            jobs.append(dict(key=key, stage='cs', arch='sm50', code=f'{key}.bin', tex={}, img={}, attr={}, fout={}, local=[32, 1, 1], debug=True, reduced=True, shared=512))
expected = {}
with tempfile.TemporaryDirectory() as tmp:
    (Path(tmp) / 'jobs.json').write_text(json.dumps([dict(j, code=str(out / j['code'])) for j in jobs]))
    subprocess.run([xlate, f'{tmp}/jobs.json', tmp], check=True)
    for j in jobs:
        spv = Path(tmp) / f'{j["key"]}.spv'
        msl = subprocess.run([cross, '--msl', '--msl-version', '30200', '--msl-argument-buffers', '--msl-texture-buffer-native', '--msl-pad-fragment-output', str(spv)],
                             capture_output=True, check=True).stdout
        expected[j['key']] = {'spv': hashlib.sha256(spv.read_bytes()).hexdigest(), 'msl': hashlib.sha256(msl.rstrip(b'\n')).hexdigest()}
(out / 'jobs.json').write_text(json.dumps(jobs))
(out / 'expected.json').write_text(json.dumps(expected))
print(f'{len(jobs)} shaders')
