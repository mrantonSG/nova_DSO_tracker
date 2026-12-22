"""Usable subs + project exposure plan: what the journal page and the project
report render (session form usable inputs, session view, both plan surfaces).

The data layer is covered by tests/test_usable_subs_plan.py; these only pin the
markup the templates build from it.
"""
import json
import re
from datetime import date

from nova.models import DbUser, JournalSession, Project, UserCustomFilter
from nova.record_links import sync_session_links

FIXED = ("L", "R", "G", "B", "Ha", "OIII", "SII")


def _user(db):
    return db.query(DbUser).filter_by(username="default").one()


def _custom_filter(db, user):
    db.add(UserCustomFilter(user_id=user.id, filter_key="custom_nb", filter_label="NB"))
    db.commit()


def _session(db, user, day, project=None, custom=None, **cols):
    s = JournalSession(user_id=user.id, date_utc=day, object_name="M42")
    if custom is not None:
        s.custom_filter_data = json.dumps(custom)
    for key, value in cols.items():
        setattr(s, key, value)
    if project is not None:
        s.projects.append(project)
    db.add(s)
    sync_session_links(db, s)   # the object page finds sessions by UID
    db.commit()
    return s


def _project(db, user, plan=None):
    p = Project(id="ui-plan", user_id=user.id, name="Plan UI", status="In Progress",
                target_object_name="M42", exposure_plan=plan)
    db.add(p)
    db.commit()
    return p


def _page(client, query):
    resp = client.get(f"/graph_dashboard/M42?tab=journal&{query}")
    assert resp.status_code == 200
    return resp.get_data(as_text=True)


def _input(html, name):
    """The one <input> tag with this exact name (attributes may span lines)."""
    tags = re.findall(r'<input\b[^>]*\bname="%s"[^>]*>' % re.escape(name), html, re.S)
    assert len(tags) == 1, (name, tags)
    return tags[0]


def _value(tag):
    m = re.search(r'\bvalue="([^"]*)"', tag)
    return m.group(1) if m else None


def _section(html, start_marker, end_marker):
    a = html.index(start_marker)
    return html[a:html.index(end_marker, a)]


# =============================================================================
# Session form: usable inputs
# =============================================================================

def test_add_mode_renders_every_usable_input_empty(client, db_session):
    user = _user(db_session)
    _custom_filter(db_session, user)
    html = _page(client, "add=true")

    light = _input(html, "light_usable")
    assert _value(light) == ""
    assert 'data-usable-for="number_of_subs_light"' in light
    assert 'data-usable-exp="exposure_time_per_sub_sec"' in light
    for key in FIXED:
        tag = _input(html, f"filter_{key}_usable")
        assert _value(tag) == ""
        assert f'data-usable-for="filter_{key}_subs"' in tag
        assert 'min="0"' in tag and 'step="1"' in tag
    custom = _input(html, "filter_custom_nb_usable")
    assert _value(custom) == ""
    assert 'data-usable-for="filter_custom_nb_subs"' in custom
    assert 'aria-label="NB – Usable"' in custom
    assert "Leave empty if not sorted yet — all subs count." in html


def test_edit_form_renders_the_saved_usable_counts(client, db_session):
    user = _user(db_session)
    _custom_filter(db_session, user)
    s = _session(db_session, user, date(2026, 1, 10),
                 number_of_subs_light=20, exposure_time_per_sub_sec=60,
                 filter_Ha_subs=5, filter_Ha_exposure_sec=300,
                 custom={"filter_custom_nb_subs": 4, "filter_custom_nb_exposure_sec": 300,
                         "filter_custom_nb_usable": 2, "filter_Ha_usable": 3,
                         "light_usable": 0})
    html = _page(client, f"session_id={s.id}")

    assert _value(_input(html, "light_usable")) == "0"        # 0 = none usable, not empty
    assert _value(_input(html, "filter_Ha_usable")) == "3"
    assert _value(_input(html, "filter_OIII_usable")) == ""   # not sorted
    assert _value(_input(html, "filter_custom_nb_usable")) == "2"
    assert _value(_input(html, "filter_custom_nb_subs")) == "4"


def test_exposure_table_has_a_usable_column_and_readout_lines(client, db_session):
    html = _page(client, "add=true")
    head = _section(html, 'class="filter-exp-head"', "</div>")
    assert re.search(r"<span>Exp \(s\)</span><span>Usable</span>", head)
    assert 'data-usable-line="light"' in html
    assert 'data-usable-line="total"' in html
    assert "Session total" in html


def test_js_strings_come_from_the_template(client, db_session):
    html = _page(client, "add=true")
    assert re.search(r'usable:\s+"Usable",', html)
    assert 'name="filter_${key}_usable"' in html            # dynamic custom rows get the input too


# =============================================================================
# Session view: "usable / taken"
# =============================================================================

def test_session_view_shows_usable_over_taken_only_when_sorted(client, db_session):
    user = _user(db_session)
    s = _session(db_session, user, date(2026, 1, 11),
                 number_of_subs_light=20, exposure_time_per_sub_sec=60,
                 filter_Ha_subs=5, filter_Ha_exposure_sec=300,
                 filter_R_subs=7, filter_R_exposure_sec=60,
                 custom={"filter_Ha_usable": 3, "light_usable": 18})
    html = _page(client, f"session_id={s.id}")
    view = _section(html, 'id="acq-tab"', 'id="journal-detail-form"')

    assert re.search(r"H-alpha \(Ha\):</dt>\s*<dd[^>]*>\s*3 / 5 subs x\s*300", view)
    assert re.search(r"Red \(R\):</dt>\s*<dd[^>]*>\s*7\s+subs x", view)
    assert re.search(r"# Light Subs:</dt>\s*<dd[^>]*>\s*18 / 20", view)


# =============================================================================
# Project: plan editor
# =============================================================================

def _plan_project(db_session):
    user = _user(db_session)
    _custom_filter(db_session, user)
    p = _project(db_session, user, plan=json.dumps(
        {"Ha": 90, "osc:lextreme": 110, "OIII": 60}))
    # Ha sorted: 8 of 10 usable; OSC and R not sorted
    _session(db_session, user, date(2026, 1, 1), project=p,
             filter_Ha_subs=10, filter_Ha_exposure_sec=300, custom={"filter_Ha_usable": 8})
    _session(db_session, user, date(2026, 1, 2), project=p,
             number_of_subs_light=24, exposure_time_per_sub_sec=300,
             filter_used_session="L-Extreme")
    _session(db_session, user, date(2026, 1, 3), project=p,
             filter_R_subs=6, filter_R_exposure_sec=60)
    return p


def test_plan_editor_lists_every_filter_with_prefilled_hours(client, db_session):
    p = _plan_project(db_session)
    html = _page(client, f"project_id={p.id}")
    form = _section(html, 'id="journal-project-edit-form"', "</form>")

    assert re.search(r'<input type="hidden" name="exposure_plan_present" value="1">', form)
    assert ">Plan</div>" in form
    names = re.findall(r'name="plan_target_([^"]+)"', form)
    assert names == ["L", "R", "G", "B", "Ha", "OIII", "SII", "custom_nb", "osc:lextreme"]
    assert _value(_input(form, "plan_target_Ha")) == "1.5"
    assert _value(_input(form, "plan_target_OIII")) == "1"
    assert _value(_input(form, "plan_target_osc:lextreme")) == "1.83"
    assert _value(_input(form, "plan_target_L")) == ""
    assert _value(_input(form, "plan_target_custom_nb")) == ""
    assert re.search(r">L-Extreme<span class=\"field-unit\">h</span></label>", form)  # first-seen spelling
    assert "Hours of usable data per filter. Empty = no target." in form


def test_plan_editor_on_a_project_without_plan_or_sessions(client, db_session):
    user = _user(db_session)
    p = _project(db_session, user)
    form = _section(_page(client, f"project_id={p.id}"),
                    'id="journal-project-edit-form"', "</form>")
    assert 'name="exposure_plan_present" value="1"' in form
    names = re.findall(r'name="plan_target_([^"]+)"', form)
    assert names == list(FIXED)
    assert all(_value(_input(form, f"plan_target_{k}")) == "" for k in FIXED)


# =============================================================================
# Project: plan status (journal Overview tab and report)
# =============================================================================

def _row(block, key):
    m = re.search(r'<li class="plan-status-row[^"]*" data-filter-key="%s".*?</li>' % re.escape(key),
                  block, re.S)
    assert m, key
    return re.sub(r"\s+", " ", m.group(0))


def _bar(row):
    """(fill width, marker position, start of the extra segment or None), in %."""
    def pct(cls, prop):
        found = re.findall(r'class="plan-status-%s" style="%s: ([\d.]+)%%;"' % (cls, prop), row)
        assert len(found) <= 1, (cls, found)
        return float(found[0]) if found else None
    return pct("fill", "width"), pct("marker", "left"), pct("extra", "left")


def _overview(html):
    return _section(html, 'id="project-overview-tab"', 'id="project-report-tab"')


def test_status_with_a_plan(client, db_session):
    p = _plan_project(db_session)
    block = _overview(_page(client, f"project_id={p.id}"))

    ha = _row(block, "Ha")
    assert "40m / 1h 30m" in ha
    assert "50m to go · 10 × 300s" in ha
    assert _bar(ha) == (44.4, 100.0, None)    # in progress: marker at the right end
    assert "is-done" not in ha

    osc = _row(block, "osc:lextreme")
    assert "L-Extreme" in osc
    assert "2h / 1h 50m" in osc
    assert re.search(r'<span class="plan-status-done">done \+10m</span>', osc)
    assert "is-done" in osc
    assert _bar(osc) == (91.7, 91.7, 91.7)    # 110 of 120 min: marker, then the extra segment

    r = _row(block, "R")                      # data but no target: no bar
    assert "is-untargeted" in r
    assert "is-done" not in r
    assert "plan-status-bar" not in r and "plan-status-marker" not in r
    assert "6m usable" in r

    assert "--filter-" not in block           # plan rows are coloured by status, not filter

    flat = re.sub(r"\s+", " ", block)
    assert "Total</span> <span class=\"plan-status-total-figures\">2h 30m / 4h 20m · 57%" in flat   # 57.7, rounded down
    assert "Captured 2h 56m · 2 subs rejected · 2 sessions not sorted" in flat
    assert "No plan yet" not in block
    assert ".0h" not in block and ".0m" not in block
    assert '<div class="plan-section-title">Plan</div>' in block
    assert "Exposure Summary" not in block


def test_status_target_without_any_exposure(client, db_session):
    p = _plan_project(db_session)
    oiii = _row(_overview(_page(client, f"project_id={p.id}")), "OIII")
    assert "0m / 1h" in oiii
    assert "1h to go" in oiii
    assert "×" not in oiii                     # no exposure known: no subs count
    assert _bar(oiii) == (0.0, 100.0, None)
    assert "is-done" not in oiii


def test_status_done_exactly_at_the_target(client, db_session):
    user = _user(db_session)
    p = _project(db_session, user, plan=json.dumps({"Ha": 50}))
    _session(db_session, user, date(2026, 1, 1), project=p,
             filter_Ha_subs=10, filter_Ha_exposure_sec=300)
    ha = _row(_overview(_page(client, f"project_id={p.id}")), "Ha")
    assert "50m / 50m" in ha
    assert '<span class="plan-status-done">done</span>' in ha      # no "+0m"
    assert "is-done" in ha
    assert _bar(ha) == (100.0, 100.0, None)


def test_status_done_with_extra_time(client, db_session):
    user = _user(db_session)
    p = _project(db_session, user, plan=json.dumps({"Ha": 60}))
    # 20 taken, 16 usable: 80 of 60 min; the rejected subs don't move the bar
    _session(db_session, user, date(2026, 1, 1), project=p,
             filter_Ha_subs=20, filter_Ha_exposure_sec=300, custom={"filter_Ha_usable": 16})
    ha = _row(_overview(_page(client, f"project_id={p.id}")), "Ha")
    assert '<span class="plan-status-done">done +20m</span>' in ha
    assert "is-done" in ha
    assert _bar(ha) == (75.0, 75.0, 75.0)
    # the marker is outside the track, whose overflow would clip it
    assert re.search(r'plan-status-extra" style="[^"]*"></span></span> <span class="plan-status-marker"', ha)


def test_status_without_a_plan_keeps_the_totals_and_offers_a_plan(client, db_session):
    user = _user(db_session)
    p = _project(db_session, user)
    _session(db_session, user, date(2026, 1, 1), project=p,
             filter_Ha_subs=10, filter_Ha_exposure_sec=300, custom={"filter_Ha_usable": 7})
    _session(db_session, user, date(2026, 1, 2), project=p,
             filter_Ha_subs=2, filter_Ha_exposure_sec=600)
    block = _overview(_page(client, f"project_id={p.id}"))
    flat = re.sub(r"\s+", " ", block)

    assert "plan-status-row" not in block
    assert "plan-totals-table" in block
    assert '<div class="plan-section-title">Exposure Summary</div>' in block
    assert "var(--filter-ha)" in block                       # this table keeps the filter colours
    assert '<td class="plan-num">mixed</td>' in flat
    assert '<td class="plan-num">1h 10m</td>' in flat        # captured 50m + 20m
    assert '<td class="plan-num">55m</td>' in flat           # usable 35m + 20m
    assert "3 subs rejected · 1 session not sorted" in flat
    assert "Captured" not in flat                            # the Grand Total already says it
    empty = re.search(r'<div class="plan-empty">.*?</div>', block, re.S).group(0)
    assert "No plan yet" in empty
    assert 'class="inline-button-ghost" data-action="toggle-project-edit" data-enable="true"' in empty


def test_status_on_an_empty_project_is_just_the_empty_state(client, db_session):
    user = _user(db_session)
    p = _project(db_session, user)
    block = _overview(_page(client, f"project_id={p.id}"))
    assert "No plan yet" in block
    assert "plan-totals-table" not in block


def test_report_shows_the_plan_without_controls(su_client_logged_in, db_session):
    p = _plan_project(db_session)
    resp = su_client_logged_in.get(f"/project/report_page/{p.id}")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert html.startswith("<!DOCTYPE html>")
    flat = re.sub(r"\s+", " ", html)
    assert '<div class="section-label">Plan</div>' in flat
    assert "50m to go · 10 × 300s" in flat
    assert _bar(_row(html, "Ha")) == (44.4, 100.0, None)
    assert _bar(_row(html, "osc:lextreme")) == (91.7, 91.7, 91.7)
    assert "print-color-adjust: exact" in html               # bars and markers are backgrounds
    assert "--filter-ha:" in html                            # tokens available on the standalone page
    assert "No plan yet" not in html
    assert "<button" not in _section(html, '<div class="section-label">Plan</div>', "</ul>")


def test_report_without_a_plan_keeps_the_totals_table(su_client_logged_in, db_session):
    user = _user(db_session)
    p = _project(db_session, user)
    _session(db_session, user, date(2026, 1, 1), project=p,
             filter_Ha_subs=10, filter_Ha_exposure_sec=300)
    html = su_client_logged_in.get(f"/project/report_page/{p.id}").get_data(as_text=True)
    flat = re.sub(r"\s+", " ", html)
    assert "Total Exposures — All Sessions" in flat
    assert "data-table-mini plan-totals-table" in flat
    assert '<td class="plan-num">50m</td>' in flat
    assert "No plan yet" not in html


# =============================================================================
# Audit follow-ups
# =============================================================================

def test_session_view_caps_a_stored_count_above_the_subs(client, db_session):
    s = _session(db_session, _user(db_session), date(2026, 1, 11),
                 number_of_subs_light=20, exposure_time_per_sub_sec=60,
                 filter_Ha_subs=5, filter_Ha_exposure_sec=300,
                 custom={"filter_Ha_usable": 9, "light_usable": 21})
    view = _section(_page(client, f"session_id={s.id}"), 'id="acq-tab"',
                    'id="journal-detail-form"')
    assert "5 / 5 subs x" in re.sub(r"\s+", " ", view)
    assert "20 / 20" in view and "9 / 5" not in view and "21 / 20" not in view


def test_total_is_99_percent_until_every_target_is_reached(client, db_session):
    user = _user(db_session)
    p = _project(db_session, user, plan=json.dumps({"Ha": 1000}))
    _session(db_session, user, date(2026, 1, 1), project=p,
             filter_Ha_subs=997, filter_Ha_exposure_sec=60)
    assert "· 99%" in _overview(_page(client, f"project_id={p.id}"))
    _session(db_session, user, date(2026, 1, 2), project=p,
             filter_Ha_subs=3, filter_Ha_exposure_sec=60)
    assert "· 100%" in _overview(_page(client, f"project_id={p.id}"))


def _same_name_project(db_session, plan='{"Ha": 60}'):
    user = _user(db_session)
    db_session.add(UserCustomFilter(user_id=user.id, filter_key="custom_ha", filter_label="Ha"))
    p = _project(db_session, user, plan=plan)
    _session(db_session, user, date(2026, 1, 1), project=p,
             filter_Ha_subs=1, filter_Ha_exposure_sec=60, number_of_subs_light=1,
             exposure_time_per_sub_sec=60, filter_used_session="Ha",
             filter_R_subs=1, filter_R_exposure_sec=60,
             custom={"filter_custom_ha_subs": 1, "filter_custom_ha_exposure_sec": 60})
    return p


def _assert_qualified(block):
    assert "plan-name-qualifier" not in _row(block, "Ha")
    assert "plan-name-qualifier" not in _row(block, "R")
    assert '<span class="plan-name-qualifier">custom</span>' in _row(block, "custom_ha")
    assert '<span class="plan-name-qualifier">colour camera</span>' in _row(block, "osc:ha")


def test_rows_with_the_same_name_get_a_qualifier(client, db_session):
    p = _same_name_project(db_session)
    html = _page(client, f"project_id={p.id}")
    _assert_qualified(_overview(html))
    form = _section(html, 'id="journal-project-edit-form"', "</form>")
    assert form.count('class="plan-name-qualifier"') == 2


def test_the_report_qualifies_same_names_too(su_client_logged_in, db_session):
    p = _same_name_project(db_session)
    _assert_qualified(su_client_logged_in.get(
        f"/project/report_page/{p.id}").get_data(as_text=True))


def test_the_totals_table_qualifies_same_names_too(client, db_session):
    p = _same_name_project(db_session, plan=None)
    block = _overview(_page(client, f"project_id={p.id}"))
    assert block.count('class="plan-name-qualifier"') == 2


def test_different_names_get_no_qualifier(client, db_session):
    html = _page(client, f"project_id={_plan_project(db_session).id}")
    assert 'class="plan-name-qualifier"' not in html


def test_plan_editor_offers_to_add_a_filter_by_name(client, db_session):
    p = _plan_project(db_session)
    user = _user(db_session)
    _session(db_session, user, date(2026, 1, 5), filter_used_session='<b>"D2"</b>')
    form = _section(_page(client, f"project_id={p.id}"), 'id="journal-project-edit-form"', "</form>")
    assert 'data-action="plan-add-filter"' in form
    options = re.findall(r'<option value="([^"]*)">', _section(form, "<datalist", "</datalist>"))
    assert "&lt;b&gt;&#34;D2&#34;&lt;/b&gt;" in options
    assert "L-Extreme" not in options                    # has a field already
    # the clone source sits in a <template>: nothing of it is submitted
    assert "plan_new_" not in form


def test_a_target_added_by_name_is_saved_shown_and_escaped(client, db_session):
    user = _user(db_session)
    p = _project(db_session, user)
    client.post(f"/project/{p.id}", data={
        "name": "Plan UI", "status": "In Progress", "target_object_id": "M42",
        "exposure_plan_present": "1", "plan_new_name_0": "<i>L-eX</i>", "plan_new_hours_0": "2"})
    html = _page(client, f"project_id={p.id}")
    assert "&lt;i&gt;L-eX&lt;/i&gt;" in _row(_overview(html), "osc:ilexi")
    assert "<i>L-eX</i>" not in html
    assert _value(_input(html, "plan_target_osc:ilexi")) == "2"


def test_done_is_dark_green_on_screen_only(client, db_session):
    css = _page(client, "add=true")
    for rule in (".plan-status-row.is-done { --plan-color: #6dcab0; }",
                 ".plan-status-done { color: #6dcab0; }"):
        assert len(re.findall(r'@media screen \{[^{}]*\[data-theme="dark"\] ' + re.escape(rule),
                              css)) == 1
        assert css.count(rule) == 1


# =============================================================================
# Session History list: usable / captured time
# =============================================================================

def _history(html):
    """The sidebar as {date: "minutes · rating" text}, plus the raw list markup."""
    block = _section(html, '<table class="session-history-table">', "</table>")
    rows = {}
    for row in re.findall(r'<tr class="clickable-session-row.*?</tr>', block, re.S):
        day = re.search(r'<td class="col-date">([^<]*)<', row).group(1)
        cells = re.findall(r'<td class="col-(?:integ|rating)"[^>]*>(.*?)</td>', row, re.S)
        rows[day] = " ".join("".join(cells).replace("&nbsp;", " ").split())
    return rows, block


def _group_line(block, project_id):
    th = re.search(r'<th\b[^>]*data-project-id="%s".*?</th>' % project_id, block, re.S).group(0)
    return " ".join(re.sub(r"<[^>]+>", "", th).split())


def test_history_list_minutes_and_project_line(client, db_session):
    user = _user(db_session)
    _custom_filter(db_session, user)
    project = _project(db_session, user)
    # Sorted, with a rating
    _session(db_session, user, date(2026, 1, 1), project, {"filter_Ha_usable": 20},
             filter_Ha_subs=50, filter_Ha_exposure_sec=300,
             calculated_integration_time_minutes=250.0, session_rating_subjective=2)
    # Unsorted: as before
    _session(db_session, user, date(2026, 1, 2), project,
             filter_R_subs=63, filter_R_exposure_sec=300,
             calculated_integration_time_minutes=315.0, session_rating_subjective=1)
    # 0 usable
    _session(db_session, user, date(2026, 1, 3), project, {"light_usable": 0},
             number_of_subs_light=10, exposure_time_per_sub_sec=60,
             calculated_integration_time_minutes=10.0)
    # Mixed: Ha sorted (10 of 20), OIII unsorted (all 10), custom above its subs (capped at 5)
    _session(db_session, user, date(2026, 1, 4), project,
             {"filter_Ha_usable": 10, "filter_custom_nb_subs": 5,
              "filter_custom_nb_exposure_sec": 60, "filter_custom_nb_usable": 99},
             filter_Ha_subs=20, filter_Ha_exposure_sec=60,
             filter_OIII_subs=10, filter_OIII_exposure_sec=60,
             calculated_integration_time_minutes=35.0)
    # A usable value for a filter without subs sorts nothing
    _session(db_session, user, date(2026, 1, 5), None, {"filter_L_usable": 3},
             filter_Ha_subs=10, filter_Ha_exposure_sec=60,
             calculated_integration_time_minutes=10.0)

    rows, block = _history(_page(client, ""))
    assert rows == {
        "2026-01-01": "100 / 250 min · 2★",
        "2026-01-02": "315 min · 1★",
        "2026-01-03": "0 / 10 min",
        "2026-01-04": "25 / 35 min",
        "2026-01-05": "10 min",
    }
    # (100 + 315 + 0 + 25) / 60 of (250 + 315 + 10 + 35) / 60
    assert _group_line(block, "ui-plan") == "Plan UI · 7.3 / 10.2 h"
    # The three sorted rows and the project line
    assert block.count('title="Usable / taken"') == 4


def test_history_project_line_without_a_sorted_session(client, db_session):
    user = _user(db_session)
    project = _project(db_session, user)
    _session(db_session, user, date(2026, 1, 1), project,
             filter_Ha_subs=50, filter_Ha_exposure_sec=300,
             calculated_integration_time_minutes=250.0)
    _rows, block = _history(_page(client, ""))
    assert _group_line(block, "ui-plan") == "Plan UI · 4.2 h"
    assert "Usable / taken" not in block


def test_history_list_is_the_same_after_an_ajax_session_switch(client, db_session):
    """The switch fetches the session's page and swaps .session-detail-column only:
    the list stays in place, and what the fetched page would show is the same."""
    user = _user(db_session)
    project = _project(db_session, user)
    ids = [_session(db_session, user, date(2026, 1, n), project, {"filter_Ha_usable": n},
                    filter_Ha_subs=50, filter_Ha_exposure_sec=300,
                    calculated_integration_time_minutes=250.0).id for n in (1, 2)]
    pages = [_page(client, f"session_id={i}") for i in ids]
    lists = [_history(html) for html in pages]
    assert lists[0][0] == lists[1][0] == {"2026-01-01": "5 / 250 min", "2026-01-02": "10 / 250 min"}
    assert _group_line(lists[0][1], "ui-plan") == _group_line(lists[1][1], "ui-plan") == "Plan UI · 0.2 / 8.3 h"
    for html in pages:
        assert html.index("</table>", html.index("session-history-table\">")) < html.index('<div class="session-detail-column">')


def test_history_usable_time_adds_no_query_and_no_json_key(client, db_session):
    from sqlalchemy import event
    from sqlalchemy.engine import Engine
    user = _user(db_session)
    seen = []

    def _count(conn, cursor, statement, *args):
        if "journal_sessions" in statement or "user_custom_filters" in statement:
            seen.append(statement)

    def _queries():
        seen.clear()
        _page(client, "")
        return len(seen)

    def _add(day, custom):
        _session(db_session, user, day, None, custom, filter_Ha_subs=50,
                 filter_Ha_exposure_sec=300, calculated_integration_time_minutes=250.0)

    _add(date(2026, 1, 1), None)
    _add(date(2026, 1, 2), None)
    event.listen(Engine, "before_cursor_execute", _count)
    try:
        unsorted_count = _queries()
        for s in db_session.query(JournalSession).all():
            s.custom_filter_data = json.dumps({"filter_Ha_usable": 20})
        db_session.commit()
        assert _queries() == unsorted_count
    finally:
        event.remove(Engine, "before_cursor_execute", _count)

    resp = client.get("/graph_dashboard/M42?tab=journal&format=json",
                      headers={"Accept": "application/json"})
    assert "usable_min" not in resp.get_data(as_text=True)
