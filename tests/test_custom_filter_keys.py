"""Custom filters whose label has no a-z or 0-9 (e.g. Chinese or Japanese)."""
import json
from datetime import date

import pytest

from nova.helpers import custom_filter_key, normalize_plan_key, parse_exposure_plan
from nova.models import DbUser, JournalSession, Project, UserCustomFilter
from tests.test_exposure_plan_reconcile import _assert_settled, world  # noqa: F401  (fixture)
from tests.test_import_uids import _export, _post_file
from tests.test_sync_engine import add_filter, add_project, add_session

NARROW, WIDE = "窄带", "ワイド"


def _add(client, label):
    return client.post("/api/journal/custom-filters", json={"label": label})


def test_each_label_has_a_key_of_its_own_and_always_the_same():
    # Written out: another computer, or a later version, must make the same keys.
    assert custom_filter_key(NARROW) == "custom_xab7045cd02883238"
    assert custom_filter_key(WIDE) == "custom_x2084122e0b64ac69"
    assert custom_filter_key("ﾜｲﾄﾞ") == custom_filter_key(WIDE)       # half-width typing
    for label in (NARROW, WIDE, "滤" * 64, "Фильтр", "★"):
        assert normalize_plan_key(custom_filter_key(label)) == custom_filter_key(label)


@pytest.mark.parametrize("label,key", [
    ("NB II", "custom_nb_ii"), ("Ha 7nm", "custom_ha_7nm"), ("L-eXtreme", "custom_l_extreme"),
    ("Ha 窄带", "custom_ha"), ("X" * 64, "custom_" + "x" * 40),
])
def test_other_labels_keep_the_key_they_always_had(label, key):
    assert custom_filter_key(label) == key


def test_two_filters_side_by_side_and_one_refused_twice(client):
    first, second = _add(client, NARROW), _add(client, WIDE)
    assert (first.status_code, second.status_code) == (201, 201)
    assert first.get_json()["key"] != second.get_json()["key"]
    assert _add(client, NARROW).status_code == 409


def test_the_old_shared_key_stays_as_it_is(client, db_session):
    user = db_session.query(DbUser).filter_by(username="default").one()
    db_session.add(UserCustomFilter(user_id=user.id, filter_key="custom_", filter_label=NARROW))
    db_session.commit()
    assert _add(client, NARROW).status_code == 409          # already here, under the old key
    assert _add(client, WIDE).status_code == 201
    rows = {f.filter_label: f.filter_key for f in db_session.query(UserCustomFilter)}
    assert rows == {NARROW: "custom_", WIDE: custom_filter_key(WIDE)}
    assert parse_exposure_plan({"custom_": 60}) == {"custom_": 60}


def test_sync_keeps_filters_sessions_and_plans_apart(world):
    """The same label on two computers is one filter; an old "custom_" is another."""
    client, key, wide = world.client(), custom_filter_key(NARROW), custom_filter_key(WIDE)
    data = json.dumps({"filter__subs": 1, f"filter_{key}_subs": 10, f"filter_{key}_exposure_sec": 300,
                       "filter_custom__subs": 5, "filter_custom__exposure_sec": 60})
    plan = json.dumps({key: 600, wide: 60, "custom_": 120})
    add_filter(world.hub.db, world.hub.uid, "custom_", "旧")
    for node, label in ((client, WIDE), (client, NARROW), (world.hub, NARROW)):
        add_filter(node.db, node.uid, custom_filter_key(label), label)
    add_session(client.db, client.uid, "s1", custom_filter_data=data)
    add_project(client.db, client.uid, "p1", "P").exposure_plan = plan
    client.commit()
    world.run(client)
    _assert_settled(world, client)
    for node in (client, world.hub):
        assert {f.filter_key: f.filter_label for f in node.rows(UserCustomFilter)} == {
            "custom_": "旧", key: NARROW, wide: WIDE}
        assert json.loads(node.one(JournalSession, external_id="s1").custom_filter_data) == json.loads(data)
        assert json.loads(node.one(Project, id="p1").exposure_plan) == json.loads(plan)


def test_yaml_export_and_import_keep_the_keys(client, db_session, tmp_path):
    key = _add(client, NARROW).get_json()["key"]
    user = db_session.query(DbUser).filter_by(username="default").one()
    data = json.dumps({f"filter_{key}_subs": 10, "filter_custom__subs": 5})
    db_session.add_all([
        UserCustomFilter(user_id=user.id, filter_key="custom_", filter_label="旧"),
        Project(id="p1", user_id=user.id, name="P", exposure_plan=json.dumps({key: 600, "custom_": 60})),
        JournalSession(user_id=user.id, external_id="s1", date_utc=date(2026, 1, 2), project_id="p1",
                       custom_filter_data=data)])
    db_session.commit()
    _cfg, _rigs, journal = _export(tmp_path)
    for _ in range(2):          # a second import adds nothing
        assert _post_file(client, "/import_journal", journal).status_code == 302
        db_session.expire_all()
        assert {f.filter_key: f.filter_label for f in db_session.query(UserCustomFilter)} == {
            key: NARROW, "custom_": "旧"}
        assert json.loads(db_session.query(JournalSession).one().custom_filter_data) == json.loads(data)
        assert parse_exposure_plan(db_session.query(Project).one().exposure_plan) == {key: 600, "custom_": 60}
