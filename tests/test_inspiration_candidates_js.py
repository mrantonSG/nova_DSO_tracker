"""Inspiration shows every match when the list is filtered (typed filter or Show:).

selectInspirationCandidates() and filterCandidates() are cut out of
templates/_inspiration_section.html and run in node. The quality tiers (Gold > 40°/45 min,
else Silver, else Bronze, else the first 50) only pick highlights from the unfiltered list:
with Show: = In Planning, a set where some objects pass Gold used to drop the lower ones
(NGC 2170 at 35.8°, Barnard 33 at 39.7°), while a typed filter matching one of them alone
fell through to Silver and showed it. A filtered list keeps every match except objects
with an error.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
TEMPLATE = REPO / "templates" / "_inspiration_section.html"
NODE = shutil.which("node")

_DRIVER = r"""
'use strict';
const fs = require('fs');
const vm = require('vm');
const [templateFile, inFile] = process.argv.slice(2);

function cut(source, start) {
    let i = source.indexOf('{', source.indexOf(')', start)), depth = 0;
    for (; i < source.length; i++) {
        const ch = source[i], nx = source[i + 1];
        if (ch === '/' && nx === '/') { i = source.indexOf('\n', i) - 1; continue; }
        if (ch === '/' && nx === '*') { i = source.indexOf('*/', i) + 1; continue; }
        if (ch === '"' || ch === "'" || ch === '`') { for (i++; source[i] !== ch; i++) if (source[i] === '\\') i++; continue; }
        if (ch === '{') depth++;
        if (ch === '}') { depth--; if (depth === 0) return source.slice(start, i + 1); }
    }
    throw new Error('unterminated at ' + start);
}
function fn(src, name) {
    const hits = [...src.matchAll(new RegExp('function\\s+' + name + '\\s*\\(', 'g'))];
    if (hits.length !== 1) throw new Error(`${name}: ${hits.length} declarations`);
    return cut(src, hits[0].index);
}

const src = fs.readFileSync(templateFile, 'utf8');
const script = fn(src, 'filterCandidates') + '\n' + fn(src, 'selectInspirationCandidates') + '\n';
if (process.env.PRINT_SCRIPT) { process.stdout.write(script); process.exit(0); }

const context = { console: { warn() {} } };
vm.createContext(context);
vm.runInContext(script, context);

const cases = JSON.parse(fs.readFileSync(inFile, 'utf8'));
const out = {};
for (const [name, c] of Object.entries(cases)) {
    const data = c.data;
    const before = data.map(o => o.Object);
    const result = context.selectInspirationCandidates(data, c.filtered);
    result.reverse(); // the caller sorts: the source must not move
    out[name] = {
        names: result.map(o => o.Object).reverse(),
        sameArray: result === data,
        sourceUnchanged: JSON.stringify(data.map(o => o.Object)) === JSON.stringify(before),
    };
}
process.stdout.write(JSON.stringify(out));
"""


def _obj(name, max_alt, duration, **extra):
    return {"Object": name, "Max Altitude (°)": max_alt, "Observable Duration (min)": duration, **extra}


# The VPS case: 4 In Planning objects pass Gold, two Orion objects culminate below 40°
PLANNING = [
    _obj("M31", 75.2, 480),
    _obj("NGC 2170", 35.8, 120),
    _obj("M42", 41.5, 150),
    _obj("Barnard 33", 39.7, 140),
    _obj("NGC 7000", 82.0, 300),
    _obj("M45", 66.3, 420),
]
GOLD = ["M31", "M42", "NGC 7000", "M45"]


def _run(tmp_path, cases):
    in_file = tmp_path / "cases.json"
    in_file.write_text(json.dumps(cases))
    driver = tmp_path / "driver.js"
    driver.write_text(_DRIVER)
    proc = subprocess.run(
        [NODE, str(driver), str(TEMPLATE), str(in_file)],
        capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


pytestmark = pytest.mark.skipif(NODE is None, reason="node not installed")


def test_filtered_list_shows_every_match(tmp_path):
    out = _run(tmp_path, {"c": {"data": PLANNING, "filtered": True}})["c"]
    assert out["names"] == [o["Object"] for o in PLANNING]


def test_filtered_list_drops_only_errored_objects(tmp_path):
    data = PLANNING + [_obj("NGC 1499", 70.0, 400, error="SIMBAD lookup failed")]
    out = _run(tmp_path, {"c": {"data": data, "filtered": True}})["c"]
    assert "NGC 1499" not in out["names"]
    assert "NGC 2170" in out["names"] and "Barnard 33" in out["names"]
    assert out["names"] == [o["Object"] for o in PLANNING]


def test_unfiltered_list_keeps_gold_tier(tmp_path):
    out = _run(tmp_path, {"c": {"data": PLANNING, "filtered": False}})["c"]
    assert out["names"] == GOLD


def test_unfiltered_falls_back_to_silver_then_first_50(tmp_path):
    silver_data = [_obj("NGC 2170", 35.8, 120), _obj("Low", 10.0, 20)]
    nothing = [_obj(f"Below {i}", -5.0, 0) for i in range(60)]
    out = _run(tmp_path, {
        "silver": {"data": silver_data, "filtered": False},
        "failsafe": {"data": nothing, "filtered": False},
    })
    assert out["silver"]["names"] == ["NGC 2170"]
    assert out["failsafe"]["names"] == [f"Below {i}" for i in range(50)]


def test_result_is_a_copy(tmp_path):
    out = _run(tmp_path, {
        "filtered": {"data": PLANNING, "filtered": True},
        "unfiltered": {"data": PLANNING, "filtered": False},
    })
    for case in out.values():
        assert case["sameArray"] is False
        assert case["sourceUnchanged"] is True
