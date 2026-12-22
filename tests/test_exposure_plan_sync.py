"""projects.exposure_plan in instance sync: a feature-gated SYNC column.

It travels only between peers that both advertise the "exposure_plan" feature
(an older peer refuses a payload with a column it does not know), and an
incoming NULL never overwrites a plan (NULL = "never had one", "{}" = cleared).
"""
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from nova.models import DbUser, Project, SyncState
from nova.sync_client import SyncClient
from nova.sync_engine import (
    REFUSAL_UNKNOWN_COLUMN, SYNC_FEATURES, _validate_payload, apply_merge, column_class,
    export_changes, gate_payload, parse_features, plan_merge, record_pull_applied,
    record_push_accepted, record_to_payload, start_pairing, sync_columns, CommitReport,
)
from nova.sync_time import utc_now
from nova.sync_transport import FEATURES_HEADER, load_push_session
from tests.test_sync_api import CHANGES, HELLO, PUSH_PLAN, SNAPSHOT, Hub, _api, _mint
from tests.test_sync_engine import HUB_URL, Node, add_project

ALL = frozenset(SYNC_FEATURES)
NONE = frozenset()
PLAN = '{"Ha": 600}'


# =============================================================================
# Engine
# =============================================================================

@pytest.fixture
def pair():
    hub, local = Node("hub"), Node("local")
    start_pairing(local.db, local.user, server_url=HUB_URL, account="hub")
    local.commit()
    local.db.query(SyncState).filter_by(user_id=local.uid).update({"last_sync_at": utc_now()})
    local.commit()
    yield local, hub
    local.close()
    hub.close()


def _push(local, hub, features):
    rev = local.rev()
    payload = export_changes(local.db, local.user, local.state().local_pushed_rev or 0,
                             side="local")
    gate_payload(payload, features)
    plan = plan_merge(hub.db, hub.user, payload, side="server")
    assert not plan.refused, plan.refusals
    result = apply_merge(hub.db, plan, user=hub.user)
    hub.commit()
    record_push_accepted(local.db, local.user, rev, deferred=result.deferred,
                         commit=CommitReport())
    local.commit()


def _pull(local, hub, features):
    rev = local.rev()
    payload = export_changes(hub.db, hub.user, local.state().server_cursor or 0, side="server")
    gate_payload(payload, features)
    plan = plan_merge(local.db, local.user, payload, side="local")
    assert not plan.refused, plan.refusals
    result = apply_merge(local.db, plan, user=local.user)
    record_pull_applied(local.db, local.user, result, payload["rev"], rev)
    local.commit()


def _edit(node, **fields):
    project = node.one(Project, id="p1")
    for key, value in fields.items():
        setattr(project, key, value)
    node.commit()


def test_exposure_plan_is_a_classified_sync_column():
    assert "exposure_plan" in sync_columns(Project)
    assert column_class(Project, "exposure_plan") is not None


def test_parse_features():
    assert parse_features(["exposure_plan", "name_changes", "future_thing"]) == ALL
    assert parse_features("exposure_plan, name_changes, x") == ALL
    assert parse_features("") == NONE
    assert parse_features(None) == NONE


def test_gate_strips_only_without_the_feature(pair):
    local, _hub = pair
    add_project(local.db, local.uid, "p1", "P")
    _edit(local, exposure_plan=PLAN)
    record = record_to_payload(Project, local.one(Project, id="p1"))
    assert record["exposure_plan"] == PLAN
    kept = gate_payload({"records": {"projects": [dict(record)]}}, ALL)
    assert kept["records"]["projects"][0]["exposure_plan"] == PLAN
    stripped = gate_payload({"records": {"projects": [dict(record)]}}, NONE)
    assert "exposure_plan" not in stripped["records"]["projects"][0]
    assert stripped["records"]["projects"][0]["name"] == "P"


def test_an_older_peer_would_refuse_the_column_so_it_must_be_gated():
    """What an instance without the column does with it: unknown_column. This
    is why the column never leaves without the peer's feature."""
    payload = {"format": 1, "records": {"projects": [{"id": "p1", "brand_new_column": 1}]}}
    codes = [r.code for r in _validate_payload(payload, side="server")]
    assert REFUSAL_UNKNOWN_COLUMN in codes


def test_plan_travels_between_supporting_peers(pair):
    local, hub = pair
    add_project(local.db, local.uid, "p1", "P")
    _edit(local, exposure_plan=PLAN)
    _push(local, hub, ALL)
    assert hub.one(Project, id="p1").exposure_plan == PLAN

    _edit(hub, exposure_plan='{"Ha": 60}')
    _pull(local, hub, ALL)
    assert local.one(Project, id="p1").exposure_plan == '{"Ha": 60}'


def test_plan_never_reaches_or_leaves_a_peer_without_the_feature(pair):
    local, hub = pair
    add_project(local.db, local.uid, "p1", "P")
    _edit(local, exposure_plan=PLAN)
    _push(local, hub, NONE)
    arrived = hub.one(Project, id="p1")
    assert arrived is not None and arrived.exposure_plan is None

    # The hub edits other fields later; its record comes back without the column.
    _edit(hub, goals="hub goals")
    _pull(local, hub, NONE)
    project = local.one(Project, id="p1")
    assert project.goals == "hub goals"
    assert project.exposure_plan == PLAN


def test_a_newer_null_never_wipes_the_plan(pair):
    """A hub that never received the plan (it was older then) holds NULL. A
    newer edit there still sends NULL with the feature on: it is read as no
    news, and the local's plan stays."""
    local, hub = pair
    add_project(local.db, local.uid, "p1", "P")
    _edit(local, exposure_plan=PLAN)
    _push(local, hub, ALL)
    hub.db.execute(text("UPDATE projects SET exposure_plan = NULL WHERE id = 'p1'"))
    hub.commit()
    _edit(hub, goals="edited after the upgrade")
    _pull(local, hub, ALL)
    project = local.one(Project, id="p1")
    assert project.goals == "edited after the upgrade"
    assert project.exposure_plan == PLAN


def test_a_cleared_plan_travels_as_an_empty_object(pair):
    local, hub = pair
    add_project(local.db, local.uid, "p1", "P")
    _edit(local, exposure_plan=PLAN)
    _push(local, hub, ALL)
    _edit(hub, exposure_plan="{}")
    _pull(local, hub, ALL)
    assert local.one(Project, id="p1").exposure_plan == "{}"


# =============================================================================
# Hub API
# =============================================================================

@pytest.fixture
def api_hub(su_client_logged_in, db_session):
    user = db_session.query(DbUser).filter_by(username="default").one()
    return Hub(su_client_logged_in, db_session, user, _mint(db_session, user.id))


def _hub_project(hub):
    hub.db.add(Project(id="api-p1", user_id=hub.uid, name="API P", status="In Progress",
                       exposure_plan=PLAN))
    hub.db.commit()


def _projects(payload):
    return {r["id"]: r for r in payload["records"].get("projects", [])}


FEATURE_ON = {FEATURES_HEADER: "exposure_plan"}


def test_hello_advertises_the_feature(api_hub):
    body = _api(api_hub, HELLO, token=api_hub.token).get_json()
    assert body["features"] == list(SYNC_FEATURES)


def test_changes_sends_the_plan_only_to_a_client_with_the_feature(api_hub):
    _hub_project(api_hub)
    old = _api(api_hub, CHANGES, token=api_hub.token, body={"since_rev": 0}).get_json()
    assert "exposure_plan" not in _projects(old["payload"])["api-p1"]
    new = _api(api_hub, CHANGES, token=api_hub.token, body={"since_rev": 0},
               headers=FEATURE_ON).get_json()
    assert _projects(new["payload"])["api-p1"]["exposure_plan"] == PLAN


def test_snapshot_sends_the_plan_only_to_a_client_with_the_feature(api_hub):
    _hub_project(api_hub)
    body = {"table": "projects", "after_id": 0}
    old = _api(api_hub, SNAPSHOT, token=api_hub.token, body=body).get_json()
    new = _api(api_hub, SNAPSHOT, token=api_hub.token, body=body, headers=FEATURE_ON).get_json()
    assert "exposure_plan" not in {r["id"]: r for r in old["records"]}["api-p1"]
    assert {r["id"]: r for r in new["records"]}["api-p1"]["exposure_plan"] == PLAN


def _push_body():
    record = {"id": "api-p2", "name": "Pushed", "status": "In Progress",
              "exposure_plan": PLAN, "sync_changed_at": "2026-01-02T00:00:00.000000"}
    return {"payload": {"format": 1, "account": "default", "instance": "x", "side": "local",
                        "rev": 1, "snapshot": False, "records": {"projects": [record]},
                        "tombstones": []},
            "clock_offset_seconds": 0.0}


def test_push_accepts_the_plan_only_from_a_client_with_the_feature(api_hub, monkeypatch):
    seen = []
    import nova.blueprints.sync_api as sync_api
    real = sync_api.plan_merge

    def spy(db, user, payload, **kw):
        seen.append(json.loads(json.dumps(payload)))
        return real(db, user, payload, **kw)

    monkeypatch.setattr(sync_api, "plan_merge", spy)
    _api(api_hub, PUSH_PLAN, token=api_hub.token, body=_push_body())
    assert "exposure_plan" not in seen[-1]["records"]["projects"][0]
    _api(api_hub, PUSH_PLAN, token=api_hub.token, body=_push_body(), headers=FEATURE_ON)
    assert seen[-1]["records"]["projects"][0]["exposure_plan"] == PLAN
    session = load_push_session(api_hub.uid)
    if session is not None:  # the stored payload is the gated one
        assert session["payload"]["records"]["projects"][0]["exposure_plan"] == PLAN


# =============================================================================
# Client
# =============================================================================

class _Resp:
    def __init__(self, body):
        self.status_code = 200
        self._body = body
        self.headers = {}

    def json(self):
        return self._body


class _Session:
    def __init__(self, hub_features):
        self.hub_features = hub_features
        self.sent = []

    def post(self, url, **kw):
        self.sent.append((url, kw))
        if url.endswith("/hello"):
            body = {"protocol": 1, "server_time": "2026-12-20T00:00:00"}
            if self.hub_features is not None:
                body["features"] = self.hub_features
            return _Resp(body)
        if url.endswith("/changes"):
            return _Resp({"protocol": 1, "payload": {
                "records": {"projects": [{"id": "p", "exposure_plan": PLAN}]}}})
        return _Resp({"protocol": 1})


def _payload():
    return {"records": {"projects": [{"id": "p", "name": "P", "exposure_plan": PLAN}]}}


def test_client_advertises_its_features_on_every_request():
    session = _Session(["exposure_plan"])
    SyncClient("https://hub.invalid", "tok", session=session).hello()
    assert session.sent[0][1]["headers"][FEATURES_HEADER] == "exposure_plan,name_changes"


@pytest.mark.parametrize("hub_features,expected", [
    (None, False), ([], False), (["exposure_plan"], True)])
def test_client_sends_and_accepts_the_plan_only_with_a_supporting_hub(hub_features, expected):
    session = _Session(hub_features)
    client = SyncClient("https://hub.invalid", "tok", session=session)
    client.hello()
    payload = _payload()
    client.push_plan(payload, 0.0)
    sent = session.sent[-1][1]["json"]["payload"]["records"]["projects"][0]
    assert ("exposure_plan" in sent) is expected
    assert ("exposure_plan" in payload["records"]["projects"][0]) is expected  # in place
    pulled = client.changes(0)["records"]["projects"][0]
    assert ("exposure_plan" in pulled) is expected


def test_a_client_that_never_said_hello_sends_no_plan():
    session = _Session(["exposure_plan"])
    client = SyncClient("https://hub.invalid", "tok", session=session)
    client.push_plan(_payload(), 0.0)
    assert "exposure_plan" not in session.sent[-1][1]["json"]["payload"]["records"]["projects"][0]


# =============================================================================
# sync_job: the hub's features cross from phase 1 to phase 2
# =============================================================================

class _StopAfterClient(Exception):
    pass


@pytest.mark.parametrize("summary_features,expected", [
    (["exposure_plan", "name_changes"], ALL),     # what phase 1 writes after a hello with the feature
    ([], NONE),                   # hello without the feature (older hub)
    (None, NONE),                 # a summary from before this change: no key at all
])
def test_phase2_sync_restores_hub_features_from_the_summary(monkeypatch, summary_features,
                                                             expected):
    import nova.sync_job as sync_job

    summary = {"counter_rev": 7}
    if summary_features is not None:
        summary["hub_features"] = summary_features
    session = _Session(["exposure_plan"])   # the hub itself is never asked again
    client = SyncClient("https://hub.invalid", "tok", session=session)

    monkeypatch.setattr(sync_job, "_touch", lambda *a, **k: {"summary": summary})
    monkeypatch.setattr(sync_job, "counter_rev", lambda db, uid: 7)
    monkeypatch.setattr(sync_job, "backup_local", lambda db, user: None)
    monkeypatch.setattr(sync_job, "_client_for", lambda db, user: client)

    def stop(db, uid):  # the first call after the carry-over: stop there
        raise _StopAfterClient

    monkeypatch.setattr(sync_job, "_state_cursor", stop)

    with pytest.raises(_StopAfterClient):
        sync_job._phase2_sync(None, SimpleNamespace(id=1), "token")

    assert client.peer_features == expected
    assert not any(url.endswith("/hello") for url, _kw in session.sent)
    # And the gate follows it: the plan goes out only with the feature.
    payload = _payload()
    client.push_plan(payload, 0.0)
    sent = session.sent[-1][1]["json"]["payload"]["records"]["projects"][0]
    assert ("exposure_plan" in sent) is (expected == ALL)


def test_phase1_summary_value_round_trips_through_parse_features():
    """Phase 1 stores sorted(client.peer_features); phase 2 parses it back."""
    stored = json.loads(json.dumps(sorted(ALL)))
    assert parse_features(stored) == ALL
    assert parse_features(json.loads(json.dumps(sorted(NONE)))) == NONE
