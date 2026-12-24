"""The desktop header's navigation icons.

base.html renders a nav icon group (Dashboard, Sky, Solar System, Configuration) and
an action group (Info, Theme) on every page. The current page's nav icon shows
the active state (`.is-active` + `aria-current="page"`) instead of disappearing;
the graph view and every other page have none active. The Configuration icon is
hidden from guests in multi-user mode (Dashboard, Sky and Solar System stay).

Sky is a tab of the dashboard: its icon and the Dashboard icon switch tabs there without
a reload. Those rules (NovaTabs in base.html, wireNavIcons in dashboard.js) run in node
on a small stand-in page.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
OFF = {"is_active": False, "aria_current": False}


def _nav_group(html):
    """The first .nav-icon-group (the nav icons), up to its closing </div>."""
    start = html.index('<div class="nav-icon-group">')
    end = html.index('</div>', start)
    return html[start:end]


def _nav_states(html):
    """Map each nav anchor's aria-label to {is_active, aria_current}."""
    states = {}
    for anchor in re.findall(r'<a\b[^>]*>', _nav_group(html)):
        classes = re.search(r'class="([^"]*)"', anchor).group(1).split()
        label = re.search(r'aria-label="([^"]*)"', anchor).group(1)
        states[label] = {
            "is_active": "is-active" in classes,
            "aria_current": 'aria-current="page"' in anchor,
        }
    return states


def test_dashboard_nav_icons_active(su_client_logged_in):
    html = su_client_logged_in.get("/").get_data(as_text=True)
    states = _nav_states(html)
    assert set(states) == {"Dashboard", "Sky", "Solar System", "Configuration"}
    assert states["Dashboard"] == {"is_active": True, "aria_current": True}
    assert states["Sky"] == OFF
    assert states["Solar System"] == {"is_active": False, "aria_current": False}
    assert states["Configuration"] == {"is_active": False, "aria_current": False}


def test_solar_system_nav_icons_active(su_client_logged_in):
    html = su_client_logged_in.get("/solar_system").get_data(as_text=True)
    states = _nav_states(html)
    assert set(states) == {"Dashboard", "Sky", "Solar System", "Configuration"}
    assert states["Solar System"] == {"is_active": True, "aria_current": True}
    assert states["Dashboard"] == {"is_active": False, "aria_current": False}
    assert states["Configuration"] == {"is_active": False, "aria_current": False}


def test_config_nav_icons_active(su_client_logged_in):
    html = su_client_logged_in.get("/config_form").get_data(as_text=True)
    states = _nav_states(html)
    assert set(states) == {"Dashboard", "Sky", "Solar System", "Configuration"}
    assert states["Configuration"] == {"is_active": True, "aria_current": True}
    assert states["Dashboard"] == {"is_active": False, "aria_current": False}
    assert states["Solar System"] == {"is_active": False, "aria_current": False}


def test_graph_view_has_no_nav_icon_active(su_client_logged_in):
    html = su_client_logged_in.get("/graph_dashboard/M42").get_data(as_text=True)
    states = _nav_states(html)
    assert set(states) == {"Dashboard", "Sky", "Solar System", "Configuration"}
    for state in states.values():
        assert state == {"is_active": False, "aria_current": False}


def test_configuration_text_button_is_gone(su_client_logged_in):
    """The header's text 'Configuration' button was replaced by the icon."""
    html = su_client_logged_in.get("/").get_data(as_text=True)
    assert "Configuration</button>" not in html


def test_guest_sees_no_configuration_icon(mu_client_logged_out):
    mu_client_logged_out.get("/guest")
    html = mu_client_logged_out.get("/").get_data(as_text=True)
    states = _nav_states(html)
    assert set(states) == {"Dashboard", "Sky", "Solar System"}
    assert "Configuration" not in states
    assert states["Dashboard"] == {"is_active": True, "aria_current": True}
    assert states["Sky"] == OFF
    assert states["Solar System"] == {"is_active": False, "aria_current": False}


@pytest.mark.parametrize("path", ["/", "/solar_system", "/config_form", "/graph_dashboard/M42"])
def test_sky_icon_follows_dashboard_on_every_page(su_client_logged_in, path):
    html = su_client_logged_in.get(path).get_data(as_text=True)
    assert list(_nav_states(html))[:2] == ["Dashboard", "Sky"]
    hrefs = re.findall(r'<a\b[^>]*href="([^"]*)"', _nav_group(html))
    assert hrefs[:2] == ["/#dashboard", "/#sky"]
    assert ("window.NovaTabs" in html) == (path == "/")


# A page with localStorage and an address bar. x: {store, url, steps}; a step is a click on
# 'sky' or 'dashboard' (with 'meta+' for a new tab), 'tab:<name>', 'hash:<hash>', 'reload'
# or 'open:<url>'. Returns the state after loading and after every step.
_DRIVER = r"""
'use strict';
const fs = require('fs'), vm = require('vm');
const x = JSON.parse(fs.readFileSync(0, 'utf8'));
const src = fs.readFileSync(x.dashboard, 'utf8');
const cut = name => {
    const at = src.indexOf('function ' + name + '('), line = src.lastIndexOf('\n', at) + 1;
    const end = '\n' + src.slice(line, at) + '}\n';
    return src.slice(at, src.indexOf(end, at) + end.length);
};
const store = new Map(Object.entries(x.store));
const out = [];
let page, url = x.url, loads = 0;

function load() {
    loads++;
    const link = active => {
        const attrs = active ? { 'aria-current': 'page' } : {};
        let on = active;
        return { attrs, active: () => on, listeners: [],
            classList: { toggle: (c, v) => { on = v; } },
            setAttribute: (k, v) => { attrs[k] = v; }, removeAttribute: k => { delete attrs[k]; },
            addEventListener(type, f) { this.listeners.push(f); } };
    };
    const links = { 'nav-sky-link': link(false), 'nav-dashboard-link': link(true) };
    const hashListeners = [];
    const location = {
        get pathname() { return url.split(/[?#]/)[0]; },
        get search() { return (url.split('#')[0].match(/\?.*/) || [''])[0]; },
        get hash() { return (url.match(/#.*/) || [''])[0]; },
        set href(to) { url = to; load(); },
    };
    const c = {
        location, document: { getElementById: id => links[id] },
        history: { state: null, replaceState: (s, t, to) => { url = to; } },
        localStorage: { getItem: k => store.has(k) ? store.get(k) : null, setItem: (k, v) => store.set(k, String(v)) },
        addEventListener: (type, f) => { if (type === 'hashchange') hashListeners.push(f); },
    };
    c.window = c;
    vm.createContext(c);
    vm.runInContext(x.inline, c);
    const early = links['nav-sky-link'].active();   // before dashboard.js
    vm.runInContext('let activeTab = window.NovaTabs.start; const shown = [];'
        + 'function updateTabDisplay() { shown.push(activeTab); window.NovaTabs.markIcons(activeTab); }'
        + cut('switchTab') + cut('wireNavIcons')
        + 'updateTabDisplay(); wireNavIcons(); this.page = { switchTab, tab: () => activeTab };', c);
    page = { links, hashListeners, early, tab: c.page.tab, switchTab: c.page.switchTab };
}
function note() {
    const of = l => [l.active(), l.attrs['aria-current'] === 'page'];
    out.push({ tab: page.tab(), url, loads, last: store.get('nova_last_tab') ?? null, early: page.early,
        sky: of(page.links['nav-sky-link']), dashboard: of(page.links['nav-dashboard-link']) });
}
load(); note();
for (const step of x.steps) {
    const [kind, arg] = step.split(/:(.*)/);
    if (kind === 'reload') load();
    else if (kind === 'open') { url = arg; load(); }
    else if (kind === 'tab') page.switchTab(arg);
    else if (kind === 'hash') { url = url.split('#')[0] + arg; page.hashListeners.forEach(f => f()); }
    else {
        const meta = kind.startsWith('meta+');
        let prevented = false;
        const event = { button: 0, metaKey: meta, preventDefault: () => { prevented = true; } };
        page.links['nav-' + kind.replace('meta+', '') + '-link'].listeners.forEach(f => f(event));
        if (prevented === meta) throw new Error(step + ': preventDefault is ' + prevented);
    }
    note();
}
console.log(JSON.stringify(out));
"""


@pytest.fixture
def walk(su_client_logged_in, tmp_path):
    if NODE is None:
        pytest.skip("node not installed")
    html = su_client_logged_in.get("/").get_data(as_text=True)
    inline = next(s for s in re.findall(r"<script>(.*?)</script>", html, re.S) if "window.NovaTabs" in s)
    driver = tmp_path / "driver.cjs"
    driver.write_text(_DRIVER, encoding="utf-8")

    def run(*steps, url="/", **store):
        x = {"inline": inline, "dashboard": str(REPO / "static" / "js" / "dashboard.js"),
             "store": store, "url": url, "steps": steps}
        done = subprocess.run([NODE, str(driver)], input=json.dumps(x), capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, done.stderr
        states = json.loads(done.stdout)
        for state in states:  # on every tab, exactly the right icon is active
            on_sky = state["tab"] == "sky"
            assert state["sky"] == [on_sky, on_sky]
            assert state["dashboard"] == [not on_sky, not on_sky]
            assert "#" not in state["url"]
        return states
    return run


def _tabs(states):
    return [s["tab"] for s in states]


def test_icons_switch_without_a_reload(walk):
    states = walk("tab:outlook", "sky", "dashboard", "sky", "sky")
    assert _tabs(states) == ["position", "outlook", "sky", "outlook", "sky", "sky"]
    assert {s["loads"] for s in states} == {1}


def test_dashboard_icon_without_an_earlier_tab_opens_position(walk):
    assert _tabs(walk("dashboard", url="/#sky")) == ["sky", "position"]
    assert _tabs(walk("dashboard", nova_last_tab="sky")) == ["sky", "position"]


def test_dashboard_icon_on_another_tab_reloads_as_before(walk):
    states = walk("dashboard", nova_last_tab="heatmap")
    assert _tabs(states) == ["heatmap", "heatmap"]
    assert states[-1]["loads"] == 2


def test_from_another_page(walk):
    # #dashboard: the last tab that was not Sky, although Sky was used last
    assert _tabs(walk("sky", "open:/#dashboard", "reload", nova_last_tab="gallery")) == ["gallery", "sky", "gallery", "gallery"]
    # #sky keeps the tab before it, also one stored before 7.6.1
    assert _tabs(walk("dashboard", url="/#sky", nova_last_tab="journal")) == ["sky", "journal"]


def test_reload_and_plain_address_open_the_last_tab(walk):
    assert _tabs(walk("reload", "open:/", url="/#sky")) == ["sky", "sky", "sky"]


def test_sky_hash_counts_once(walk):
    states = walk("tab:properties", "reload", url="/?x=1#sky")
    assert _tabs(states) == ["sky", "properties", "properties"]
    assert states[0]["url"] == "/?x=1"
    assert _tabs(walk("hash:#sky", "tab:journal", "reload")) == ["position", "sky", "journal", "journal"]


def test_icon_is_right_before_dashboard_js_runs(walk):
    assert walk(nova_last_tab="sky")[0]["early"] is True
    assert walk(url="/#sky")[0]["early"] is True
    assert walk(nova_last_tab="outlook")[0]["early"] is False


def test_click_with_a_modifier_is_left_to_the_browser(walk):
    assert _tabs(walk("meta+sky", "meta+dashboard")) == ["position"] * 3


def test_every_tab_switch_marks_the_icons():
    """The current tab is only drawn by updateTabDisplay, and that marks the icons."""
    src = (REPO / "static" / "js" / "dashboard.js").read_text(encoding="utf-8")
    assert len(re.findall(r"^\s*activeTab = ", src, re.M)) == 1  # switchTab
    body = src[src.index("function updateTabDisplay()"):]
    assert "window.NovaTabs.markIcons(activeTab)" in body[:body.index("function openSky()")]
