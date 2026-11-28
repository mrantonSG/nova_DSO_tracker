"""window.t (templates/base.html) inserts parameter values literally.

The real function is cut out of base.html and run in node. Passed to
String.replace as a plain string, a value such as "$&" or "$'" is a
replacement pattern; an object ID the user typed (searching_simbad_for) must
still come back exactly as typed.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
BASE_HTML = REPO / "templates" / "base.html"
NODE = shutil.which("node")

STRINGS = {
    "one": "Searching SIMBAD for {id}…",
    "two": "{id} → {id} ({n})",
}

_DRIVER = r"""
'use strict';
const fs = require('fs');
const vm = require('vm');
const [srcFile, inFile] = process.argv.slice(2);
const input = JSON.parse(fs.readFileSync(inFile, 'utf8'));
const ctx = { console: { warn: () => {} }, novaI18n: input.strings };
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(srcFile, 'utf8'), ctx, { filename: 'window_t.js' });
process.stdout.write(JSON.stringify(
    input.cases.map(([key, params]) => ctx.window.t(key, params === null ? undefined : params))));
"""


def _window_t_source():
    text = BASE_HTML.read_text(encoding="utf-8")
    start = text.index("window.t = function(key, params) {")
    end = text.index("\n    };", start) + len("\n    };")
    return text[start:end]


def _expected(key, params):
    if key not in STRINGS:
        return key
    text = STRINGS[key]
    for name, value in (params or {}).items():
        text = text.replace("{" + name + "}", str(value))
    return text


CASES = [
    ("one", {"id": "$&"}),
    ("one", {"id": "$'"}),
    ("one", {"id": "$`"}),
    ("one", {"id": "$$"}),
    ("one", {"id": "$1 $<x>"}),
    ("one", {"id": "M 31"}),
    ("two", {"id": "a$&b", "n": 5}),
    ("one", None),
    ("missing_key", None),
]


def test_window_t_inserts_values_literally(tmp_path):
    if NODE is None:
        pytest.skip("node is not installed")
    src = tmp_path / "window_t.js"
    src.write_text(_window_t_source(), encoding="utf-8")
    driver = tmp_path / "driver.cjs"
    driver.write_text(_DRIVER, encoding="utf-8")
    inp = tmp_path / "in.json"
    inp.write_text(json.dumps({"strings": STRINGS, "cases": CASES}), encoding="utf-8")

    proc = subprocess.run([NODE, str(driver), str(src), str(inp)],
                          capture_output=True, text=True, timeout=30)

    assert proc.returncode == 0, proc.stderr
    got = json.loads(proc.stdout)
    assert got == [_expected(key, params) for key, params in CASES]
