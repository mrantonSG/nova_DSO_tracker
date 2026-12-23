"""The first sync between two instances that both support exposure plans.

A plan set while one side was still on an older version was left out of every
payload, and the watermarks moved past its project. These tests drive the real
job phases (sync_job) against the real hub blueprint, each installation on its
own in-memory database, with an "older version" being a side that advertises
no features.
"""
import itertools
from datetime import timedelta


import pytest
from flask import Flask

import nova.sync_client as sync_client
import nova.sync_job as sync_job
from nova.blueprints.sync_api import sync_api_bp
from nova.models import Project, SyncState, SyncToken, SyncTombstone, UiPref
from nova.sync_engine import (
    KEY_CHANGED_AT, PLAN_ORDER, SYNC_FEATURES, Refusal, SyncRefused, export_changes,
    note_reconciled_features, plan_merge, reconciled_features, row_key, start_pairing,
)
from nova.sync_time import utc_now
from nova.sync_transport import hash_token, new_token
from tests.test_sync_engine import HUB_URL, Node, a_second_passes, add_project
from tests.test_sync_local_e2e import _FakeSession, _patch_sync_dirs, _TestSyncClient

HA, L, CLEARED = '{"Ha": 600}', '{"L": 120}', "{}"
_ids = itertools.count(5001)


def stale_tombstones(node):
    """Deletion records of this side for a record that exists on it."""
    alive = {(model.__tablename__, row_key(model, row))
             for model in PLAN_ORDER for row in node.rows(model)}
    return [(t.table_name, t.record_key) for t in node.rows(SyncTombstone)
            if (t.table_name, t.record_key) in alive
            or (t.table_name == "ui_prefs" and node.rows(UiPref))]


class World:
    """One hub and any number of clients, each with its own version switch."""

    def __init__(self, monkeypatch, tmp_path):
        self.mp = monkeypatch
        _patch_sync_dirs(monkeypatch, tmp_path)
        monkeypatch.setattr(sync_job, "backup_local", lambda db, user: "")
        monkeypatch.setattr(sync_job, "PLAN_STALE_RETRIES", 1)
        self.nodes = []
        self.hub = self._node("hub")
        monkeypatch.setattr("nova.blueprints.sync_api.get_db", lambda: self.hub.db)
        app = Flask("hub")
        app.register_blueprint(sync_api_bp)
        self.session = _FakeSession(app)
        monkeypatch.setattr(sync_job, "SyncClient",
                            lambda url, tok: _TestSyncClient(url, tok, session=self.session))
        self.hub_version("new")

    def _node(self, name):
        node = Node(name)
        self.nodes.append(node)
        # Ids of their own: the per-user folders of all nodes share one root.
        node.db.query(type(node.user)).update({"id": next(_ids)})
        node.commit()
        node.user = node.db.query(type(node.user)).one()
        return node

    def client(self):
        node = self._node(f"client{len(self.nodes)}")
        token = new_token()
        self.hub.db.add(SyncToken(user_id=self.hub.uid, token_hash=hash_token(token),
                                  label="t", created_at=utc_now()))
        self.hub.commit()
        start_pairing(node.db, node.user, server_url=HUB_URL, token=token, account="hub")
        node.db.query(SyncState).update({"last_sync_at": utc_now()})
        node.commit()
        return node

    def hub_version(self, version):
        self.mp.setattr("nova.blueprints.sync_api.SYNC_FEATURES",
                        SYNC_FEATURES if version == "new" else ())

    def client_version(self, version):
        self.mp.setattr(sync_client, "SYNC_FEATURES",
                        SYNC_FEATURES if version == "new" else ())
        self.mp.setattr(sync_client, "parse_features",
                        sync_job.parse_features if version == "new"
                        else (lambda raw: frozenset()))

    def later(self):
        """a_second_passes() everywhere, for the time of the last sync too (and
        the note that belongs to that sync)."""
        for node in self.nodes:
            node.commit()
            settled = reconciled_features(node.db, node.user)
            a_second_passes(node.db)
            state = node.state()
            if state is not None and state.last_sync_at is not None:
                state.last_sync_at -= timedelta(seconds=1)
                node.commit()
                if settled:
                    note_reconciled_features(node.db, node.user, settled)

    def plan(self, node, kind="sync"):
        """Phase 1. Returns the job as the summary page would read it."""
        self.later()            # what happens during the sync is later than all before
        job = sync_job._new_job(node.uid, kind)
        sync_job.save_job(node.uid, job)
        phase = sync_job._phase1_download if kind == "download" else sync_job._phase1_sync
        phase(node.db, node.user, job["start_token"])
        return sync_job.load_job(node.uid)

    def confirm(self, node, kind="sync"):
        token = sync_job.load_job(node.uid)["start_token"]
        phase = sync_job._phase2_download if kind == "download" else sync_job._phase2_sync
        phase(node.db, node.user, token)
        node.db.expire_all()
        self.hub.db.expire_all()
        job = sync_job.load_job(node.uid)
        assert job["phase"] == "done", job
        self.later()            # and what happens after it, later than what it wrote
        return job

    def run(self, node, kind="sync"):
        """Plan and, unless there was nothing to do, confirm. Returns the summary."""
        job = self.plan(node, kind)
        if job["phase"] == "awaiting_confirmation":
            self.confirm(node, kind)
        node.db.expire_all()
        self.hub.db.expire_all()
        for side in (node, self.hub):
            assert stale_tombstones(side) == [], side.name
        return job["summary"]


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path)
    yield w
    for node in w.nodes:
        node.close()


def _set(node, plan=None, **fields):
    project = node.one(Project, id="p1")
    if plan is not None:
        project.exposure_plan = plan
    for key, value in fields.items():
        setattr(project, key, value)
    node.commit()


def _plan(node, pid="p1"):
    return node.one(Project, id=pid).exposure_plan


def _counts(summary):
    return [summary[side][what] for side in ("up", "down")
            for what in ("created", "updated", "deleted")]


def _assert_settled(world, client):
    assert _counts(world.run(client)) == [0] * 6
    assert reconciled_features(client.db, client.user) == frozenset(SYNC_FEATURES)


def _plan_on_an_old_hub(world, plan=HA):
    """A client whose plan the 7.4.0 hub never got, both sides otherwise equal."""
    world.hub_version("old")
    client = world.client()
    add_project(client.db, client.uid, "p1", "P")
    _set(client, plan, goals="g")
    world.run(client)
    assert _plan(world.hub) is None
    return client


def _plan_on_the_hub_of_an_old_client(world, plan=HA):
    add_project(world.hub.db, world.hub.uid, "p1", "P")
    _set(world.hub, plan, goals="g")
    client = world.client()
    world.client_version("old")
    world.run(client)
    assert _plan(client) is None
    world.client_version("new")
    return client


# --- One side has the plan ----------------------------------------------------

LABELLED = '{"_labels": {"osc:lextreme": "L-eXtreme"}, "osc:lextreme": 120}'


@pytest.mark.parametrize("plan", [HA, CLEARED, LABELLED])
def test_hub_upgraded_after_the_plan_was_set(world, plan):
    client = _plan_on_an_old_hub(world, plan)
    world.hub_version("new")
    summary = world.run(client)
    assert _counts(summary) == [0, 1, 0, 0, 0, 0] and summary["conflicts"] == []
    assert _plan(world.hub) == plan and _plan(client) == plan
    _assert_settled(world, client)


@pytest.mark.parametrize("plan", [HA, CLEARED])
def test_client_upgraded_while_the_hub_has_a_plan(world, plan):
    client = _plan_on_the_hub_of_an_old_client(world, plan)
    summary = world.run(client)
    assert _counts(summary) == [0, 0, 0, 0, 1, 0] and summary["conflicts"] == []
    assert _plan(client) == plan and _plan(world.hub) == plan
    _assert_settled(world, client)


def test_a_newer_hub_edit_is_kept_and_still_gets_the_plan(world):
    """The hub's record wins, its missing plan is filled, and its edit arrives here."""
    client = _plan_on_an_old_hub(world)
    _set(world.hub, goals="edited on the hub")
    world.hub_version("new")
    world.run(client)
    for node in (world.hub, client):
        assert (_plan(node), node.one(Project, id="p1").goals) == (HA, "edited on the hub")
    _assert_settled(world, client)


def test_a_newer_local_edit_is_kept_and_still_gets_the_hubs_plan(world):
    client = _plan_on_the_hub_of_an_old_client(world)
    _set(client, goals="edited here")
    world.run(client)
    for node in (world.hub, client):
        assert (_plan(node), node.one(Project, id="p1").goals) == (HA, "edited here")
    _assert_settled(world, client)


def test_filling_a_plan_never_beats_an_edit_another_client_has_not_pushed(world):
    """The fill keeps the record's stamp: it is not a newer version of the record."""
    first = _plan_on_an_old_hub(world)
    second = world.client()
    world.run(second)
    _set(second, goals="offline edit")
    world.hub_version("new")
    world.run(first)
    summary = world.run(second)
    assert summary["conflicts"] == [] or summary["conflicts"][0]["kept"] == "local"
    assert world.hub.one(Project, id="p1").goals == "offline edit"
    assert _plan(world.hub) == HA and _plan(second) == HA


def test_a_project_deleted_on_the_hub_is_not_brought_back(world):
    client = _plan_on_an_old_hub(world)
    world.hub.db.delete(world.hub.one(Project, id="p1"))
    world.hub.commit()
    world.hub_version("new")
    world.run(client)
    assert world.hub.one(Project, id="p1") is None
    assert client.one(Project, id="p1") is None


def test_a_project_deleted_on_the_hub_after_the_summary_stays_deleted(world):
    client = _plan_on_an_old_hub(world)
    world.hub_version("new")
    world.plan(client)
    world.hub.db.delete(world.hub.one(Project, id="p1"))
    world.hub.commit()
    try:
        world.confirm(client)
    except SyncRefused:
        world.run(client)     # "more deletions than you confirmed": asked again
    assert world.hub.one(Project, id="p1") is None


# --- Both sides have one ------------------------------------------------------

@pytest.mark.parametrize("newer", ["server", "local"])
def test_different_plans_newest_wins_and_is_reported(world, newer):
    client = _plan_on_an_old_hub(world, HA)
    world.hub_version("new")
    world.later()
    _set(world.hub, L)
    if newer == "local":
        world.later()
        _set(client, HA, goals="g2")
    summary = world.run(client)
    assert [(c["table"], c["name"], c["kept"]) for c in summary["conflicts"]] == [
        ("projects", "P", newer)]
    want = L if newer == "server" else HA
    assert _plan(world.hub) == want and _plan(client) == want
    _assert_settled(world, client)


def test_a_plan_the_upgraded_client_could_not_see_is_not_replaced_silently(world):
    client = _plan_on_the_hub_of_an_old_client(world, HA)
    _set(client, L)
    summary = world.run(client)
    assert [c["kept"] for c in summary["conflicts"]] == ["local"]
    assert _plan(world.hub) == L and _plan(client) == L


# --- Several clients, failures, later downgrades ------------------------------

def test_two_clients_reconcile_independently(world):
    first = _plan_on_an_old_hub(world)
    second = world.client()
    world.run(second)
    add_project(second.db, second.uid, "p2", "Q")
    second.one(Project, id="p2").exposure_plan = L
    second.commit()
    world.run(second)
    world.run(first)
    world.hub_version("new")

    world.run(first)
    assert (_plan(world.hub), _plan(world.hub, "p2")) == (HA, None)
    assert reconciled_features(second.db, second.user) == frozenset()
    world.run(second)
    assert (_plan(world.hub), _plan(world.hub, "p2")) == (HA, L)
    assert (_plan(second), _plan(second, "p2")) == (HA, L)
    world.run(first)
    assert (_plan(first), _plan(first, "p2")) == (HA, L)
    for client in (first, second):
        _assert_settled(world, client)


def test_an_aborted_sync_is_retried(world):
    client = _plan_on_an_old_hub(world)
    world.hub_version("new")
    assert world.plan(client)["phase"] == "awaiting_confirmation"
    sync_job.clear_job(client.uid)       # what abort_job does here
    assert reconciled_features(client.db, client.user) == frozenset()
    assert _plan(world.hub) is None
    assert _counts(world.run(client)) == [0, 1, 0, 0, 0, 0]
    assert _plan(world.hub) == HA


@pytest.mark.parametrize("where", ["push_apply", "changes"])
def test_a_failed_sync_is_retried(world, monkeypatch, where):
    upgraded_hub = where == "push_apply"
    client = (_plan_on_an_old_hub if upgraded_hub
              else _plan_on_the_hub_of_an_old_client)(world)
    world.hub_version("new")
    world.plan(client)
    with monkeypatch.context() as broken:
        def fail(*a, **k):
            raise SyncRefused(Refusal("boom", {}))
        broken.setattr(_TestSyncClient, where, fail)
        with pytest.raises(SyncRefused):
            world.confirm(client)
    assert reconciled_features(client.db, client.user) == frozenset()
    world.run(client)
    assert _plan(world.hub) == HA and _plan(client) == HA
    _assert_settled(world, client)


def test_a_sync_by_an_older_version_in_between_reopens_the_reconcile(world):
    """The done note is tied to the sync that wrote it (rollback, restored database)."""
    client = _plan_on_an_old_hub(world)
    world.hub_version("new")
    world.run(client)
    world.client_version("old")
    monkey = world.mp
    with monkey.context() as m:
        m.setattr(sync_job, "note_reconciled_features", lambda *a, **k: None)
        _set(world.hub, L)
        world.run(client)              # the plan is left out, the cursor moves on
    world.client_version("new")
    assert _plan(client) == HA
    assert reconciled_features(client.db, client.user) == frozenset()
    summary = world.run(client)
    assert _plan(client) == L and _plan(world.hub) == L, summary


def test_a_settled_client_does_not_ask_again(world, monkeypatch):
    client = _plan_on_an_old_hub(world)
    world.hub_version("new")
    world.run(client)
    monkeypatch.setattr(_TestSyncClient, "snapshot_page",
                        lambda *a, **k: pytest.fail("asked for the hub's projects again"))
    _set(client, L)
    world.run(client)
    assert _plan(world.hub) == L


def test_a_plan_cleared_after_the_reconcile_still_travels(world):
    client = _plan_on_an_old_hub(world)
    world.hub_version("new")
    world.run(client)
    _set(client, CLEARED)
    world.run(client)
    assert _plan(world.hub) == CLEARED


def test_a_push_without_a_plan_gets_the_one_another_client_added(world):
    """Long after the reconcile: two clients edit one project, one of them its plan."""
    first, second = world.client(), world.client()
    add_project(first.db, first.uid, "p1", "P")
    first.commit()
    for client in (first, second, first):
        world.run(client)
    _set(first, HA)
    _set(second, goals="newer edit")
    world.run(first)
    world.run(second)
    assert _plan(world.hub) == HA and _plan(second) == HA
    assert world.hub.one(Project, id="p1").goals == "newer edit"
    world.run(first)
    assert first.one(Project, id="p1").goals == "newer edit"
    for client in (first, second):
        _assert_settled(world, client)


@pytest.mark.parametrize("side", ["server", "local"])
def test_a_plan_only_record_never_creates_a_project(world, side):
    """What a gap record looks like when its project was deleted meanwhile."""
    node = world.hub if side == "server" else world.client()
    payload = export_changes(node.db, node.user, 0, side="local")
    payload["records"] = {"projects": [{
        "id": "gone", KEY_CHANGED_AT: "2026-01-01T00:00:00", "exposure_plan": HA}]}
    plan = plan_merge(node.db, node.user, payload, side=side)
    assert plan.actions == [] and not plan.refused


def test_the_note_belongs_to_one_pairing(world):
    client = _plan_on_an_old_hub(world)
    world.hub_version("new")
    world.run(client)
    assert reconciled_features(client.db, client.user) == frozenset(SYNC_FEATURES)
    token = client.db.query(SyncState).one().token
    start_pairing(client.db, client.user, server_url=HUB_URL, token=token, account="hub")
    client.commit()
    assert reconciled_features(client.db, client.user) == frozenset()


# --- Download from server -----------------------------------------------------

@pytest.mark.parametrize("hub", ["old", "new"])
def test_a_download_keeps_a_plan_the_hub_does_not_have(world, hub):
    """hub=old: it cannot hold plans. hub=new: upgraded, not yet synced with."""
    client = _plan_on_an_old_hub(world)
    world.hub_version(hub)
    summary = world.run(client, "download")
    assert summary["unsynced_local_changes"] == 1
    assert _plan(client) == HA
    assert reconciled_features(client.db, client.user) == frozenset()

    world.hub_version("new")
    world.run(client)
    assert _plan(world.hub) == HA and _plan(client) == HA
    _assert_settled(world, client)


def test_a_download_takes_the_hubs_plan_and_settles(world):
    client = _plan_on_an_old_hub(world)
    world.hub_version("new")
    _set(world.hub, L)
    summary = world.run(client, "download")
    assert summary["unsynced_local_changes"] == 1      # HA was never on the hub
    assert _plan(client) == L
    _assert_settled(world, client)


def test_a_download_keeps_no_plan_for_a_project_the_hub_does_not_have(world):
    client = _plan_on_an_old_hub(world)
    add_project(world.hub.db, world.hub.uid, "other", "O")
    world.hub.db.delete(world.hub.one(Project, id="p1"))
    world.hub.commit()
    summary = world.run(client, "download")
    assert summary["unsynced_local_changes"] == 1
    assert [p.id for p in client.rows(Project)] == ["other"]


def test_a_settled_plan_is_not_counted_as_unsynced(world):
    client = _plan_on_an_old_hub(world)
    world.hub_version("new")
    world.run(client)
    world.run(client)
    assert world.plan(client, "download")["summary"]["unsynced_local_changes"] == 0


def test_an_upgrade_does_not_count_the_hubs_plan_as_unsynced(world):
    """The plans were compared before; the new version brings a feature without a column."""
    client = _plan_on_an_old_hub(world)
    world.hub_version("new")
    world.run(client)
    _assert_settled(world, client)
    note_reconciled_features(client.db, client.user, ["exposure_plan"])
    _set(world.hub, L)
    assert world.plan(client, "download")["summary"]["unsynced_local_changes"] == 0
