/*
 * nova_sky.js — the dashboard's Sky tab: a planetarium view in altitude and azimuth.
 *
 * Loaded by dashboard.js when the tab first opens (with nova_planets.js and
 * static/data/sky_data.json), never before. dashboard.js owns the data: it calls
 * update() with the location inputs (/api/desktop_inputs) and the rows the other tabs
 * show, after every load, filter change and 60 s tick. Nothing here writes anything.
 *
 *   NovaSky.create(root, options) -> { show(), hide(), fit(), update(context), view, stats }
 *
 * All positions come from the shared engine files nova_astro.js and nova_planets.js.
 * Stars and objects use frameFor()'s matrix and aberration vector per direction, so
 * they agree with NovaAstro.altAz() (well under an arcsecond).
 *
 * The functions before create() have no DOM; tests/test_nova_sky_js.py runs them in node.
 */
(function (root, factory) {
    if (typeof module === 'object' && module.exports) {
        module.exports = factory(root);
    } else {
        root.NovaSky = factory(root);
    }
})(typeof self !== 'undefined' ? self : this, function (root) {
    'use strict';

    const DEG = Math.PI / 180;
    const MINUTE = 60000, STEP = 5 * MINUTE, DAY = 86400000;
    const SUN_SET_ALT = -0.833;      // the Sun is down below this altitude
    const DIRECTIONS = ['n', 'ne', 'e', 'se', 's', 'sw', 'w', 'nw'];
    const BODY_NAMES = ['moon', 'mercury', 'venus', 'mars', 'jupiter', 'saturn', 'uranus', 'neptune'];

    // The sky is a night sky in both themes, so these are fixed and not design tokens.
    const COLOR = {
        night: [11, 14, 22], day: [58, 88, 106],
        halo: 'rgba(11,14,22,.75)',
        milkyWay: '190,212,226',
        lines: 'rgba(168,205,216,.30)',
        ground: 'rgba(28,34,48,.93)', blocked: 'rgba(66,86,104,.42)',
        horizon: '#6f98a6', limit: 'rgba(168,214,228,.85)',
        compass: '#fff', compassMinor: 'rgba(255,255,255,.6)',
        teal: '#8ec8da', open: 'rgba(255,255,255,.62)', selected: '#fff',
        objectLabel: '#bfe2ec', openLabel: 'rgba(255,255,255,.82)', bodyLabel: '#f3e6c8',
        constellation: 'rgba(168,205,216,.62)', star: 'rgba(214,226,246,.78)',
        moonLit: '#f3eede', moonDark: '#4a5162', moonGlow: '243,238,222',
        bodies: { mercury: '#d8d2c8', venus: '#fff7e0', mars: '#e8a184', jupiter: '#f0dfc0',
                  saturn: '#e9d6a6', uranus: '#b5dde2', neptune: '#a9c3ee' },
    };
    const starColor = bv => bv < 0 ? '#c6d6ff' : bv < 4 ? '#e4ebff' : bv < 8 ? '#fffdf6' : bv < 12 ? '#ffe9c9' : '#ffd3a6';

    const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
    const mod360 = x => ((x % 360) + 360) % 360;
    const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
    const escapeHtml = s => String(s).replace(/[&<>"'`]/g, c => '&#' + c.charCodeAt(0) + ';');

    function engine() {
        const A = root.NovaAstro, P = root.NovaPlanets, R = root.NovaDashboardRows;
        if (!A || !P || !R) throw new Error('nova_sky: engine not loaded');
        return { A: A, P: P, wall: R._wall, strip: R.statusStrip };
    }

    // ------------------------------------------------------------------ directions

    /** J2000 unit vector of a position in degrees. */
    function unit(raDeg, decDeg) {
        const c = Math.cos(decDeg * DEG);
        return [c * Math.cos(raDeg * DEG), c * Math.sin(raDeg * DEG), Math.sin(decDeg * DEG)];
    }

    /** Horizontal unit vector [north, east, up]. */
    function horizontal(altDeg, azDeg) {
        const c = Math.cos(altDeg * DEG);
        return [c * Math.cos(azDeg * DEG), c * Math.sin(azDeg * DEG), Math.sin(altDeg * DEG)];
    }

    const altOf = h => Math.asin(clamp(h[2], -1, 1)) / DEG;
    const azOf = h => mod360(Math.atan2(h[1], h[0]) / DEG);

    /** The turn from the true equator of date to [north, east, up], as 9 numbers by row. */
    function equatorToHorizon(lst, latRad) {
        const cL = Math.cos(lst), sL = Math.sin(lst), cl = Math.cos(latRad), sl = Math.sin(latRad);
        return [-sl * cL, -sl * sL, cl, -sL, cL, 0, cl * cL, cl * sL, sl];
    }

    /**
     * Everything needed to place J2000 directions at one moment: turn(u) is what
     * NovaAstro.altAz() does, as [north, east, up].
     */
    function skyAt(utcMs, lat, lon) {
        const A = engine().A, f = A.frameFor(utcMs), M = f.M, v = f.v;
        const H = equatorToHorizon(A.gast(utcMs, f.nut) + lon * DEG, lat * DEG);
        const Q = [];
        for (let i = 0; i < 3; i++) {
            for (let j = 0; j < 3; j++) Q.push(H[3 * i] * M[j] + H[3 * i + 1] * M[3 + j] + H[3 * i + 2] * M[6 + j]);
        }
        return { Q: Q, v: v, H: H };
    }

    function turn(sky, u) {
        const Q = sky.Q, x = u[0] + sky.v[0], y = u[1] + sky.v[1], z = u[2] + sky.v[2];
        const k = 1 / Math.sqrt(x * x + y * y + z * z);
        return [k * (Q[0] * x + Q[1] * y + Q[2] * z), k * (Q[3] * x + Q[4] * y + Q[5] * z), k * (Q[6] * x + Q[7] * y + Q[8] * z)];
    }

    /** The Sun's direction [north, east, up]. */
    function sunAt(utcMs, lat, lon) {
        const A = engine().A, s = A.sunPosition(utcMs), c = Math.cos(s.dec);
        const e = [c * Math.cos(s.ra), c * Math.sin(s.ra), Math.sin(s.dec)];
        const H = equatorToHorizon(A.gast(utcMs, s.nut) + lon * DEG, lat * DEG);
        return [dot(H.slice(0, 3), e), dot(H.slice(3, 6), e), dot(H.slice(6, 9), e)];
    }

    // ------------------------------------------------------------------ the night

    const addDay = date => {
        const p = date.split('-').map(Number);
        return new Date(Date.UTC(p[0], p[1] - 1, p[2] + 1)).toISOString().slice(0, 10);
    };

    /**
     * The night the status strip names, as a time range for the slider. Sunset to
     * sunrise; where the Sun does not both set and rise (high latitudes), local noon to
     * noon, `sunset` and `sunrise` then being null. `window` is the Observable column's
     * night (same dusk, dawn and sampling interval), null when it has none.
     */
    function nightFor(inputs, nowMs, simDate) {
        const E = engine(), A = E.A, loc = inputs.location, tz = loc.timezone;
        const date = E.strip({ inputs: inputs, nowMs: nowMs, simDate: simDate }).date;
        const next = addDay(date), day = date.split('-').map(Number), after = next.split('-').map(Number);
        const events = A.sunEvents(date, tz, loc.lat, loc.lon);
        let sunset = events.sunset_utc, sunrise = A.sunEvents(next, tz, loc.lat, loc.lon).sunrise_utc;
        if (sunset === null || sunrise === null || sunrise <= sunset || sunrise - sunset > DAY) sunset = sunrise = null;
        const noon = d => E.wall.localize(d[0], d[1], d[2], 12, 0, tz, A, false);
        const start = Math.floor((sunset === null ? noon(day) : sunset) / STEP) * STEP;
        const end = Math.ceil((sunset === null ? noon(after) : sunrise) / STEP) * STEP;
        const inside = t => t !== null && t > start && t < end ? t : null;
        return {
            date: date, start: start, end: end, sunset: sunset, sunrise: sunrise,
            dusk: inside(events.astronomical_dusk_utc), dawn: inside(events.astronomical_dawn_utc),
            window: E.wall.nightWindow(date, tz, loc.sampling_interval, events, A),
        };
    }

    /** hour:minute local time within the night (the small hours are the next day), kept inside it. */
    function clockInNight(night, hour, minute, tz) {
        const E = engine(), d = (hour < 12 ? addDay(night.date) : night.date).split('-').map(Number);
        return clamp(E.wall.localize(d[0], d[1], d[2], hour, minute, tz, E.A, false), night.start, night.end);
    }

    /** Where the slider starts: live and the Sun is down, now; otherwise 23:00, kept inside the night. */
    function startTime(night, location, nowMs, simDate) {
        if (!simDate && nowMs >= night.start && nowMs <= night.end) {
            const down = night.sunset !== null ? nowMs >= night.sunset && nowMs <= night.sunrise
                : altOf(sunAt(nowMs, location.lat, location.lon)) < SUN_SET_ALT;
            if (down) return { time: nowMs, live: true };
        }
        return { time: clockInNight(night, 23, 0, location.timezone), live: false };
    }

    /** The mask the calculations use: only one with more than one point (nova_dashboard_rows.js). */
    const usableMask = location => Array.isArray(location.horizon_mask) && location.horizon_mask.length > 1
        ? location.horizon_mask : null;

    /**
     * Minutes above the limit in the dark, exactly the Observable column's rule, with the
     * first and last such moment. state: 'ok', 'never' or 'no_darkness'.
     */
    function usableTonight(raHours, dec, inputs, night) {
        const loc = inputs.location, w = night.window;
        if (!w || w.noAstroNight) return { state: 'no_darkness', minutes: 0, from: null, to: null };
        const never = { state: 'never', minutes: 0, from: null, to: null };
        const all = (inputs.settings || {}).calc_invisible;
        if (!all && 90 - Math.abs(loc.lat - dec) < loc.altitude_threshold) return never;
        const r = engine().A.observableDuration(raHours, dec, loc.lat, loc.lon, night.date, loc.timezone, {
            threshold: loc.altitude_threshold, interval: loc.sampling_interval, mask: usableMask(loc), window: w,
        });
        const minutes = Math.trunc(r.minutes);
        return minutes > 0 ? { state: 'ok', minutes: minutes, from: r.from, to: r.to } : never;
    }

    /**
     * The limit line of a location, computed once: at(az) in degrees (table of 0.1
     * degree), and `ring`, the line as horizontal unit vectors through every mask point.
     */
    function buildLimit(location) {
        const A = engine().A, mask = usableMask(location), floor = location.altitude_threshold;
        if (!mask) {
            const flat = [];
            for (let az = 0; az < 360; az += 0.5) flat.push(horizontal(floor, az));
            return { mask: null, floor: floor, at: () => floor, ring: flat };
        }
        const N = 3600, table = new Float64Array(N + 1);
        for (let i = 0; i <= N; i++) table[i] = A.interpolateHorizon(i / 10, mask, floor);
        const azimuths = [];
        for (let i = 0; i < 720; i++) azimuths.push(i / 2);
        for (const p of mask) for (const az of [p[0] - 0.001, p[0], p[0] + 0.001]) if (az >= 0 && az < 360) azimuths.push(az);
        azimuths.sort((a, b) => a - b);
        return {
            mask: mask, floor: floor,
            at: az => {
                const x = mod360(az) * 10, i = Math.min(N - 1, Math.floor(x));
                return table[i] + (table[i + 1] - table[i]) * (x - i);
            },
            ring: azimuths.map(az => horizontal(A.interpolateHorizon(az, mask, floor), az)),
        };
    }

    // ------------------------------------------------------------------ objects

    /** A size or magnitude as the library stores it (text, "Not Found", empty) as a number, or null. */
    function numberOrNull(value) {
        const n = typeof value === 'number' ? value : parseFloat(value);
        return Number.isFinite(n) ? n : null;
    }

    const text = value => value === null || value === undefined ? '' : String(value).trim();

    /** A dashboard row as the sky needs it, or null when it has no usable position. */
    function objectFromRow(row) {
        const ra = row['RA (hours)'], dec = row['DEC (degrees)'];
        if (typeof ra !== 'number' || typeof dec !== 'number' || !isFinite(ra) || !isFinite(dec)) return null;
        const statuses = Array.isArray(row.project_statuses) ? row.project_statuses : [];
        const pinned = [true, 1, '1', 'true'].includes(row.ActiveProject);
        const size = numberOrNull(row.Size), minutes = row.imaged_minutes;
        const id = text(row.Object), name = text(row['Common Name']);
        return {
            id: id, name: name === id ? '' : name, type: text(row.Type), con: text(row.Constellation),
            ra: ra, dec: dec, u: unit(ra * 15, dec),
            size: size !== null && size > 0 ? size : null, mag: numberOrNull(row.Magnitude),
            minutes: typeof minutes === 'number' && minutes > 0 ? minutes : 0,
            sessions: row.imaged_sessions || 0,
            statuses: statuses, pinned: pinned,
            ringed: pinned || statuses.includes('In Planning') || statuses.includes('In Progress'),
            catalog: { url: text(row.image_url), credit: text(row.image_credit) },
        };
    }

    /** 'Cyg' and 'Cygnus' both as 'Cygnus'; anything unknown as it is. */
    function constellationName(raw, names) {
        return (names && names[raw]) || raw;
    }

    // ------------------------------------------------------------------ pictures

    /** Object name -> its own pictures in order, from what the page already carries (window.NOVA_INDEX). */
    function ownPictures(index) {
        const out = new Map(), found = new Map();
        const entry = name => {
            if (!found.has(name)) found.set(name, { projects: [], sessions: [] });
            return found.get(name);
        };
        for (const p of (index && index.projects) || []) {
            if (p.image_url && p.target_object_name) entry(p.target_object_name).projects.push(p.image_url);
        }
        for (const s of (index && index.journalSessions) || []) {
            if (s.image_url && s.object_name && !s.is_stub) entry(s.object_name).sessions.push(s);
        }
        found.forEach((e, name) => {
            const newest = e.sessions.slice().sort((a, b) => String(b.date_utc || '').localeCompare(String(a.date_utc || '')));
            const best = newest.filter(s => s.session_rating_subjective)
                .sort((a, b) => b.session_rating_subjective - a.session_rating_subjective)[0];   // stable: newest first
            const urls = e.projects.concat(best ? [best.image_url] : [], newest.slice(0, 1).map(s => s.image_url));
            out.set(name, urls.filter((u, i) => urls.indexOf(u) === i));
        });
        return out;
    }

    const isExternal = url => /^(https?:)?\/\//i.test(url);

    /**
     * The pictures to try for an object, best first: [{url, credit}]. Guests get none of
     * the own pictures (they cannot load them). No survey image as a fallback.
     */
    function picturesFor(object, own, guest, online) {
        const list = guest ? [] : ((own && own.get(object.id)) || []).map(url => ({ url: url, credit: '' }));
        const c = object.catalog;
        if (c && c.url && (isExternal(c.url) || c.url[0] === '/') && (online || !isExternal(c.url))) {
            list.push({ url: c.url, credit: c.credit });
        }
        return list;
    }

    // ------------------------------------------------------------------ the text of box and card

    // The times below the slider: the Sun on the horizon with an arrow, and a moon
    const HORIZON = 'M2 21h20M6 21a6 6 0 0 1 12 0M12 2v8';
    const MOON = 'M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z';
    const TICK_ICONS = { sunset: HORIZON + 'M16 6l-4 4-4-4', sunrise: HORIZON + 'M8 6l4-4 4 4', dusk: MOON, dawn: MOON };

    const STATUS_KEYS = { 'In Planning': 'sky_in_planning', 'In Progress': 'sky_in_progress',
                          'Completed': 'sky_completed', 'On Hold': 'sky_on_hold', 'Abandoned': 'sky_abandoned' };

    function hoursText(minutes) {
        const h = minutes / 60;
        return h < 0.1 ? '< 0.1' : h.toFixed(1).replace(/\.0$/, '');
    }

    /**
     * {title, subtitle, rows: [[label, value]]} for an object or body as placed on the sky.
     * ctx: { t, time (text), limit, conNames, clock(ms) }
     */
    function describe(o, ctx) {
        const t = ctx.t, rows = [], limit = ctx.limit;
        let where = `${Math.round(o.alt)}° ${t('sky_dir_' + DIRECTIONS[Math.round(o.az / 45) % 8])}`;
        if (o.alt < 0) where = t('sky_below_horizon');
        else if (o.alt < limit.at(o.az)) {
            where = o.alt >= limit.floor ? t('sky_behind_mask') : t('sky_below_minimum', { n: limit.floor });
        }
        rows.push([t('sky_at_time', { time: ctx.time }), where]);

        if (o.body) {
            rows.push([t('sky_brightness'), 'mag ' + o.det.mag.toFixed(1)]);
            if (o.body === 'moon') rows.push([t('sky_illuminated'), Math.round(o.det.illuminated * 100) + '%']);
            else rows.push([t('sky_diameter'), o.det.diameterArcsec.toFixed(1) + '″']);
            return { title: o.id, subtitle: o.body === 'moon' ? '' : t('sky_planet'), rows: rows };
        }

        const u = o.usable;
        rows.push([t('sky_usable'), u.state === 'ok'
            ? t('sky_usable_value', { minutes: u.minutes, from: ctx.clock(u.from), to: ctx.clock(u.to) })
            : t(u.state === 'never' ? 'sky_never' : 'sky_no_darkness')]);
        rows.push([t('sky_imaged'), !o.minutes ? t('sky_not_yet')
            : t(o.sessions === 1 ? 'sky_hours_one' : 'sky_hours_many', { h: hoursText(o.minutes), n: o.sessions })]);
        const project = o.statuses.map(s => STATUS_KEYS[s] ? t(STATUS_KEYS[s]) : s).concat(o.pinned ? [t('sky_pinned')] : []);
        if (project.length) rows.push([t('sky_project'), project.join(' · ')]);
        if (o.size !== null) rows.push([t('sky_size'), o.size.toFixed(1) + '′']);
        if (o.mag !== null) rows.push([t('sky_magnitude'), o.mag.toFixed(1)]);
        return {
            title: o.id,
            subtitle: [o.name, o.type, constellationName(o.con, ctx.conNames)].filter(Boolean).join(' · '),
            rows: rows,
        };
    }

    /** describe()'s result as HTML; every piece of text is escaped. */
    function describeHtml(d) {
        return `<h2>${escapeHtml(d.title)}</h2>` + (d.subtitle ? `<p>${escapeHtml(d.subtitle)}</p>` : '')
            + `<dl>${d.rows.map(r => `<dt>${escapeHtml(r[0])}</dt><dd>${escapeHtml(r[1])}</dd>`).join('')}</dl>`;
    }

    // ------------------------------------------------------------------ star data

    /** sky_data.json with unit vectors; every part may be missing. */
    function prepareData(raw) {
        const d = raw || {}, stars = d.stars || [], n = Math.floor(stars.length / 4);
        const out = { n: n, stars: stars, vectors: new Float64Array(3 * n), con: [], named: [], mw: [], conNames: {} };
        for (let i = 0; i < n; i++) out.vectors.set(unit(stars[4 * i] / 100, stars[4 * i + 1] / 100), 3 * i);
        for (const c of d.con || []) {
            out.conNames[c.id] = c.n;
            out.con.push({
                label: c.n.toUpperCase(), rank: c.r, u: unit(c.c[0], c.c[1]),
                lines: c.l.map(line => {
                    const points = [];
                    for (let i = 0; i < line.length; i += 2) points.push(unit(line[i], line[i + 1]));
                    return points;
                }),
            });
        }
        for (const s of d.named || []) out.named.push({ label: s[0], u: unit(s[1], s[2]), mag: s[3] });
        const mw = d.mw || [];
        for (let i = 0; i + 2 < mw.length; i += 3) out.mw.push({ u: unit(mw[i] / 10, mw[i + 1] / 10), level: mw[i + 2] });
        return out;
    }

    // ================================================================== the view

    /**
     * options: { dataUrl, index (window.NOVA_INDEX), guest, t, lang, openChart(name, tab), openBody(body) }
     */
    function create(el, options) {
        const A = engine().A, P = engine().P;
        const t = options.t, $ = name => el.querySelector('[data-sky="' + name + '"]');
        const panel = $('panel'), cv = $('canvas'), g = cv.getContext('2d');
        const tip = $('tip'), card = $('card'), message = $('message'), slider = $('time');
        // The page language's font first: Chinese and Japanese draw shared characters differently
        const zh = '"PingFang SC","Microsoft YaHei","Noto Sans CJK SC","Noto Sans SC"';
        const ja = '"Hiragino Sans","Yu Gothic","Meiryo","Noto Sans CJK JP","Noto Sans JP"';
        const cjk = /^ja/.test(options.lang || '') ? ja + ',' + zh : zh + ',' + ja;
        const SANS = `"DM Sans",${cjk},system-ui,sans-serif`, MONO = `"DM Mono",${cjk},monospace`;

        const bodies = BODY_NAMES.map(b => ({ body: b, id: t('sky_' + b) }));
        const view = { az: 165, alt: 25, fov: 120 };
        const stats = { paints: 0, lastMs: 0 };
        let own = null;                  // object name -> own pictures
        let data = null, dataState = 'none', dataFailed = false;
        let context = null;              // the last update() from the dashboard
        let place = null;                // { key, inputs, night, limit, tz, lat, lon }; null while loading
        let lastPlace = null;            // the newest one, kept while loading
        let objects = [], usable = new Map();
        let now = 0, moved = false, sky = null, sun = null;
        let selected = null, hovered = null, cardFor = null;
        const pictureTokens = new Map();  // box or card -> its newest picture request
        let ownInputs = null, inputsRequest = 0;
        let active = false, dirty = false, queued = false, anim = 0;
        let W = 0, H = 0, S = 1, F, R, U, boxes = [];

        // -------------------------------------------------------------- projection

        // Field of view at which the whole dome fits the panel
        const dome = () => Math.max(180, 4 * Math.atan(1.14 * Math.max(W, H) / Math.max(1, Math.min(W, H))) / DEG);
        const isWhole = () => view.alt > 86 && view.fov > 175;
        const home = () => place && place.lat < 0 ? 0 : 180;

        function setView() {
            const a = view.az * DEG, h = view.alt * DEG;
            F = horizontal(view.alt, view.az);
            R = [-Math.sin(a), Math.cos(a), 0];
            U = [-Math.sin(h) * Math.cos(a), -Math.sin(h) * Math.sin(a), Math.cos(h)];
            S = Math.max(W, H) / 2 / (2 * Math.tan(view.fov * DEG / 4));
        }
        function project(p) {
            const k = 2 / Math.max(1e-5, 1 + dot(p, F));
            return [W / 2 + k * dot(p, R) * S, H / 2 - k * dot(p, U) * S];
        }
        function unproject(x, y) {
            const X = (x - W / 2) / S, Y = (H / 2 - y) / S, q = (X * X + Y * Y) / 4, c = (1 - q) / (1 + q), k = 1 / (1 + q);
            const p = [0, 1, 2].map(i => c * F[i] + k * (X * R[i] + Y * U[i]));
            return { alt: altOf(p), az: azOf(p) };
        }
        const onScreen = (q, m) => q[0] > -m && q[0] < W + m && q[1] > -m && q[1] < H + m;

        // -------------------------------------------------------------- state

        function draw() {
            dirty = true;
            if (active && !queued) { queued = true; requestAnimationFrame(paint); }
        }

        function say(textOrNull) {
            message.hidden = !textOrNull;
            message.textContent = textOrNull || '';
        }

        function loadData() {
            if (dataState !== 'none') return;
            dataState = 'loading';
            if (dataFailed) { dataFailed = false; say(null); }
            fetch(options.dataUrl).then(r => {
                if (!r.ok) throw new Error('sky_data HTTP ' + r.status);
                return r.json();
            }).then(raw => {
                data = prepareData(raw);
                dataState = 'ready';
                refreshCard();
                draw();
            }).catch(e => {
                console.warn('[sky] star data:', e);
                dataState = 'none';      // tried again when the tab opens next
                dataFailed = true;
                say(t('sky_no_stars'));
            });
        }

        /**
         * What the dashboard shows now: { location, simDate, inputs or null, rows, settled }.
         * inputs is null while a load is under way, or when the server built the table;
         * once settled the tab then fetches them itself.
         */
        function update(next) {
            context = next;
            showNow();
            if (next.inputs) { ownInputs = null; apply(next.inputs); return; }
            if (ownInputs && ownInputs.location === next.location) { apply(ownInputs.inputs); return; }
            if (!next.settled) {
                if (!lastPlace || lastPlace.inputs.location.name !== next.location) clear(t('sky_loading'));
                return;
            }
            const request = ++inputsRequest, location = next.location;
            if (!place) say(t('sky_loading'));
            fetch('/api/desktop_inputs' + (location ? '?location=' + encodeURIComponent(location) : '')).then(r => {
                if (!r.ok) throw new Error('desktop_inputs HTTP ' + r.status);
                return r.json();
            }).then(inputs => {
                if (request !== inputsRequest || context.location !== location || context.inputs) return;
                ownInputs = { location: location, inputs: inputs };
                apply(inputs);
            }).catch(e => {
                if (request !== inputsRequest) return;
                console.warn('[sky] location:', e);
                clear(t('sky_failed'));
            });
        }

        function clear(why) {
            place = null; sky = null; hovered = null; objects = [];
            tip.hidden = true;
            refreshCard();
            showNow();
            say(why);
            draw();
        }

        function apply(inputs) {
            const loc = inputs.location;
            if (!loc) { clear(t('sky_no_location')); return; }
            try {
                const nowMs = Date.now(), simDate = context.simDate || null;
                const night = nightFor(inputs, nowMs, simDate);
                const where = JSON.stringify([loc.name, loc.lat, loc.lon, loc.timezone, loc.altitude_threshold,
                                              loc.sampling_interval, loc.horizon_mask]);
                const mode = JSON.stringify([where, !!simDate]), key = JSON.stringify([mode, night.date]);
                const old = lastPlace;
                place = lastPlace = {
                    key: key, where: where, mode: mode, inputs: inputs, night: night, tz: loc.timezone,
                    lat: loc.lat, lon: loc.lon, limit: old && old.where === where ? old.limit : buildLimit(loc),
                };
                if (!old || (old.lat < 0) !== (loc.lat < 0)) Object.assign(view, { az: loc.lat < 0 ? 0 : 165, alt: 25, fov: 120 });
                if (!old || old.key !== key) usable = new Map();
                if (!old || old.mode !== mode) moved = false;
                if (!moved) now = startTime(night, loc, nowMs, simDate).time;
                else if (old.key !== key) {     // another date: the same time of night
                    const p = A.localParts(now, place.tz);
                    now = clockInNight(night, p.hour, p.minute, place.tz);
                }
                buildObjects(context.rows || []);
                say(dataFailed ? t('sky_no_stars') : null);
                showNight();
                fit();
                setTime();
            } catch (e) {
                console.warn('[sky]', e);
                clear(t('sky_failed'));
            }
        }

        function buildObjects(rows) {
            const keep = o => o && !o.body ? o.id : null, wasSelected = keep(selected), wasHovered = keep(hovered);
            objects = [];
            for (const row of rows) {
                const o = row && objectFromRow(row);
                if (!o) continue;
                const k = o.ra + ',' + o.dec;
                if (!usable.has(k)) usable.set(k, usableTonight(o.ra, o.dec, place.inputs, place.night));
                o.usable = usable.get(k);
                objects.push(o);
            }
            if (wasSelected !== null) selected = objects.find(o => o.id === wasSelected) || null;
            if (wasHovered !== null) hovered = objects.find(o => o.id === wasHovered) || null;
            if (!hovered) tip.hidden = true;
        }

        const clock = ms => A.formatHM(ms, place.tz);

        function showNight() {
            const n = place.night, percent = x => ((x - n.start) / (n.end - n.start) * 100).toFixed(1) + '%';
            slider.min = n.start; slider.max = n.end; slider.step = STEP;
            const dark = n.dusk !== null && n.dawn !== null && n.dawn > n.dusk;
            slider.style.setProperty('--sky-track', dark
                ? `linear-gradient(90deg, var(--sky-twilight), var(--sky-night) ${percent(n.dusk)}, var(--sky-night) ${percent(n.dawn)}, var(--sky-twilight))`
                : 'var(--sky-twilight)');
            // An icon and the time; the words are the tooltip and the name for screen readers.
            const ticks = $('ticks'), add = (event, ms, at, side) => {
                const s = document.createElement('span');
                s.style.left = at; s.className = side;
                s.innerHTML = (event ? `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${TICK_ICONS[event]}"/></svg>` : '') + clock(ms);
                if (event) {
                    s.title = t('sky_' + event) + ' ' + clock(ms);
                    s.setAttribute('role', 'img');
                    s.setAttribute('aria-label', s.title);
                }
                ticks.appendChild(s);
            };
            ticks.textContent = '';
            n.sunset === null ? add(null, n.start, '0%', 'is-start') : add('sunset', n.sunset, '0%', 'is-start');
            if (dark) {
                add('dusk', n.dusk, percent(n.dusk), 'is-start is-twilight');
                add('dawn', n.dawn, percent(n.dawn), 'is-end is-twilight');
            }
            n.sunrise === null ? add(null, n.end, '100%', 'is-end') : add('sunrise', n.sunrise, '100%', 'is-end');
            fitTicks();
        }

        /**
         * Dusk and dawn go to the outer side of their marks in a short night, and are
         * hidden where the labels would still run into each other.
         */
        function fitTicks() {
            const box = $('ticks').parentNode.classList;
            box.remove('is-crowded', 'is-outward');
            const measure = () => [...$('ticks').children].map(s => s.getBoundingClientRect()).filter(b => b.width);
            const meet = (at, i) => at[i].left < at[i - 1].right + 8;
            const inward = measure();
            box.toggle('is-outward', inward.length === 4 && meet(inward, 2));
            box.toggle('is-crowded', measure().some((b, i, at) => i && meet(at, i)));
        }

        /** The current time when the sky can show it live (startTime's rule), otherwise null. */
        function liveTime() {
            if (!place) return null;
            const start = startTime(place.night, place.inputs.location, Date.now(), context.simDate || null);
            return start.live ? start.time : null;
        }

        /** The Now button: only while the slider is away from a live time it could return to. */
        function showNow() {
            const button = $('now'), hide = !moved || liveTime() === null;
            if (hide && document.activeElement === button) slider.focus({ preventScroll: true });
            button.style.visibility = hide ? 'hidden' : '';     // keeps its place: clock and slider never shift
        }

        function setTime() {
            sky = skyAt(now, place.lat, place.lon);
            sun = sunAt(now, place.lat, place.lon);
            const settle = o => { o.hidden = o.alt < place.limit.at(o.az); };
            for (const b of bodies) {
                const h = P.altAz(b.body, now, place.lat, place.lon);
                b.alt = h.alt; b.az = h.az; b.h = horizontal(h.alt, h.az);
                b.det = P.details(b.body, now);
                settle(b);
            }
            for (const o of objects) { o.h = turn(sky, o.u); o.alt = altOf(o.h); o.az = azOf(o.h); settle(o); }
            slider.value = now;
            slider.setAttribute('aria-valuetext', clock(now));
            $('clock').textContent = clock(now);
            showNow();
            refreshCard();
            if (hovered && !tip.hidden) tip.querySelector('.sky-text').innerHTML = textFor(hovered);
            draw();
        }

        // -------------------------------------------------------------- drawing

        const puff = document.createElement('canvas');
        puff.width = puff.height = 64;
        {
            const p = puff.getContext('2d'), r = p.createRadialGradient(32, 32, 0, 32, 32, 32);
            r.addColorStop(0, `rgba(${COLOR.milkyWay},1)`);
            r.addColorStop(0.5, `rgba(${COLOR.milkyWay},.42)`);
            r.addColorStop(1, `rgba(${COLOR.milkyWay},0)`);
            p.fillStyle = r;
            p.fillRect(0, 0, 64, 64);
        }

        const circle = (x, y, r) => { g.beginPath(); g.arc(x, y, r, 0, 2 * Math.PI); };
        const objectRadius = o => Math.max(view.fov > 100 ? 4.5 : 5.5, (o.size || 0) / 120 * DEG * S);

        function label(txt, x, y, font, color, align, force) {
            g.font = font;
            const w = g.measureText(txt).width, x0 = align === 'center' ? x - w / 2 : x, b = [x0 - 3, y - 8, x0 + w + 3, y + 8];
            if (!force && boxes.some(o => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1])) return;
            boxes.push(b);
            g.textAlign = 'left'; g.textBaseline = 'middle';
            g.lineWidth = 3; g.strokeStyle = COLOR.halo; g.strokeText(txt, x0, y);
            g.fillStyle = color; g.fillText(txt, x0, y);
        }

        function paint() {
            queued = false;
            if (!active || !dirty || !W || !H) return;
            const began = performance.now();
            dirty = false;
            const tw = sky ? clamp((altOf(sun) + 18) / 18, 0, 1) : 0;    // 0 dark night, 1 Sun up
            g.globalAlpha = 1;
            g.fillStyle = 'rgb(' + COLOR.night.map((c, i) => Math.round(c + (COLOR.day[i] - c) * tw * tw)) + ')';
            g.fillRect(0, 0, W, H);
            if (sky) {
                setView();
                // The controls and the line at the bottom left keep their place free of labels
                boxes = [[0, 0, $('look').offsetWidth + 40, 56], [W - 85, 0, W, 226], [0, H - 34, $('where').offsetWidth + 40, H]];
                if (data) paintStars(tw);
                paintGround();
                const marks = paintObjects().concat(paintBodies());
                paintLabels(marks);
                if (data) paintSkyLabels(tw);
                g.globalAlpha = 1;
                paintControls();
                position(card, selected);
            }
            stats.paints++;
            stats.lastMs = performance.now() - began;
        }

        function paintStars(tw) {
            const fov = view.fov;
            // Milky Way: a soft band that fades out when zoomed in, and in twilight
            const a = clamp((fov - 32) / 30, 0, 1) * (1 - tw), r = 5.6 * DEG * S;
            if (a > 0) {
                for (const m of data.mw) {
                    const h = turn(sky, m.u);
                    if (dot(h, F) < -0.8) continue;
                    const q = project(h);
                    if (!onScreen(q, r)) continue;
                    g.globalAlpha = a * (0.008 + 0.014 * m.level);
                    g.drawImage(puff, q[0] - r, q[1] - r, 2 * r, 2 * r);
                }
            }
            // Constellation lines
            g.globalAlpha = clamp((fov - 4) / 12, 0, 1) * (1 - 0.6 * tw);
            g.strokeStyle = COLOR.lines; g.lineWidth = 1;
            g.beginPath();
            for (const c of data.con) {
                for (const line of c.lines) {
                    let last = null;
                    for (const u of line) {
                        const h = turn(sky, u), q = dot(h, F) > -0.5 ? project(h) : null;
                        if (q && last) { g.moveTo(last[0], last[1]); g.lineTo(q[0], q[1]); }
                        last = q;
                    }
                }
            }
            g.stroke();
            // Stars, brightest first
            const limit = fov > 150 ? 4.9 : fov > 100 ? 5.4 : fov > 60 ? 6.2 : fov > 35 ? 6.8 : 7.4;
            const grow = clamp(1.25 - fov / 500, 0.9, 1.2), minDot = Math.cos(Math.min(178, fov * 0.75 + 4) * DEG);
            const st = data.stars, vec = data.vectors, Q = sky.Q, v = sky.v;
            for (let i = 0; i < data.n; i++) {
                const mag = st[4 * i + 2] / 10;
                if (mag > limit) break;
                const a0 = vec[3 * i] + v[0], a1 = vec[3 * i + 1] + v[1], a2 = vec[3 * i + 2] + v[2];
                const k0 = 1 / Math.sqrt(a0 * a0 + a1 * a1 + a2 * a2);
                const x = k0 * (Q[0] * a0 + Q[1] * a1 + Q[2] * a2), y = k0 * (Q[3] * a0 + Q[4] * a1 + Q[5] * a2);
                const z = k0 * (Q[6] * a0 + Q[7] * a1 + Q[8] * a2), d = x * F[0] + y * F[1] + z * F[2];
                if (d < minDot) continue;
                const k = 2 * S / (1 + d), sx = W / 2 + k * (x * R[0] + y * R[1]);
                const sy = H / 2 - k * (x * U[0] + y * U[1] + z * U[2]);
                if (sx < -5 || sx > W + 5 || sy < -5 || sy > H + 5) continue;
                const size = clamp((limit + 0.5 - mag) * 0.52, 0.55, 4.2) * grow;
                g.globalAlpha = clamp(0.35 + (limit - mag) * 0.28, 0.35, 1) * clamp(1.15 - tw * (0.5 + mag * 0.2), 0, 1);
                g.fillStyle = starColor(st[4 * i + 3]);
                if (size < 0.9) g.fillRect(sx - size, sy - size, 2 * size, 2 * size);
                else { circle(sx, sy, size); g.fill(); }
            }
            g.globalAlpha = 1;
        }

        const horizonRing = [];
        for (let az = 0; az < 360; az += 0.5) horizonRing.push(horizontal(0, az));

        function paintGround() {
            // The point opposite the view is always below the horizon, so the ground is
            // everything outside the horizon's curve.
            const flat = ring => ring.map(p => project(p).map(v => clamp(v, -1e5, 1e5)));
            const path = p => { g.moveTo(p[0][0], p[0][1]); for (let i = 1; i < p.length; i++) g.lineTo(p[i][0], p[i][1]); g.closePath(); };
            const edge = flat(horizonRing), limit = flat(place.limit.ring);
            g.beginPath(); path(edge); path(limit); g.fillStyle = COLOR.blocked; g.fill('evenodd');
            g.beginPath(); g.rect(-2e5, -2e5, 4e5, 4e5); path(edge); g.fillStyle = COLOR.ground; g.fill('evenodd');
            g.lineJoin = 'round'; g.lineWidth = 1.5;
            g.beginPath(); path(edge); g.strokeStyle = COLOR.horizon; g.stroke();
            g.beginPath(); path(limit); g.setLineDash([2, 5]); g.strokeStyle = COLOR.limit; g.stroke(); g.setLineDash([]);

            // Compass, just under the horizon
            for (let i = 0; i < 8; i++) {
                const h = horizontal(0, i * 45);
                if (dot(h, F) < -0.3) continue;
                const q = project(h), e = project(horizontal(-1, i * 45)), n = Math.hypot(e[0] - q[0], e[1] - q[1]) || 1;
                const x = q[0] + (e[0] - q[0]) / n * 18, y = q[1] + (e[1] - q[1]) / n * 18;
                if (x > 10 && x < W - 10 && q[1] < H && y > 0) {
                    label(t('sky_dir_' + DIRECTIONS[i]), x, Math.min(y, H - 14), (i % 2 ? '500 12px ' : '700 15px ') + SANS,
                          i % 2 ? COLOR.compassMinor : COLOR.compass, 'center', true);
                }
            }
        }

        /** The limit's name, along the line where it is straight enough and free. */
        function nameLimit() {
            const L = place.limit, name = L.mask ? t('sky_mask') : t('sky_minimum', { n: L.floor });
            const font = '500 11px ' + SANS, target = W * 0.76;
            g.font = font;
            const half = g.measureText(name).width / 2 + 8;
            const spot = az => project(horizontal(L.at(az), az));
            let best = null, bestGap = Infinity;
            for (let az = 0; az < 360; az++) {
                if (dot(horizontal(L.at(az), az), F) < 0) continue;
                const q = spot(az), gap = Math.abs(q[0] - target);
                if (gap >= bestGap || q[0] < half + 10 || q[0] > W - 90 - half || q[1] < 70 || q[1] > H - 34) continue;
                const a = spot(az - 4), b = spot(az + 4);
                if (Math.hypot((a[0] + b[0]) / 2 - q[0], (a[1] + b[1]) / 2 - q[1]) >= 5) continue;
                if (boxes.some(o => q[0] - half < o[2] && q[0] + half > o[0] && q[1] - 30 < o[3] && q[1] + 30 > o[1])) continue;
                bestGap = gap;
                best = [q[0], q[1], Math.atan2(b[1] - a[1], b[0] - a[0])];
            }
            if (!best) return;
            if (Math.abs(best[2]) > Math.PI / 2) best[2] += Math.PI;    // never upside down
            g.save();
            g.translate(best[0], best[1]); g.rotate(best[2]);
            g.textAlign = 'center'; g.textBaseline = 'middle';
            g.lineWidth = 3; g.strokeStyle = COLOR.halo; g.strokeText(name, 0, -11);
            g.fillStyle = COLOR.limit; g.fillText(name, 0, -11);
            g.restore();
            boxes.push([best[0] - half, best[1] - 26, best[0] + half, best[1] + 26]);
        }

        const fade = o => o === selected || o === hovered || !o.hidden ? 1 : o.alt < 0 ? 0.32 : 0.6;

        function paintObjects() {
            const marks = [];
            for (const o of objects) {
                o.q = null;
                if (dot(o.h, F) < -0.85) continue;
                const q = project(o.h), r = objectRadius(o), hot = o === hovered || o === selected;
                if (!onScreen(q, r + 20)) continue;
                o.q = q; o.r = r;
                marks.push(o);
                const alpha = fade(o);
                g.lineWidth = hot ? 2.2 : 1.6;
                circle(q[0], q[1], r);
                if (o.minutes) {
                    g.globalAlpha = alpha * clamp(1.05 - r / 28, 0.16, 0.95);
                    g.fillStyle = COLOR.teal; g.fill();
                }
                g.globalAlpha = alpha;
                g.strokeStyle = o.minutes || o.ringed ? COLOR.teal : COLOR.open;
                g.stroke();
                if (o.ringed) { circle(q[0], q[1], r + 4); g.stroke(); }
                if (o === selected) { circle(q[0], q[1], r + 9); g.strokeStyle = COLOR.selected; g.lineWidth = 1; g.stroke(); }
            }
            return marks;
        }

        function paintBodies() {
            const marks = [];
            for (const b of bodies) {
                b.q = null;
                if (dot(b.h, F) < -0.7 || ((b.body === 'neptune' || b.body === 'uranus') && view.fov > 60 && b !== selected)) continue;
                const q = project(b.h);
                if (!onScreen(q, 30)) continue;
                const real = b.det.diameterArcsec / 7200 * DEG * S;
                b.r = b.body === 'moon' ? Math.max(9, real) : Math.max(clamp(4.6 - b.det.mag * 0.5, 3, 6), real);
                b.q = q;
                marks.push(b);
                g.globalAlpha = fade(b);
                if (b.body === 'moon') paintMoon(b);
                else { circle(q[0], q[1], b.r); g.fillStyle = COLOR.bodies[b.body]; g.fill(); }
                if (b === selected || b === hovered) {
                    circle(q[0], q[1], b.r + 6); g.strokeStyle = COLOR.selected; g.lineWidth = 1; g.stroke();
                }
            }
            return marks;
        }

        function paintMoon(b) {
            const x = b.q[0], y = b.q[1], r = b.r, k = b.det.illuminated, d = dot(sun, b.h);
            // A point next to the Moon towards the Sun gives the lit side's direction
            let v = sun.map((s, i) => s - d * b.h[i]);
            const n = Math.hypot(v[0], v[1], v[2]) || 1;
            v = b.h.map((m, i) => m + v[i] / n * 0.003);
            const e = project(v), c = 1 - 2 * k;
            g.save();
            g.translate(x, y);
            const glow = g.createRadialGradient(0, 0, r, 0, 0, r * 4);
            glow.addColorStop(0, `rgba(${COLOR.moonGlow},${0.3 * k})`);
            glow.addColorStop(1, `rgba(${COLOR.moonGlow},0)`);
            circle(0, 0, r * 4); g.fillStyle = glow; g.fill();
            g.rotate(Math.atan2(e[1] - y, e[0] - x));
            circle(0, 0, r); g.fillStyle = COLOR.moonDark; g.fill();
            g.beginPath(); g.arc(0, 0, r, -Math.PI / 2, Math.PI / 2);
            g.ellipse(0, 0, Math.abs(c) * r, r, 0, Math.PI / 2, -Math.PI / 2, c > 0);
            g.fillStyle = COLOR.moonLit; g.fill();
            g.restore();
        }

        /** Most important first, more of them as you zoom in. */
        function paintLabels(marks) {
            const fov = view.fov;
            for (const m of marks) {
                const r = Math.min(m.r, 9);
                boxes.push([m.q[0] - r, m.q[1] - r, m.q[0] + r, m.q[1] + r]);
            }
            g.globalAlpha = 1;
            if (fov <= 150) nameLimit();
            const rank = m => m === selected || m === hovered ? 0 : m.body ? 1 : m.ringed ? 2 : m.minutes ? 3 : 4;
            const sorted = marks.map(m => [rank(m), m]).sort((a, b) => a[0] - b[0] || (b[1].size || 0) - (a[1].size || 0));
            for (const [k, m] of sorted) {
                if (m === selected || (k === 4 && fov > 100) || (k === 3 && fov > 150)) continue;
                if (m.hidden && k > 0 && fov > (m.alt < 0 ? 60 : 130)) continue;
                g.globalAlpha = m.hidden && k ? (m.alt < 0 ? 0.45 : 0.75) : 1;
                const big = m.r > 30, off = m.r + (m.ringed ? 11 : 7);
                const y = big ? (m.r < H / 2 - 40 ? m.q[1] + m.r + 16 : m.q[1]) : m.q[1];
                label(m.id + (m.name && (fov < 40 || k === 0) ? '  ' + m.name : ''), m.q[0] + (big ? 0 : off), y,
                      m.body ? '600 12px ' + SANS : '500 12px ' + MONO,
                      m.body ? COLOR.bodyLabel : m.minutes || k === 2 ? COLOR.objectLabel : COLOR.openLabel,
                      big ? 'center' : 'left', k === 0);
            }
        }

        function paintSkyLabels(tw) {
            const fov = view.fov;
            const at = u => {
                const h = turn(sky, u);
                if (dot(h, F) < -0.2 || h[2] < 0) return null;
                const q = project(h);
                return onScreen(q, 0) ? q : null;
            };
            g.globalAlpha = 1 - 0.5 * tw;
            if (fov > 14) {
                const rank = fov > 130 ? 1 : fov > 80 ? 2 : 3;
                for (const c of data.con) {
                    const q = c.rank <= rank && at(c.u);
                    if (q) label(c.label, q[0], q[1], '500 11px ' + SANS, COLOR.constellation, 'center');
                }
            }
            const faintest = fov > 130 ? 1.3 : fov > 70 ? 2 : 3.1;
            for (const s of data.named) {
                const q = s.mag <= faintest && at(s.u);
                if (q) label(s.label, q[0] + 8, q[1] + 9, '400 11px ' + SANS, COLOR.star, 'left');
            }
        }

        const direction = az => t('sky_dir_' + DIRECTIONS[Math.round(mod360(az) / 45) % 8]);
        const gap = (a, b) => Math.abs(mod360(a - b + 180) - 180);

        function paintControls() {
            const fov = view.fov < 10 ? view.fov.toFixed(1) : String(Math.round(view.fov));
            const where = isWhole()
                ? t('sky_whole') + (gap(view.az, 180) < 10 ? ' · ' + t('sky_south_down') : gap(view.az, 0) < 10 ? ' · ' + t('sky_north_down') : '')
                : view.alt > 86 ? t('sky_at_zenith', { fov: fov })
                    : t('sky_looking', { direction: direction(view.az), alt: Math.round(view.alt), fov: fov });
            if ($('where').textContent !== where) $('where').textContent = where;
            for (const b of $('zoom').children) b.classList.toggle('is-active', Math.abs(b.dataset.fov - view.fov) < 0.5);
            for (const b of $('look').children) {
                b.classList.toggle('is-active', b.dataset.az === 'whole' ? isWhole() : view.alt <= 86 && gap(view.az, +b.dataset.az) < 12);
            }
        }

        // -------------------------------------------------------------- box and card

        const textFor = o => describeHtml(describe(o, {
            t: t, time: clock(now), limit: place.limit, conNames: data && data.conNames, clock: clock,
        }));

        /** Put the first picture that loads into `box`; the figure stays hidden until then. */
        function showPicture(box, o) {
            const figure = box.querySelector('figure'), token = {};
            pictureTokens.set(box, token);
            figure.hidden = true;
            figure.textContent = '';
            box.classList.remove('has-picture');
            if (o.body) return;
            if (!own) own = ownPictures(options.guest ? null : options.index);
            const list = picturesFor(o, own, options.guest, navigator.onLine);
            (function attempt(i) {
                if (i >= list.length) return;
                const img = document.createElement('img');
                img.alt = o.id;
                img.onload = () => {
                    if (pictureTokens.get(box) !== token) return;
                    figure.textContent = '';
                    figure.appendChild(img);
                    if (list[i].credit) {
                        const caption = document.createElement('figcaption');
                        caption.textContent = caption.title = list[i].credit;
                        figure.appendChild(caption);
                    }
                    figure.hidden = false;
                    box.classList.add('has-picture');
                    if (box === tip) placeTip();
                    draw();
                };
                img.onerror = () => { if (pictureTokens.get(box) === token) attempt(i + 1); };
                img.src = list[i].url;
            })(0);
        }

        /** The card for the selection: built when it changes, only its text renewed after that. */
        function refreshCard() {
            if (!selected || !place) { card.hidden = true; cardFor = null; return; }
            card.querySelector('.sky-text').innerHTML = textFor(selected);
            if (cardFor !== selected.id) {
                cardFor = selected.id;
                $('open-chart').hidden = $('open-framing').hidden = !!selected.body;
                $('open-body').hidden = !selected.body;
                showPicture(card, selected);
            }
        }

        function select(o) {
            selected = o;
            hovered = null;
            tip.hidden = true;
            refreshCard();
            draw();
        }

        /** The card next to its object, clear of the zoom buttons. */
        function position(box, o) {
            if (!o || !o.q) { box.hidden = true; return; }
            box.hidden = false;
            const w = box.offsetWidth, h = box.offsetHeight, r = Math.min(o.r, 120) + 18;
            let x = o.q[0] + r;
            if (x + w > W - 90) x = o.q[0] - r - w;
            x = clamp(x, 10, Math.max(10, W - w - 90));
            box.style.transform = `translate(${Math.round(x)}px,${Math.round(clamp(o.q[1] - h / 2, 10, Math.max(10, H - h - 10)))}px)`;
        }

        let hoverTimer = 0, tipAt = [0, 0];
        function hover(p) {
            const o = hit(p[0], p[1], 6);
            cv.classList.toggle('is-hit', !!o);
            if (o !== hovered) {
                hovered = o;
                draw();
                clearTimeout(hoverTimer);
                if (o && o !== selected) {
                    tip.querySelector('.sky-text').innerHTML = textFor(o);
                    tip.querySelector('figure').hidden = true;
                    // Not for every object the mouse crosses on its way
                    hoverTimer = setTimeout(() => { if (hovered === o && !tip.hidden) showPicture(tip, o); }, 150);
                }
            }
            if (!o || o === selected) { tip.hidden = true; return; }
            tip.hidden = false;
            tipAt = p;
            placeTip();
        }
        function placeTip() {
            const w = tip.offsetWidth, h = tip.offsetHeight;
            let x = tipAt[0] + 18;
            if (x + w > W - 8) x = tipAt[0] - w - 18;
            tip.style.transform = `translate(${Math.max(8, x)}px,${clamp(tipAt[1] + 16, 8, Math.max(8, H - h - 8))}px)`;
        }

        // -------------------------------------------------------------- handling

        function hit(x, y, pad) {
            let best = null, bestScore = Infinity;
            for (const o of bodies.concat(objects)) {
                if (!o.q) continue;
                const d = Math.hypot(o.q[0] - x, o.q[1] - y);
                if (d >= o.r + pad) continue;
                const score = o.r > 40 ? d + o.r : d;        // a small object inside a large one wins
                if (score < bestScore) { bestScore = score; best = o; }
            }
            return best;
        }

        function glide(to, ms) {
            cancelAnimationFrame(anim);
            const from = Object.assign({}, view), t0 = performance.now();
            const daz = to.az === undefined ? 0 : mod360(to.az - from.az + 180) - 180;
            const length = matchMedia('(prefers-reduced-motion: reduce)').matches ? 1 : ms || 380;
            (function step(at) {
                const k = clamp((at - t0) / length, 0, 1), e = k * k * (3 - 2 * k);
                view.az = mod360(from.az + daz * e);
                if (to.alt !== undefined) view.alt = clamp(from.alt + (to.alt - from.alt) * e, 1, 90);
                if (to.fov) view.fov = from.fov * Math.pow(to.fov / from.fov, e);
                draw();
                if (k < 1 && active) anim = requestAnimationFrame(step);
            })(t0);
        }

        /** Zoom by a factor, keeping what is under (x, y) in place. */
        function zoomAt(factor, x, y) {
            cancelAnimationFrame(anim);
            setView();
            const a = unproject(x, y);
            view.fov = clamp(view.fov * factor, 2, dome());
            setView();
            const b = unproject(x, y);
            if (a.alt < 82 && b.alt < 82 && view.alt < 85) {
                view.az = mod360(view.az + mod360(a.az - b.az + 180) - 180);
                view.alt = clamp(view.alt + a.alt - b.alt, 1, 90);
            }
            draw();
        }

        const pointers = new Map();
        let travelled = 0, pinch = 0;
        const at = e => { const r = cv.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };

        cv.addEventListener('pointerdown', e => {
            cancelAnimationFrame(anim);
            cv.setPointerCapture(e.pointerId);
            pointers.set(e.pointerId, at(e));
            travelled = pointers.size > 1 ? 99 : 0;
            pinch = 0;
            tip.hidden = true;
        });
        cv.addEventListener('pointermove', e => {
            if (!sky) return;
            const p = at(e), o = pointers.get(e.pointerId);
            if (!o) { if (e.pointerType === 'mouse') hover(p); return; }
            pointers.set(e.pointerId, p);
            if (pointers.size === 2) {
                const [a, b] = [...pointers.values()], d = Math.hypot(a[0] - b[0], a[1] - b[1]);
                if (pinch && d) zoomAt(pinch / d, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2);
                pinch = d;
                return;
            }
            const dx = p[0] - o[0], dy = p[1] - o[1];
            travelled += Math.abs(dx) + Math.abs(dy);
            if (travelled < 5) return;
            cv.classList.add('is-dragging');
            view.az = mod360(view.az - dx / S / DEG / Math.max(0.25, Math.cos(view.alt * DEG)));
            view.alt = clamp(view.alt + dy / S / DEG, 1, 90);
            draw();
        });
        const release = e => {
            if (!pointers.delete(e.pointerId)) return;
            cv.classList.remove('is-dragging');
            if (e.type === 'pointerup' && travelled < 5 && sky) {
                const p = at(e);
                select(hit(p[0], p[1], e.pointerType === 'mouse' ? 6 : 14));
            }
        };
        cv.addEventListener('pointerup', release);
        cv.addEventListener('pointercancel', release);
        cv.addEventListener('pointerleave', () => { if (hovered) { hovered = null; draw(); } tip.hidden = true; });

        // On the whole panel, so the page does not scroll over the buttons or the card either
        panel.addEventListener('wheel', e => {
            e.preventDefault();
            if (!sky || e.target !== cv) return;
            tip.hidden = true;
            const p = at(e), delta = clamp(e.deltaY * (e.deltaMode ? 20 : 1), -120, 120);
            zoomAt(Math.exp(delta * (e.ctrlKey ? 0.01 : 0.0022)), p[0], p[1]);
        }, { passive: false });

        panel.addEventListener('keydown', e => {
            if (e.key === 'Escape' && selected) { select(null); cv.focus({ preventScroll: true }); e.preventDefault(); return; }
            if (e.target !== cv || !sky || e.ctrlKey || e.metaKey || e.altKey) return;
            const s = view.fov / 12;
            const step = { ArrowLeft: [-s, 0], ArrowRight: [s, 0], ArrowUp: [0, s], ArrowDown: [0, -s] }[e.key];
            if (step) {
                view.az = mod360(view.az + step[0]);
                view.alt = clamp(view.alt + step[1], 1, 90);
                draw();
            } else if (e.key === '+' || e.key === '=') zoomAt(0.8, W / 2, H / 2);
            else if (e.key === '-') zoomAt(1.25, W / 2, H / 2);
            else return;
            e.preventDefault();
        });

        $('zoom').addEventListener('click', e => {
            const b = e.target.closest('button');
            if (!b || !sky) return;
            if (b.dataset.zoom) { glide({ fov: clamp(view.fov * b.dataset.zoom, 2, dome()) }, 200); return; }
            const fov = +b.dataset.fov;
            glide(selected && fov < 90 ? { fov: fov, az: selected.az, alt: selected.alt } : { fov: fov });
        });
        $('look').addEventListener('click', e => {
            const b = e.target.closest('button');
            if (!b || !sky) return;
            glide(b.dataset.az === 'whole' ? { alt: 90, az: home(), fov: dome() }
                : { az: +b.dataset.az, alt: view.alt > 70 || view.alt < 12 ? 25 : view.alt, fov: Math.min(view.fov, 120) });
        });
        $('close').addEventListener('click', () => { select(null); cv.focus({ preventScroll: true }); });
        $('open-chart').addEventListener('click', () => { if (selected) options.openChart(selected.id, 'chart'); });
        $('open-framing').addEventListener('click', () => { if (selected) options.openChart(selected.id, 'framing'); });
        $('open-body').addEventListener('click', () => { if (selected) options.openBody(selected.body); });
        slider.addEventListener('input', () => {
            if (!place) return;
            moved = true;
            now = +slider.value;
            setTime();
        });

        $('now').addEventListener('click', () => {
            const live = liveTime();
            if (live !== null) {
                moved = false;           // the next tick follows the clock again
                now = live;
                setTime();
            }
            showNow();
            slider.focus({ preventScroll: true });
        });

        // -------------------------------------------------------------- size and visibility

        /** The panel fills the window below the tabs, down to a minimum height. */
        function fit() {
            if (!active) return;
            fitTicks();
            const top = el.getBoundingClientRect().top + window.scrollY;
            const room = window.innerHeight - top - $('footer').offsetHeight - 24;
            panel.style.height = Math.max(420, Math.round(room)) + 'px';
        }
        new ResizeObserver(() => {
            const r = panel.getBoundingClientRect(), scale = Math.min(2, window.devicePixelRatio || 1);
            if (!r.width || !r.height) return;
            W = panel.clientWidth; H = panel.clientHeight;
            cv.width = Math.round(W * scale); cv.height = Math.round(H * scale);
            g.setTransform(scale, 0, 0, scale, 0, 0);
            view.fov = Math.min(view.fov, dome());
            dirty = true;
            paint();                      // at once: a resized canvas is empty
        }).observe(panel);
        window.addEventListener('resize', fit);
        if (document.fonts && document.fonts.ready) document.fonts.ready.then(draw);

        return {
            show() { active = true; loadData(); fit(); draw(); },
            hide() { active = false; cancelAnimationFrame(anim); tip.hidden = true; hovered = null; },
            fit: fit,
            update: update,
            view: view,
            stats: stats,
        };
    }

    return {
        create: create,
        unit: unit, skyAt: skyAt, turn: turn, sunAt: sunAt, altOf: altOf, azOf: azOf,
        nightFor: nightFor, startTime: startTime, clockInNight: clockInNight, usableTonight: usableTonight,
        buildLimit: buildLimit, objectFromRow: objectFromRow, constellationName: constellationName,
        ownPictures: ownPictures, picturesFor: picturesFor, describe: describe, describeHtml: describeHtml,
        prepareData: prepareData,
    };
});
