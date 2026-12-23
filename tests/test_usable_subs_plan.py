"""Usable subs (keys inside custom_filter_data) and the project exposure plan:
helpers, the journal save paths, project_detail, the status maths and YAML."""
import json
from datetime import date
from types import SimpleNamespace

import pytest

from nova.helpers import (
    LIGHT_USABLE_KEY, apply_usable_fields, compute_integration_minutes,
    exposure_plan_from_form, normalize_exposure_plan_value, normalize_plan_key,
    osc_filter_plan_key, parse_exposure_plan, parse_usable, plan_hours_to_minutes,
    usable_form_keys,
)
from nova.migration import _migrate_journal, export_user_data
from nova.models import DbUser, JournalSession, Project, UserCustomFilter
from nova.blueprints.projects import _build_project_exposure_summary, _osc_filter_suggestions


# =============================================================================
# Helpers
# =============================================================================

def test_usable_keys_never_change_integration_time():
    base = {
        "number_of_subs_light": 10, "exposure_time_per_sub_sec": 60,
        "filter_Ha_subs": 5, "filter_Ha_exposure_sec": 120,
        "custom_filter_data": json.dumps({"filter_custom_nb_subs": 4,
                                          "filter_custom_nb_exposure_sec": 300}),
    }
    with_usable = dict(base, custom_filter_data=json.dumps({
        "filter_custom_nb_subs": 4, "filter_custom_nb_exposure_sec": 300,
        "filter_custom_nb_usable": 1, "filter_Ha_usable": 0, LIGHT_USABLE_KEY: 3,
    }))
    assert compute_integration_minutes(base) == 40.0
    assert compute_integration_minutes(with_usable) == 40.0


def test_no_usable_key_ends_in_subs():
    assert not any(k.endswith("_subs") for k in usable_form_keys(["custom_nb"]))


@pytest.mark.parametrize("raw,expected", [
    ("", None), (None, None), ("-1", None), ("abc", None), (True, None),
    ("0", 0), ("7", 7), (3, 3), ("4.0", 4),
])
def test_parse_usable(raw, expected):
    assert parse_usable(raw) == expected


def test_apply_usable_fields_only_touches_submitted_keys():
    data = {"filter_Ha_usable": 5, "filter_OIII_usable": 2, LIGHT_USABLE_KEY: 9}
    form = {"filter_Ha_usable": "", "filter_OIII_usable": "0", "filter_R_usable": "-3",
            "filter_custom_nb_usable": "4"}
    apply_usable_fields(data, form, ["custom_nb"])
    assert data == {"filter_OIII_usable": 0, LIGHT_USABLE_KEY: 9,
                    "filter_custom_nb_usable": 4}


def test_osc_names_normalise_together():
    assert osc_filter_plan_key("L-Extreme") == "osc:lextreme"
    assert osc_filter_plan_key("l extreme") == "osc:lextreme"
    assert osc_filter_plan_key("  ") == "osc:light"
    assert osc_filter_plan_key(None) == "osc:light"
    assert osc_filter_plan_key("Ha") == "osc:ha"  # never the mono "Ha" key


def test_plan_keys_and_parsing():
    assert normalize_plan_key("Ha") == "Ha"
    assert normalize_plan_key("ha") is None
    assert normalize_plan_key("osc:L-Extreme") == "osc:lextreme"
    assert normalize_plan_key("osc:--") is None
    assert normalize_plan_key("custom_nb_ii") == "custom_nb_ii"
    assert normalize_plan_key("custom_" + "a" * 41) is None
    assert parse_exposure_plan('{"Ha": 60, "bogus": 5, "OIII": 0, "SII": true, "R": "30"}') == {
        "Ha": 60, "R": 30}
    assert parse_exposure_plan("not json") == {}
    assert parse_exposure_plan(None) == {}
    assert normalize_exposure_plan_value({"Ha": 60}) == '{"Ha": 60}'
    assert normalize_exposure_plan_value("garbage") is None
    assert normalize_exposure_plan_value(None) is None


@pytest.mark.parametrize("label", [
    "X" * 64,                                  # the longest label: slug cut to 40
    "Very Long Narrowband Filter Name With Spaces 12345678901234",
    "日本語フィルター",                          # no a-z/0-9: a digest instead
])
def test_every_key_the_create_route_makes_is_a_valid_plan_key(client, db_session, label):
    resp = client.post("/api/journal/custom-filters", json={"label": label})
    assert resp.status_code == 201
    key = resp.get_json()["key"]
    assert len(key) <= len("custom_") + 40
    assert normalize_plan_key(key) == key
    assert json.loads(exposure_plan_from_form(None, {f"plan_target_{key}": "2"})) == {key: 120}


def test_the_longest_custom_key_is_accepted():
    longest = "custom_" + "a" * 40
    assert normalize_plan_key(longest) == longest
    assert parse_exposure_plan({longest: 30}) == {longest: 30}


def test_plan_from_form_hours_to_minutes():
    current = json.dumps({"Ha": 600, "OIII": 300, "SII": 120})
    form = {"plan_target_Ha": "1.5", "plan_target_OIII": "0",
            "plan_target_osc:L-Extreme": "2", "plan_target_R": "abc",
            "plan_target_nope": "5", "other": "x"}
    assert json.loads(exposure_plan_from_form(current, form)) == {
        "Ha": 90, "SII": 120, "osc:lextreme": 120}


def test_plan_from_form_null_stays_null_and_clearing_gives_empty_object():
    assert exposure_plan_from_form(None, {"plan_target_Ha": ""}) is None
    assert exposure_plan_from_form('{"Ha": 60}', {"plan_target_Ha": ""}) == "{}"
    assert exposure_plan_from_form(None, {"plan_target_Ha": "-2"}) is None
    assert exposure_plan_from_form(None, {"plan_target_Ha": "1e400"}) is None


# =============================================================================
# Journal save paths
# =============================================================================

def _user(db):
    return db.query(DbUser).filter_by(username="default").one()


def _latest_session(db, user):
    db.expire_all()
    return db.query(JournalSession).filter_by(user_id=user.id).order_by(
        JournalSession.id.desc()).first()


def _base_form(**extra):
    form = {
        "session_date": "2025-01-01",
        "target_object_id": "M42",
        "number_of_subs_light": 10, "exposure_time_per_sub_sec": 60,
        "filter_Ha_subs": 5, "filter_Ha_exposure_sec": 120,
        "filter_custom_nb_subs": 4, "filter_custom_nb_exposure_sec": 300,
        "project_selection": "standalone",
    }
    form.update(extra)
    return form


@pytest.fixture
def nb_filter(client, db_session):
    user = _user(db_session)
    db_session.add(UserCustomFilter(user_id=user.id, filter_key="custom_nb", filter_label="NB"))
    db_session.commit()
    return user


def test_add_writes_usable_keys_and_keeps_captured_time(client, db_session, nb_filter):
    resp = client.post("/journal/add", data=_base_form(
        filter_custom_nb_usable="3", filter_Ha_usable="2", light_usable="",
        filter_R_usable="-1", filter_OIII_usable="abc"))
    assert resp.status_code == 302
    s = _latest_session(db_session, nb_filter)
    data = json.loads(s.custom_filter_data)
    assert data == {"filter_custom_nb_subs": 4, "filter_custom_nb_exposure_sec": 300,
                    "filter_custom_nb_usable": 3, "filter_Ha_usable": 2}
    # 10*60 + 5*120 + 4*300 = 2400 s
    assert s.calculated_integration_time_minutes == pytest.approx(40.0)


def test_add_with_only_usable_keys_stores_them(client, db_session, nb_filter):
    form = _base_form(filter_Ha_usable="0")
    del form["filter_custom_nb_subs"], form["filter_custom_nb_exposure_sec"]
    client.post("/journal/add", data=form)
    s = _latest_session(db_session, nb_filter)
    assert json.loads(s.custom_filter_data) == {"filter_Ha_usable": 0}
    assert s.calculated_integration_time_minutes == pytest.approx(20.0)


def test_save_draft_add_writes_usable_keys(client, db_session, nb_filter):
    resp = client.post("/journal/add", data=_base_form(
        form_action="save_draft", filter_Ha_usable="4"))
    assert resp.get_json()["status"] == "ok"
    s = _latest_session(db_session, nb_filter)
    assert s.draft is True
    assert json.loads(s.custom_filter_data)["filter_Ha_usable"] == 4


def test_edit_keeps_unsubmitted_usable_keys_and_applies_submitted(client, db_session, nb_filter):
    client.post("/journal/add", data=_base_form(
        filter_custom_nb_usable="3", filter_Ha_usable="2", light_usable="8"))
    s = _latest_session(db_session, nb_filter)
    sid = s.id

    # 1. A save without any usable field keeps every usable key.
    resp = client.post(f"/journal/edit/{sid}", data=_base_form())
    assert resp.status_code == 302
    data = json.loads(_latest_session(db_session, nb_filter).custom_filter_data)
    assert data["filter_custom_nb_usable"] == 3
    assert data["filter_Ha_usable"] == 2
    assert data[LIGHT_USABLE_KEY] == 8

    # 2. Empty removes (= not sorted), 0 is kept as 0, a new value replaces.
    client.post(f"/journal/edit/{sid}", data=_base_form(
        filter_Ha_usable="", filter_custom_nb_usable="0", light_usable="7"))
    s = _latest_session(db_session, nb_filter)
    data = json.loads(s.custom_filter_data)
    assert "filter_Ha_usable" not in data
    assert data["filter_custom_nb_usable"] == 0
    assert data[LIGHT_USABLE_KEY] == 7
    assert s.calculated_integration_time_minutes == pytest.approx(40.0)


def test_edit_keeps_usable_key_of_a_deleted_custom_filter(client, db_session, nb_filter):
    client.post("/journal/add", data=_base_form(filter_custom_nb_usable="3"))
    sid = _latest_session(db_session, nb_filter).id
    db_session.query(UserCustomFilter).filter_by(user_id=nb_filter.id).delete()
    db_session.commit()
    form = _base_form()
    del form["filter_custom_nb_subs"], form["filter_custom_nb_exposure_sec"]
    client.post(f"/journal/edit/{sid}", data=form)
    data = json.loads(_latest_session(db_session, nb_filter).custom_filter_data)
    assert data["filter_custom_nb_usable"] == 3
    assert data["filter_custom_nb_subs"] == 4


def test_save_draft_edit_writes_usable_keys(client, db_session, nb_filter):
    client.post("/journal/add", data=_base_form())
    sid = _latest_session(db_session, nb_filter).id
    resp = client.post(f"/journal/edit/{sid}", data=_base_form(
        form_action="save_draft", filter_Ha_usable="1"))
    assert resp.get_json()["status"] == "ok"
    data = json.loads(_latest_session(db_session, nb_filter).custom_filter_data)
    assert data["filter_Ha_usable"] == 1


# =============================================================================
# project_detail: the plan is only written by a form that carries it
# =============================================================================

def _project(db, user, plan=None):
    p = Project(id="plan-p1", user_id=user.id, name="Plan P", target_object_name="M42",
                exposure_plan=plan)
    db.add(p)
    db.commit()
    return p


def _project_form(**extra):
    form = {"name": "Plan P", "target_object_id": "M42", "status": "In Progress",
            "goals": "g", "description_notes": "", "framing_notes": "",
            "processing_notes": ""}
    form.update(extra)
    return form


def test_plan_survives_a_save_from_the_other_project_form(client, db_session):
    user = _user(db_session)
    _project(db_session, user, plan='{"Ha": 600}')
    resp = client.post("/project/plan-p1", data=_project_form(
        goals="new goals", plan_target_Ha="1"))  # no marker: plan untouched
    assert resp.status_code == 302
    db_session.expire_all()
    p = db_session.get(Project, "plan-p1")
    assert p.goals == "new goals"
    assert p.exposure_plan == '{"Ha": 600}'


def test_plan_editor_save_updates_the_plan(client, db_session):
    user = _user(db_session)
    _project(db_session, user, plan='{"Ha": 600, "OIII": 300, "SII": 60}')
    client.post("/project/plan-p1", data=_project_form(
        exposure_plan_present="1", plan_target_Ha="1.5", plan_target_OIII="0",
        **{"plan_target_osc:L-Extreme": "2"}))
    db_session.expire_all()
    assert json.loads(db_session.get(Project, "plan-p1").exposure_plan) == {
        "Ha": 90, "SII": 60, "osc:lextreme": 120}


def test_add_project_from_journal_has_no_plan(client, db_session):
    client.post("/journal/add", data=_base_form(
        project_selection="new_project", new_project_name="Fresh"))
    db_session.expire_all()
    p = db_session.query(Project).filter_by(name="Fresh").one()
    assert p.exposure_plan is None


# =============================================================================
# Status maths
# =============================================================================

def _s(sid, day, **fields):
    base = dict(id=sid, user_id=fields.pop("user_id"), date_utc=day,
                number_of_subs_light=None, exposure_time_per_sub_sec=None,
                filter_used_session=None, custom_filter_data=None)
    for key in ("L", "R", "G", "B", "Ha", "OIII", "SII"):
        base[f"filter_{key}_subs"] = None
        base[f"filter_{key}_exposure_sec"] = None
    custom = fields.pop("custom", None)
    if custom is not None:
        base["custom_filter_data"] = json.dumps(custom)
    base.update(fields)
    return SimpleNamespace(**base)


@pytest.fixture
def status(db_session):
    user = DbUser(username="status_user")
    db_session.add(user)
    db_session.flush()
    db_session.add(UserCustomFilter(user_id=user.id, filter_key="custom_ha", filter_label="Ha"))
    db_session.add(UserCustomFilter(user_id=user.id, filter_key="custom_plan_only",
                                    filter_label="Plan Only"))
    db_session.commit()
    uid = user.id
    sessions = [
        # s1: everything sorted
        _s(1, date(2025, 1, 1), user_id=uid,
           filter_Ha_subs=10, filter_Ha_exposure_sec=300,
           filter_OIII_subs=10, filter_OIII_exposure_sec=300,
           filter_R_subs=20, filter_R_exposure_sec=120,
           custom={"filter_Ha_usable": 8, "filter_OIII_usable": 0, "filter_R_usable": 20}),
        # s2: Ha and the "Ha"-labelled custom filter, unsorted
        _s(2, date(2025, 2, 1), user_id=uid,
           filter_Ha_subs=6, filter_Ha_exposure_sec=600,
           custom={"filter_custom_ha_subs": 5, "filter_custom_ha_exposure_sec": 60}),
        # s3/s4: one OSC filter spelled two ways; s3 unsorted, s4 over-counted
        _s(3, date(2025, 3, 1), user_id=uid, number_of_subs_light=10,
           exposure_time_per_sub_sec=120, filter_used_session="L-Extreme"),
        _s(4, date(2025, 4, 1), user_id=uid, number_of_subs_light=5,
           exposure_time_per_sub_sec=180, filter_used_session="l extreme",
           custom={LIGHT_USABLE_KEY: 99}),
        # s5: an OSC filter called "Ha", sorted, with a negative stored value
        _s(5, date(2025, 5, 1), user_id=uid, number_of_subs_light=4,
           exposure_time_per_sub_sec=60, filter_used_session="Ha",
           custom={LIGHT_USABLE_KEY: -3}),
    ]
    plan = json.dumps({"Ha": 120, "OIII": 60, "R": 30, "SII": 60, "custom_plan_only": 10})
    # Newest first, as the journal tab passes them: the order must not matter.
    return _build_project_exposure_summary(list(reversed(sessions)), exposure_plan=plan,
                                           user_id=uid)


def _row(rows, key):
    return next(r for r in rows if r["key"] == key)


def test_status_groups_by_key_not_name(status):
    keys = [f["key"] for f in status["filters"]]
    assert keys[:3] == ["R", "Ha", "OIII"]
    assert {"custom_ha", "osc:ha", "osc:lextreme"} <= set(keys)
    assert _row(status["filters"], "Ha")["subs"] == 16          # no merge with custom/OSC "Ha"
    assert _row(status["filters"], "custom_ha")["name"] == "Ha"
    assert _row(status["filters"], "osc:ha")["name"] == "Ha"
    osc = _row(status["filters"], "osc:lextreme")
    assert osc["name"] == "L-Extreme"                           # earliest spelling
    assert osc["subs"] == 15
    assert osc["mixed_duration"] is True
    # Captured total is unchanged by usable counts: every taken sub counts.
    assert status["grand_total_sec"] == (3000 + 3600) + 3000 + 2400 + 300 + 1200 + 900 + 240


def test_status_per_filter(status):
    rows = status["status"]["filters"]
    ha = _row(rows, "Ha")
    assert ha["captured_min"] == 110.0
    assert ha["usable_min"] == 100.0        # 8*300 + 6*600 (s2 unsorted = all usable)
    assert ha["rejected_subs"] == 2
    assert ha["target_min"] == 120
    assert ha["remaining_min"] == 20.0
    assert ha["latest_exposure_sec"] == 600  # by session date, not order passed in
    assert ha["subs_needed"] == 2            # ceil(1200 / 600)
    oiii = _row(rows, "OIII")
    assert oiii["usable_min"] == 0.0 and oiii["rejected_subs"] == 10
    assert oiii["subs_needed"] == 12         # 3600 / 300
    r = _row(rows, "R")
    assert r["usable_min"] == 40.0 and r["remaining_min"] == 0.0
    assert r["subs_needed"] == 0 and r["progress_pct"] == 100.0
    sii = _row(rows, "SII")                  # planned, nothing taken
    assert sii["subs"] == 0 and sii["remaining_min"] == 60.0
    assert sii["subs_needed"] is None and sii["latest_exposure_sec"] is None
    assert _row(rows, "custom_plan_only")["name"] == "Plan Only"
    osc = _row(rows, "osc:lextreme")
    assert osc["usable_subs"] == 15          # s4's 99 clamped to its 5 subs
    assert osc["rejected_subs"] == 0
    assert osc["target_min"] is None and osc["subs_needed"] is None
    osc_ha = _row(rows, "osc:ha")
    assert osc_ha["usable_subs"] == 0 and osc_ha["rejected_subs"] == 4  # -3 clamped to 0


def test_status_totals(status):
    totals = status["status"]["totals"]
    assert status["status"]["has_plan"] is True
    assert totals["target_min"] == 280
    # capped: Ha 100 (of 120) + OIII 0 + R 30 (40 capped) + SII 0 + plan-only 0
    assert totals["usable_capped_min"] == 130.0
    assert totals["percent"] == pytest.approx(round(130 * 100 / 280, 1))
    assert totals["remaining_min"] == 20.0 + 60.0 + 0.0 + 60.0 + 10.0
    assert totals["captured_min"] == round(status["grand_total_sec"] / 60, 1)
    assert totals["rejected_subs"] == 2 + 10 + 4
    assert totals["unsorted_sessions"] == 2   # s2 and s3


def test_status_without_plan_or_sessions(db_session):
    out = _build_project_exposure_summary([])
    assert out["filters"] == [] and out["grand_total_sec"] == 0
    assert out["status"]["has_plan"] is False
    assert out["status"]["totals"]["percent"] is None
    assert out["status"]["totals"]["unsorted_sessions"] == 0


# =============================================================================
# YAML
# =============================================================================

def _yaml_source(db):
    user = DbUser(username="yaml_src")
    db.add(user)
    db.flush()
    p = Project(id="yaml-p1", user_id=user.id, name="YP", target_object_name="M42",
                exposure_plan='{"Ha": 600, "osc:lextreme": 120}')
    s = JournalSession(user_id=user.id, external_id="yaml-s1", date_utc=date(2025, 1, 1),
                       object_name="M42", filter_Ha_subs=10, filter_Ha_exposure_sec=300,
                       custom_filter_data=json.dumps({"filter_Ha_usable": 7,
                                                      LIGHT_USABLE_KEY: 0}))
    s.projects = [p]
    db.add_all([p, s])
    db.commit()
    return user


def test_yaml_round_trip_carries_plan_and_usable_keys(db_session):
    src = _yaml_source(db_session)
    _config, _rigs, journal = export_user_data(db_session, src)
    assert journal["projects"][0]["exposure_plan"] == '{"Ha": 600, "osc:lextreme": 120}'

    target = DbUser(username="yaml_dst")
    db_session.add(target)
    db_session.flush()
    _migrate_journal(db_session, target, journal)
    db_session.commit()
    p = db_session.query(Project).filter_by(user_id=target.id, name="YP").one()
    assert json.loads(p.exposure_plan) == {"Ha": 600, "osc:lextreme": 120}
    s = db_session.query(JournalSession).filter_by(user_id=target.id).one()
    assert json.loads(s.custom_filter_data) == {"filter_Ha_usable": 7, LIGHT_USABLE_KEY: 0}


def test_old_yaml_without_plan_imports_and_keeps_the_plan(db_session):
    src = _yaml_source(db_session)
    old_doc = {"projects": [{"project_id": "yaml-p1", "project_name": "YP",
                             "target_object_id": "M42", "status": "In Progress"}],
               "sessions": [{"session_id": "yaml-s1", "session_date": "2025-01-01",
                             "target_object_id": "M42", "filter_Ha_subs": 10}]}
    _migrate_journal(db_session, src, old_doc)
    db_session.commit()
    db_session.expire_all()
    assert db_session.get(Project, "yaml-p1").exposure_plan == '{"Ha": 600, "osc:lextreme": 120}'

    fresh = DbUser(username="yaml_old")
    db_session.add(fresh)
    db_session.flush()
    _migrate_journal(db_session, fresh, {"projects": [{"project_id": "old-p", "project_name": "Old"}],
                                         "sessions": []})
    db_session.commit()
    assert db_session.query(Project).filter_by(user_id=fresh.id).one().exposure_plan is None


# =============================================================================
# Audit follow-ups
# =============================================================================

@pytest.mark.parametrize("bad", ["inf", "-inf", "nan", "1e999", float("inf"), float("nan")])
def test_non_finite_numbers_are_invalid_not_a_crash(bad):
    assert parse_usable(bad) is None
    assert parse_exposure_plan({"Ha": bad, "OIII": 60}) == {"OIII": 60}
    assert plan_hours_to_minutes(bad) is None
    out = _build_project_exposure_summary([], exposure_plan={"Ha": bad})
    assert out["status"]["has_plan"] is False


def test_an_absurd_stored_target_is_dropped():
    assert parse_exposure_plan('{"Ha": 1e308, "OIII": 60}') == {"OIII": 60}


@pytest.mark.parametrize("bad", ["inf", "1e999", "nan"])
def test_session_save_with_a_non_finite_usable_count(client, db_session, bad):
    s = _saved_session(client, db_session, filter_Ha_subs="100", filter_Ha_usable=bad)
    assert "filter_Ha_usable" not in json.loads(s.custom_filter_data or "{}")


def _saved_session(client, db_session, **fields):
    data = {"session_date": "2026-03-01", "target_object_id": "M42",
            "filter_Ha_exposure_sec": "60"}
    data.update(fields)
    assert client.post("/journal/add", data=data).status_code == 302
    db_session.expire_all()
    return (db_session.query(JournalSession).filter_by(date_utc=date(2026, 3, 1))
            .order_by(JournalSession.id.desc()).first())


def test_usable_is_capped_at_the_subs_taken_on_add_and_edit(client, db_session):
    user = db_session.query(DbUser).filter_by(username="default").one()
    db_session.add(UserCustomFilter(user_id=user.id, filter_key="custom_nb", filter_label="NB"))
    db_session.commit()
    s = _saved_session(client, db_session, filter_Ha_subs="100", filter_Ha_usable="150",
                       number_of_subs_light="10", light_usable="11",
                       filter_custom_nb_subs="5", filter_custom_nb_usable="6",
                       filter_L_usable="7")     # no L subs known: nothing to cap at
    custom = json.loads(s.custom_filter_data)
    assert (custom["filter_Ha_usable"], custom["light_usable"],
            custom["filter_custom_nb_usable"], custom["filter_L_usable"]) == (100, 10, 5, 7)

    client.post(f"/journal/edit/{s.id}", data={
        "session_date": "2026-03-01", "target_object_id": "M42",
        "filter_Ha_subs": "40", "filter_Ha_exposure_sec": "60", "filter_Ha_usable": "60",
        "number_of_subs_light": "0", "light_usable": "3"})
    db_session.expire_all()
    custom = json.loads(db_session.get(JournalSession, s.id).custom_filter_data)
    assert custom["filter_Ha_usable"] == 40 and custom["light_usable"] == 0
    assert custom["filter_custom_nb_usable"] == 5       # not submitted: kept


@pytest.mark.parametrize("usable,percent", [(59999, 99.9), (60000, 100.0), (99999, 100.0)])
def test_total_percent_is_100_only_when_the_target_is_reached(usable, percent):
    s = SimpleNamespace(id=1, user_id=1, date_utc=date(2026, 1, 1), custom_filter_data=None,
                        filter_Ha_subs=usable, filter_Ha_exposure_sec=1)
    out = _build_project_exposure_summary([s], exposure_plan={"Ha": 1000})
    assert out["status"]["totals"]["percent"] == percent


@pytest.mark.parametrize("bad", ["abc", "-2", "inf", "1e400", "nan", "1,5", "200000", "0.001"])
def test_an_invalid_target_keeps_the_stored_one(bad):
    assert json.loads(exposure_plan_from_form('{"Ha": 60}', {"plan_target_Ha": bad})) == {"Ha": 60}


@pytest.mark.parametrize("cleared", ["", "  ", "0", "0.0"])
def test_only_empty_or_zero_removes_a_target(cleared):
    assert exposure_plan_from_form('{"Ha": 60}', {"plan_target_Ha": cleared}) == "{}"


# --- Targets added by colour-camera filter name ---

def test_a_target_added_by_name_keeps_the_typed_spelling():
    raw = exposure_plan_from_form(None, {"plan_new_name_0": " L-eXtreme ",
                                         "plan_new_hours_0": "2"})
    assert json.loads(raw) == {"osc:lextreme": 120, "_labels": {"osc:lextreme": "L-eXtreme"}}
    assert parse_exposure_plan(raw) == {"osc:lextreme": 120}
    status = _build_project_exposure_summary([], exposure_plan=raw)["status"]
    assert [(f["key"], f["name"]) for f in status["filters"]] == [("osc:lextreme", "L-eXtreme")]


@pytest.mark.parametrize("name", ["L-eXtreme", "Ha", "--", "Straße 2", "光害フィルター", "<b>x</b>"])
def test_a_typed_name_gets_the_key_its_sessions_get(name):
    raw = exposure_plan_from_form(None, {"plan_new_name_7": name, "plan_new_hours_7": "1"})
    s = SimpleNamespace(id=1, user_id=1, date_utc=date(2026, 1, 1), custom_filter_data=None,
                        number_of_subs_light=60, exposure_time_per_sub_sec=60,
                        filter_used_session=name.upper())
    filters = _build_project_exposure_summary([s], exposure_plan=raw)["status"]["filters"]
    assert len(filters) == 1 and filters[0]["remaining_min"] == 0
    assert filters[0]["name"] == name.upper()       # a real session's spelling wins


def test_a_typed_name_already_in_the_plan_changes_that_target():
    raw = '{"osc:lextreme": 60, "_labels": {"osc:lextreme": "L-Extreme"}}'
    form = {"plan_target_osc:lextreme": "1", "plan_new_name_0": "l extreme",
            "plan_new_hours_0": "3", "plan_new_name_1": "L.EXTREME", "plan_new_hours_1": ""}
    assert json.loads(exposure_plan_from_form(raw, form)) == {
        "osc:lextreme": 180, "_labels": {"osc:lextreme": "L-Extreme"}}


def test_a_label_goes_with_its_target_and_incomplete_rows_are_ignored():
    raw = '{"osc:x": 60, "_labels": {"osc:x": "X"}}'
    assert exposure_plan_from_form(raw, {"plan_target_osc:x": "0"}) == "{}"
    assert exposure_plan_from_form(None, {"plan_new_name_0": "X"}) is None
    assert exposure_plan_from_form(None, {"plan_new_name_0": " ", "plan_new_hours_0": "2"}) is None
    assert exposure_plan_from_form(None, {"plan_new_name_0": "X", "plan_new_hours_0": "inf"}) is None


def test_labels_survive_yaml_and_bad_ones_do_not():
    good = '{"_labels": {"osc:lextreme": "L-eXtreme"}, "osc:lextreme": 120}'
    assert normalize_exposure_plan_value(good) == good
    assert normalize_exposure_plan_value(
        {"Ha": 60, "osc:x": 5, "_labels": {"Ha": "Ha", "osc:x": "Y", "osc:gone": "gone"}}
    ) == '{"Ha": 60, "osc:x": 5}'
    for junk in ("text", ["osc:x"], {"osc:x": 5}, {"osc:x": None}, None):
        assert json.loads(normalize_exposure_plan_value({"osc:x": 5, "_labels": junk})) == {"osc:x": 5}


def test_yaml_import_of_a_non_finite_plan_does_not_crash():
    assert normalize_exposure_plan_value({"Ha": float("inf"), "R": 5}) == '{"R": 5}'
    assert normalize_exposure_plan_value('{"Ha": Infinity, "OIII": NaN, "L": 1e999}') == "{}"


def test_suggestions_are_this_users_filter_names_once_each(db_session):
    user, other = DbUser(username="me"), DbUser(username="someone")
    db_session.add_all([user, other])
    db_session.flush()
    for owner, day, name in ((user, 3, "l extreme"), (user, 1, "L-Extreme"), (user, 2, "  "),
                             (user, 2, None), (user, 4, "IDAS"), (other, 1, "Secret")):
        db_session.add(JournalSession(user_id=owner.id, date_utc=date(2026, 1, day),
                                      filter_used_session=name))
    db_session.commit()
    assert _osc_filter_suggestions(db_session, user.id) == [
        ("osc:idas", "IDAS"), ("osc:lextreme", "L-Extreme")]
