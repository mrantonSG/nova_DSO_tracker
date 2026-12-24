"""The Sky tab (static/js/nova_sky.js), its place in the page and the Show: menu rule.

The functions before create() run in node on the real engine files and the committed star
data: positions against NovaAstro.altAz(), the night and start time, "Usable tonight"
against the Observable column of nova_dashboard_rows.js, the limit line, the pictures and
the escaping. matchesShow() is cut out of dashboard.js; that every view hands it the
imaged state is checked in the source.
"""

import json
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest
import pytz

REPO = Path(__file__).resolve().parent.parent
STATIC_JS = REPO / "static" / "js"
NODE = shutil.which("node")
ENGINE_FILES = ("nova_astro.js", "nova_transit.js", "nova_dashboard_rows.js", "nova_planets.js", "nova_sky.js")

BERLIN = {"name": "Berlin", "lat": 52.52, "lon": 13.405, "timezone": "Europe/Berlin"}
PERTH = {"name": "Perth", "lat": -31.95, "lon": 115.86, "timezone": "Australia/Perth"}
TROMSO = {"name": "Tromso", "lat": 69.65, "lon": 18.96, "timezone": "Europe/Oslo"}
MASK = [[30.0, 25.0], [90.0, 45.0], [180.0, 30.0], [270.0, 35.0]]
LIBRARY = [  # name, RA (h), Dec
    ("M31", 0.712, 41.27), ("M42", 5.588, -5.39), ("NGC 7000", 20.98, 44.5), ("M8", 18.06, -24.38),
    ("M81", 9.926, 69.07), ("NGC 104", 0.402, -72.08), ("M13", 16.69, 36.46), ("M83", 13.617, -29.87),
]


def _inputs(site, mask=None, threshold=20.0, interval=10, calc_invisible=False):
    return {"location": {**site, "altitude_threshold": threshold, "sampling_interval": interval,
                         "horizon_mask": mask or []},
            "settings": {"calc_invisible": calc_invisible}, "skyglow": []}


def _ms(site, *wall):
    return int(pytz.timezone(site["timezone"]).localize(datetime(*wall)).timestamp() * 1000)


_DRIVER = r"""
'use strict';
const fs = require('fs'), vm = require('vm');
const [dash, data, body, outFile, ...engines] = process.argv.slice(2);
const c = { console };
c.self = c; c.globalThis = c;
vm.createContext(c);
for (const f of engines) vm.runInContext(fs.readFileSync(f, 'utf8'), c, { filename: f });
const src = fs.readFileSync(dash, 'utf8');
// A function of dashboard.js: up to the closing brace at its own indentation
const cut = name => {
    const at = src.indexOf('function ' + name + '('), line = src.lastIndexOf('\n', at) + 1;
    const end = '\n' + src.slice(line, at) + '}\n';
    return src.slice(at, src.indexOf(end, at) + end.length);
};
const statuses = src.match(/const SHOW_FILTER_STATUSES = \{[\s\S]*?\};/)[0];
vm.runInContext(statuses + '\nfunction getShowFilter() { return "all"; }\n' + cut('isImagedRow') + cut('matchesShow')
    + 'this.Show = { isImagedRow, matchesShow };', c);
const input = JSON.parse(fs.readFileSync(0, 'utf8') || 'null');
const run = new Function('S', 'A', 'R', 'Show', 'stars', 'x', 'sandbox', fs.readFileSync(body, 'utf8'));
const stars = JSON.parse(fs.readFileSync(data, 'utf8'));
fs.writeFileSync(outFile, JSON.stringify(run(c.NovaSky, c.NovaAstro, c.NovaDashboardRows, c.Show, stars, input, c)));
"""


@pytest.fixture
def js(tmp_path):
    """js(body, x): what `body` returns; S, A, R, Show, stars and x are in scope."""
    if NODE is None:
        pytest.skip("node is not installed")
    (tmp_path / "driver.cjs").write_text(_DRIVER)

    def run(body, x=None):
        (tmp_path / "body.js").write_text(body)
        done = subprocess.run(
            [NODE, str(tmp_path / "driver.cjs"), str(STATIC_JS / "dashboard.js"),
             str(REPO / "static" / "data" / "sky_data.json"), str(tmp_path / "body.js"), str(tmp_path / "out.json"),
             *[str(STATIC_JS / f) for f in ENGINE_FILES]],
            input=json.dumps(x), capture_output=True, text=True, timeout=60, env={"TZ": "Asia/Singapore"})
        assert done.returncode == 0, done.stderr
        return json.loads((tmp_path / "out.json").read_text())
    return run


# --- positions ---------------------------------------------------------------------------

def test_positions_agree_with_the_engine(js):
    """Both hemispheres, the equator and near the pole; angle on the sky, in arcseconds."""
    worst = js("""
        let worst = 0;
        for (const [lat, lon] of [[52.52, 13.4], [-31.95, 115.86], [1.35, 103.8], [89.9, 0]])
            for (const ms of [Date.UTC(2026, 0, 15, 22), Date.UTC(2026, 6, 1, 3, 17)]) {
                const sky = S.skyAt(ms, lat, lon);
                for (let ra = 0; ra < 24; ra += 1.7) for (let dec = -89; dec <= 89; dec += 17.8) {
                    const h = S.turn(sky, S.unit(ra * 15, dec)), e = A.altAz(ra, dec, lat, lon, ms);
                    const a = e.alt * Math.PI / 180, z = e.az * Math.PI / 180;
                    const u = [Math.cos(a) * Math.cos(z), Math.cos(a) * Math.sin(z), Math.sin(a)];
                    worst = Math.max(worst, Math.hypot(h[0] - u[0], h[1] - u[1], h[2] - u[2]) * 206265);
                }
            }
        return worst;""")
    assert worst < 1.0


# --- the night and the start time ----------------------------------------------------------

def test_night_runs_from_sunset_to_sunrise(js):
    x = {"inputs": _inputs(BERLIN), "now": _ms(BERLIN, 2026, 1, 15, 21, 0)}
    n = js("return S.nightFor(x.inputs, x.now, null);", x)
    assert n["date"] == "2026-01-15"
    assert n["start"] <= n["sunset"] < n["dusk"] < n["dawn"] < n["sunrise"] <= n["end"]
    assert n["start"] % 300000 == 0 and n["end"] % 300000 == 0
    assert 14 * 3600e3 < n["end"] - n["start"] < 17 * 3600e3


def test_nights_without_sunset_or_darkness(js):
    """Midnight sun and polar night: noon to noon. A bright Berlin night: no dusk or dawn."""
    summer, winter, berlin = js("""return x.map(c => {
        const n = S.nightFor(c.inputs, c.now, null);
        return { n: n, start: S.startTime(n, c.inputs.location, c.now, null),
                 usable: S.usableTonight(0.712, 41.27, c.inputs, n) }; });""", [
        {"inputs": _inputs(TROMSO), "now": _ms(TROMSO, 2026, 6, 21, 22, 0)},
        {"inputs": _inputs(TROMSO), "now": _ms(TROMSO, 2026, 12, 21, 15, 0)},
        {"inputs": _inputs(BERLIN), "now": _ms(BERLIN, 2026, 6, 21, 15, 0)},
    ])
    for o, day in ((summer, (2026, 6, 21)), (winter, (2026, 12, 21))):
        assert o["n"]["sunset"] is None and o["n"]["sunrise"] is None
        assert o["n"]["start"] == _ms(TROMSO, *day, 12, 0)
        assert o["n"]["end"] - o["n"]["start"] == 86400000
    # Midnight sun: 22:00 is not night, so 23:00. Polar night: the Sun is down, so now.
    assert summer["start"] == {"time": _ms(TROMSO, 2026, 6, 21, 23, 0), "live": False}
    assert winter["start"] == {"time": _ms(TROMSO, 2026, 12, 21, 15, 0), "live": True}
    assert berlin["n"]["sunset"] and berlin["n"]["sunrise"]
    assert berlin["n"]["dusk"] is None and berlin["n"]["dawn"] is None


def test_start_time(js):
    cases = {  # now, simulated date, expected time, live
        "night": (_ms(BERLIN, 2026, 1, 15, 21, 3), None, _ms(BERLIN, 2026, 1, 15, 21, 3), True),
        "after midnight": (_ms(BERLIN, 2026, 1, 16, 2, 0), None, _ms(BERLIN, 2026, 1, 16, 2, 0), True),
        "afternoon": (_ms(BERLIN, 2026, 1, 15, 14, 0), None, _ms(BERLIN, 2026, 1, 15, 23, 0), False),
        "simulated": (_ms(BERLIN, 2026, 1, 15, 21, 0), "2026-03-10", _ms(BERLIN, 2026, 3, 10, 23, 0), False),
    }
    out = js("""return Object.fromEntries(Object.entries(x.cases).map(([k, c]) => {
        const n = S.nightFor(x.inputs, c[0], c[1]);
        return [k, S.startTime(n, x.inputs.location, c[0], c[1])]; }));""",
             {"inputs": _inputs(BERLIN), "cases": cases})
    for name, (_, _, expected, live) in cases.items():
        assert out[name] == {"time": expected, "live": live}, name


def test_eleven_pm_is_kept_inside_the_night(js):
    """Just south of the Arctic circle the June Sun sets after 23:00."""
    late = {**TROMSO, "lat": 64.5, "lon": 14.0}
    x = {"inputs": _inputs(late), "now": _ms(late, 2026, 6, 10, 15, 0)}
    night, start = js("""const n = S.nightFor(x.inputs, x.now, null);
        return [n, S.startTime(n, x.inputs.location, x.now, null)];""", x)
    assert night["start"] > _ms(late, 2026, 6, 10, 23, 0)
    assert start == {"time": night["start"], "live": False}


# --- usable tonight ------------------------------------------------------------------------

@pytest.mark.parametrize("site,day", [(BERLIN, (2026, 1, 15)), (BERLIN, (2026, 6, 21)), (PERTH, (2026, 6, 15)),
                                      (TROMSO, (2026, 6, 21)), (TROMSO, (2026, 12, 21))])
@pytest.mark.parametrize("calc_invisible", [False, True])
def test_usable_tonight_is_the_observable_column(js, site, day, calc_invisible):
    masks = {"no mask": None, "mask": MASK, "one-point mask": [[120.0, 60.0]]}
    x = {"now": _ms(site, *day, 21, 0),
         "inputs": {k: _inputs(site, m, calc_invisible=calc_invisible) for k, m in masks.items()},
         "library": [{"Object": n, "RA (hours)": ra, "DEC (degrees)": dec} for n, ra, dec in LIBRARY]}
    out = js("""return Object.entries(x.inputs).flatMap(([k, inputs]) => {
        const n = S.nightFor(inputs, x.now, null);
        return R.rows({ inputs: inputs, library: x.library, nowMs: x.now, simDate: null }).map(r =>
            [k + ' ' + r.Object, r['Observable Duration (min)'],
             S.usableTonight(r['RA (hours)'], r['DEC (degrees)'], inputs, n), n]); });""", x)
    assert len(out) == 3 * len(LIBRARY)
    for name, minutes, usable, night in out:
        assert usable["minutes"] == minutes, name
        if usable["state"] == "ok":
            assert minutes > 0, name
            assert night["start"] <= usable["from"] <= usable["to"] <= night["end"], name
        else:
            assert minutes == 0 and usable["from"] is None and usable["to"] is None, name


# --- the limit -----------------------------------------------------------------------------

def test_limit_is_the_mask_floored_at_the_threshold(js):
    x = [_inputs(BERLIN, m)["location"] for m in (None, [[120.0, 60.0]], MASK, [[0, 5], [90, 40], [180, 5]])]
    out = js("""return x.map(loc => {
        const l = S.buildLimit(loc), az = [0, 45, 90, 135, 180, 269.95, 359.99];
        return { masked: !!l.mask, at: az.map(a => l.at(a)), ring: l.ring.map(h => S.altOf(h)),
                 engine: az.map(a => A.interpolateHorizon(a, l.mask, loc.altitude_threshold)) }; });""", x)
    for flat in out[:2]:       # no mask, and a single point, which the calculations ignore
        assert flat["masked"] is False
        assert flat["at"] == [20.0] * 7
        assert flat["ring"] == pytest.approx([20.0] * len(flat["ring"]))
    for o in out[2:]:
        assert o["masked"] is True
        assert o["at"] == pytest.approx(o["engine"], abs=0.02)
        assert min(o["ring"]) >= 20 - 1e-9
    assert max(out[2]["ring"]) == pytest.approx(45, abs=1e-6)   # the corner itself is drawn


# --- objects, pictures and text --------------------------------------------------------------

ROW = {"Object": "M27", "Common Name": "Dumbbell Nebula", "Type": "PN", "Constellation": "Vul", "RA (hours)": 19.99,
       "DEC (degrees)": 22.72, "Size": "8", "Magnitude": "7.4", "ActiveProject": False, "project_statuses": [],
       "imaged_minutes": 90.0, "imaged_sessions": 2, "image_url": "https://example.org/a.jpg", "image_credit": "Someone"}


def test_object_from_row(js):
    rows = [ROW] + [{**ROW, "Size": s} for s in ("Not Found", None, "", "0", "NaN")] + [
        {**ROW, "RA (hours)": None}, {**ROW, "ActiveProject": True}, {**ROW, "project_statuses": ["In Progress"]},
        {**ROW, "project_statuses": ["Completed"]}, {**ROW, "imaged_minutes": 0}, {**ROW, "imaged_minutes": None}]
    out = js("return x.map(S.objectFromRow);", rows)
    assert (out[0]["size"], out[0]["mag"], out[0]["minutes"], out[0]["ringed"]) == (8, 7.4, 90, False)
    assert [o["size"] for o in out[1:6]] == [None] * 5
    assert out[6] is None
    assert [o["ringed"] for o in out[7:10]] == [True, True, False]
    assert [o["minutes"] for o in out[10:]] == [0, 0]


def test_pictures_in_order_and_none_of_the_own_for_guests(js):
    def session(name, picture, day, rating=None):
        return {"object_name": name, "image_url": picture, "date_utc": day, "session_rating_subjective": rating}

    index = {
        "projects": [{"target_object_name": "M27", "image_url": "/uploads/u/project.jpg"},
                     {"target_object_name": "M27", "image_url": None}],
        "journalSessions": [
            session("M27", "/uploads/u/old-best.jpg", "2024-01-01", 5),
            session("M27", "/uploads/u/new-best.jpg", "2025-01-01", 5),
            session("M27", "/uploads/u/newest.jpg", "2026-01-01", 2),
            session("M27", None, "2026-02-01", 5),
            session("M31", "/uploads/u/m31.jpg", "2026-02-01")]}
    out = js("""const own = S.ownPictures(x.index), o = S.objectFromRow(x.row), bare = S.objectFromRow(x.bare);
        return { user: S.picturesFor(o, own, false, true), guest: S.picturesFor(o, own, true, true),
                 offline: S.picturesFor(o, own, false, false),
                 script: S.picturesFor(S.objectFromRow(x.script), own, true, true),
                 bareGuest: S.picturesFor(bare, own, true, true), m31: own.get('M31') };""",
             {"index": index, "row": ROW, "bare": {**ROW, "image_url": None},
              "script": {**ROW, "image_url": "javascript:alert(1)"}})
    own = [{"url": f"/uploads/u/{name}.jpg", "credit": ""} for name in ("project", "new-best", "newest")]
    catalog = {"url": "https://example.org/a.jpg", "credit": "Someone"}
    assert out["user"] == own + [catalog]
    assert out["guest"] == [catalog]
    assert out["offline"] == own
    assert out["script"] == [] and out["bareGuest"] == []
    assert out["m31"] == ["/uploads/u/m31.jpg"]


def test_box_text_is_escaped(js):
    evil = '<img src=x onerror="alert(1)">'
    x = {**ROW, "Object": evil, "Common Name": evil + "'", "Type": "<b>", "Constellation": "`&",
         "project_statuses": ["<i>x</i>"]}
    html = js("""const o = S.objectFromRow(x);
        Object.assign(o, { alt: 40, az: 10, usable: { state: 'never' } });
        return S.describeHtml(S.describe(o, { t: k => k + '<u>', time: '<s>', conNames: {}, clock: String,
                                              limit: S.buildLimit({ altitude_threshold: 20 }) }));""", x)
    assert set(re.findall(r"<[^>]*>", html)) == {f"<{end}{tag}>" for tag in ("h2", "p", "dl", "dt", "dd")
                                                 for end in ("", "/")}
    assert "&#60;img src=x onerror=&#34;alert(1)&#34;&#62;" in html


def test_where_an_object_is(js):
    out = js("""const o = S.objectFromRow(x.row), limit = S.buildLimit(x.loc);
        const box = (alt, az) => S.describe(Object.assign({}, o, { alt, az, usable: { state: 'never' } }),
            { t: k => k, time: '', limit, conNames: { Vul: 'Vulpecula' }, clock: String });
        return { at: [-1, 10, 30, 50].map(alt => box(alt, 90).rows[0][1]), subtitle: box(50, 90).subtitle };""",
             {"row": ROW, "loc": _inputs(BERLIN, MASK)["location"]})
    assert out["at"] == ["sky_below_horizon", "sky_below_minimum", "sky_behind_mask", "50° sky_dir_e"]
    assert out["subtitle"] == "Dumbbell Nebula · PN · Vulpecula"


def test_size_and_magnitude_have_one_decimal(js):
    """Imported values are float32 printed in full; the Properties tab shows one decimal too."""
    rows = [{**ROW, "Size": size, "Magnitude": mag} for size, mag in (
        ("1.2000000476837158", "12.920000076293945"), (1.2000000476837158, 12.920000076293945),
        ("8", "7"), ("8", None), (None, "7.4"), ("Not Found", ""))]
    out = js("""return x.map(row => {
        const o = Object.assign(S.objectFromRow(row), { alt: 50, az: 90, usable: { state: 'never' } });
        return S.describe(o, { t: k => k, time: '', limit: S.buildLimit({ altitude_threshold: 20 }), conNames: {},
                               clock: String }).rows.filter(r => /size|magnitude/.test(r[0])); });""", rows)
    both = [["sky_size", "1.2′"], ["sky_magnitude", "12.9"]]
    assert out == [both, both, [["sky_size", "8.0′"], ["sky_magnitude", "7.0"]],
                   [["sky_size", "8.0′"]], [["sky_magnitude", "7.4"]], []]


def test_star_data_is_ready_and_may_be_missing(js):
    out = js("""const d = S.prepareData(stars), part = Object.assign({}, stars);
        delete part.mw;
        return { n: d.n, names: ['Cyg', 'Cygnus', ''].map(c => S.constellationName(c, d.conNames)),
                 mw: d.mw.length, without: S.prepareData(part).mw.length,
                 empty: [null, {}].map(r => { const e = S.prepareData(r);
                     return [e.n, e.con.length, e.named.length, e.mw.length]; }) };""")
    assert out["n"] > 20000 and out["mw"] > 0 and out["without"] == 0
    assert out["names"] == ["Cygnus", "Cygnus", ""]
    assert out["empty"] == [[0, 0, 0, 0]] * 2


# --- the Show: menu --------------------------------------------------------------------------

def test_show_rule(js):
    out = js("""const states = [{ imaged_minutes: 12 }, { imaged_minutes: 0 }, {}, undefined].map(Show.isImagedRow);
        const filters = ['all', 'pinned', 'active', 'in-planning', 'in-progress', 'imaged', 'not-imaged', 'bogus', ''];
        return { states, idle: filters.map(f => states.map(i => Show.matchesShow(false, [], f, i))),
                 busy: filters.map(f => Show.matchesShow(true, ['In Progress'], f, true)) };""")
    assert out["states"] == [True, False, None, None]
    nothing = [False] * 4
    assert out["idle"] == [[True] * 4, nothing, nothing, nothing, nothing,
                           [True, False, False, False], [False, True, False, False], nothing, nothing]
    assert out["busy"] == [True, True, True, False, True, True, False, False, False]


def test_every_view_passes_the_imaged_state():
    """Table, Outlook and heatmap hand matchesShow() the state; the Sky draws the table's rows."""
    dashboard = (STATIC_JS / "dashboard.js").read_text(encoding="utf-8")
    heatmap = (STATIC_JS / "heatmap_section.js").read_text(encoding="utf-8")
    assert "matchesShow(rows[i].dataset.pinned === 'true', statuses, showFilter, imaged)" in dashboard
    assert "matchesShow(state.pinned, state.statuses, showFilter, state.imaged)" in dashboard
    assert "window.matchesShow(state.pinned, state.statuses, showFilter, state.imaged)" in heatmap
    # An object the rows lack: unknown, so in neither entry
    assert "{ pinned: true, statuses: [], imaged: null }" in dashboard
    assert "{ pinned: data.active[i] === 1, statuses: [], imaged: null }" in heatmap


# --- the Now button --------------------------------------------------------------------------

# create() on a stand-in page: a clock the test sets, no drawing (no frame ever runs).
_VIEW = r"""
const parts = {}, page = { activeElement: null };
const context2d = new Proxy({}, { get: () => () => ({ addColorStop() {} }), set: () => true });
const element = name => ({
    name, dataset: {}, style: { setProperty() {} }, children: [], listeners: {}, hidden: false, textContent: '',
    classList: { add() {}, remove() {}, toggle() {} },
    addEventListener(type, f) { this.listeners[type] = f; },
    setAttribute() {}, getContext: () => context2d, focus() { page.activeElement = this; },
    appendChild(child) { this.children.push(child); },
    getBoundingClientRect: () => ({ left: 0, right: 0, top: 0, width: 0, height: 0 }),
    get parentNode() { return element('parent'); },
    querySelector: selector => part(selector),
});
const part = selector => parts[selector] || (parts[selector] = element(selector));
const $ = name => part('[data-sky="' + name + '"]');
let clock = 0;
Object.assign(sandbox, { document: page, window: { addEventListener() {}, innerHeight: 900, scrollY: 0 },
    requestAnimationFrame() {}, cancelAnimationFrame() {}, fetch: () => new Promise(() => {}),
    ResizeObserver: class { observe() {} } });
page.createElement = element;
S.create.constructor('return Date')().now = () => clock;    // the engine files' own Date
$('now').style.visibility = 'hidden';                       // as in the template
const sky = S.create(element('root'), { t: k => k, lang: 'en', dataUrl: '', openChart() {}, openBody() {} });
sky.show();
const tick = (at, more) => { clock = at;
    sky.update(Object.assign({ location: x.inputs.location.name, simDate: null, inputs: x.inputs, rows: [], settled: true }, more)); };
const slide = to => { $('time').value = to; $('time').listeners.input(); };
const press = () => { $('now').focus(); $('now').listeners.click(); };
const state = () => ({ button: $('now').style.visibility !== 'hidden', time: +$('time').value, min: +$('time').min, max: +$('time').max,
                       focus: page.activeElement && page.activeElement.name, clock: $('clock').textContent });
"""

NIGHT = {"inputs": _inputs(BERLIN), "t21": _ms(BERLIN, 2026, 1, 15, 21, 0), "t2": _ms(BERLIN, 2026, 1, 16, 2, 0),
         "day": _ms(BERLIN, 2026, 1, 16, 9, 0), "noon": _ms(BERLIN, 2026, 1, 16, 12, 1),
         "next": _ms(BERLIN, 2026, 1, 16, 21, 0), "min": 60000}


def test_now_button_returns_to_live(js):
    out = js(_VIEW + """
        const log = {};
        tick(x.t21); log.live = state();
        slide(x.t2); log.moved = state();
        tick(x.t21 + x.min); log.stays = state();
        Object.assign(sky.view, { az: 40, alt: 50, fov: 33 });
        press(); log.pressed = state(); log.view = Object.assign({}, sky.view);
        tick(x.t21 + 2 * x.min); log.follows = state();
        return log;""", NIGHT)
    assert (out["live"]["button"], out["live"]["time"]) == (False, NIGHT["t21"])
    assert (out["moved"]["button"], out["moved"]["time"]) == (True, NIGHT["t2"])
    assert (out["stays"]["button"], out["stays"]["time"]) == (True, NIGHT["t2"])
    assert (out["pressed"]["button"], out["pressed"]["time"]) == (False, NIGHT["t21"] + 60000)
    assert out["pressed"]["focus"] == '[data-sky="time"]'
    assert out["view"] == {"az": 40, "alt": 50, "fov": 33}
    assert (out["follows"]["button"], out["follows"]["clock"]) == (False, "21:02")


def test_now_button_is_hidden_by_day_and_in_simulation(js):
    out = js(_VIEW + """
        const log = {};
        tick(x.day); slide(x.t2); log.day = state();
        tick(x.t21, { simDate: '2026-01-15' }); slide(x.t2); log.simulated = state();
        tick(x.t21); slide(x.t2); log.back = state();
        tick(x.t21, { simDate: '2026-03-10', inputs: null, settled: false }); log.simulationLoading = state();
        return log;""", NIGHT)
    assert [out[k]["button"] for k in ("day", "simulated", "back", "simulationLoading")] == [False, False, True, False]


def test_now_button_when_the_night_ends(js):
    """Sunrise hides it and keeps the moved slider; the next night keeps the time of night."""
    out = js(_VIEW + """
        const log = {};
        tick(x.t21); slide(x.t2);
        $('now').focus(); tick(x.day); log.sunrise = state();
        tick(x.noon); log.nextDate = state();
        tick(x.next); log.nextNight = state();
        clock = x.next + 86400000 / 2; press(); log.pressedTooLate = state();
        tick(x.next); press(); log.pressed = state();
        tick(x.next + 86400000 / 2); log.liveUntilSunrise = state();
        return log;""", NIGHT)
    two_next = NIGHT["t2"] + 86400000
    assert (out["sunrise"]["button"], out["sunrise"]["time"]) == (False, NIGHT["t2"])
    assert out["sunrise"]["focus"] == '[data-sky="time"]'
    assert (out["nextDate"]["button"], out["nextDate"]["time"]) == (False, two_next)
    assert out["nextDate"]["min"] < two_next < out["nextDate"]["max"]
    assert (out["nextNight"]["button"], out["nextNight"]["time"]) == (True, two_next)
    assert (out["pressedTooLate"]["button"], out["pressedTooLate"]["time"]) == (False, two_next)
    assert (out["pressed"]["button"], out["pressed"]["time"]) == (False, NIGHT["next"])
    # Live when the Sun rises: 23:00 of the night shown, as when the tab opens by day
    assert (out["liveUntilSunrise"]["button"], out["liveUntilSunrise"]["clock"]) == (False, "23:00")


# --- the page ----------------------------------------------------------------------------------

def test_page_has_the_tab_and_loads_nothing_early(client):
    html = client.get("/").get_data(as_text=True)
    tabs = re.findall(r'data-tab="([a-z]+)"', html)
    assert tabs.index("sky") == tabs.index("heatmap") + 1
    for value in ("imaged", "not-imaged"):
        assert f'<option value="{value}"' in html
    block = html[html.index('id="sky-tab-content"'):]
    for attribute in ("css", "planets", "script", "stars", "solar-system"):
        assert re.search(rf'data-{attribute}="/[^"]+"', block), attribute
    loaded = re.findall(r'<(?:script|link)[^>]+(?:src|href)="([^"]+)"', html)
    assert loaded
    assert not [s for s in loaded if re.search("nova_sky|nova_planets|sky_section|sky_data", s)]


def test_every_string_the_sky_asks_for_is_in_the_page():
    source = (STATIC_JS / "nova_sky.js").read_text(encoding="utf-8")
    template = (REPO / "templates" / "_sky_section.html").read_text(encoding="utf-8")
    given = set(re.findall(r"^\s+(sky_[a-z_]+):", template, re.M))
    asked = set(re.findall(r"'(sky_[a-z_]+)'", source)) - {"sky_dir_", "sky_"}
    asked |= {"sky_dir_" + d for d in ("n", "ne", "e", "se", "s", "sw", "w", "nw")}
    asked |= {"sky_" + b for b in ("moon", "mercury", "venus", "mars", "jupiter", "saturn", "uranus", "neptune")}
    assert asked <= given, sorted(asked - given)
