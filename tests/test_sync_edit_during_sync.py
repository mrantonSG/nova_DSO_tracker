"""Local changes made while a sync is running.

A sync reads what it will push at its very start and writes the pulled records
at its end, with file transfers in between. Whatever changes here meanwhile is
not in the push, so it must still count as unsent when the sync is over. The
real job phases run against the real hub blueprint (World); the change is made
from inside a hub request, where a user's change would land.
"""
import pytest
from sqlalchemy import text

import nova.sync_engine as sync_engine
import nova.sync_job as sync_job
from nova.models import AstroObject, Project, SavedFraming, SyncState
from nova.sync_engine import SyncRefused, export_changes
from nova.sync_tracking import mark_account, next_rev
from tests.test_exposure_plan_reconcile import (  # noqa: F401  (world: fixture)
    CLEARED, HA, L, _assert_settled, _counts, _plan, _plan_on_an_old_hub, _set, world,
)
from tests.test_sync_engine import add_framing, add_object, add_project
from tests.test_sync_local_e2e import _TestSyncClient


def _pair(world):
    """A client in sync with the hub: projects p1 "P" and p2 "Q"."""
    client = world.client()
    add_project(client.db, client.uid, "p1", "P")
    add_project(client.db, client.uid, "p2", "Q")
    client.commit()
    world.run(client)
    _assert_settled(world, client)
    return client


def _hub_set(world, pid, **fields):
    project = world.hub.one(Project, id=pid)
    for key, value in fields.items():
        setattr(project, key, value)
    world.hub.commit()


def _goals(node, pid="p1"):
    node.db.expire_all()
    project = node.one(Project, id=pid)
    return project.goals if project is not None else None


def _to_push(client):
    """{table: [name or id]} the next push will carry, tombstones included."""
    payload = export_changes(client.db, client.user, client.state().local_pushed_rev,
                             side="local")
    out = {t: sorted(r.get("name") or r.get("object_name") for r in rows)
           for t, rows in payload["records"].items()}
    if payload["tombstones"]:
        out["deleted"] = sorted(t["key"] for t in payload["tombstones"])
    return out


# Where the change lands: while the summary is prepared (after the export), or
# after Apply (the push has just been taken, the pull not yet written).
PLANNING, APPLYING, PULLING = "planning", "applying", "pulling"
STAGES = [PLANNING, APPLYING, PULLING]


def _sync_with(world, client, stage, change):
    """One whole sync with `change()` made at `stage`. Returns its summary, or
    None when the sync refused to finish ("changed meanwhile, sync again")."""
    method = {PLANNING: "push_plan", APPLYING: "push_apply", PULLING: "changes"}[stage]
    real = getattr(_TestSyncClient, method)
    done = []

    def hooked(self, *args, **kwargs):
        out = real(self, *args, **kwargs)
        if not done:
            done.append(True)
            change()
        return out

    try:
        if stage == PLANNING:
            with world.mp.context() as m:
                m.setattr(_TestSyncClient, method, hooked)
                job = world.plan(client)
            if job["phase"] == "awaiting_confirmation":
                world.confirm(client)
        else:
            job = world.plan(client)
            assert job["phase"] == "awaiting_confirmation"
            with world.mp.context() as m:
                m.setattr(_TestSyncClient, method, hooked)
                world.confirm(client)
        summary = job["summary"]
    except SyncRefused as exc:
        assert exc.refusal.code == "plan_stale"
        client.db.rollback()
        summary = None
    assert done
    client.db.expire_all()
    world.hub.db.expire_all()
    return summary


# --- The change is not in the pull ---------------------------------------------

@pytest.mark.parametrize("stage", STAGES)
def test_an_edit_during_a_sync_with_a_pull_is_sent_next(world, stage):
    client = _pair(world)
    _hub_set(world, "p2", goals="from the hub")
    assert _sync_with(world, client, stage, lambda: _set(client, goals="typed meanwhile"))
    assert _goals(client, "p2") == "from the hub"

    # Only the edit is waiting: what was pulled does not go back.
    assert _to_push(client) == {"projects": ["P"]}
    summary = world.run(client)
    assert _counts(summary) == [0, 1, 0, 0, 0, 0] and summary["conflicts"] == []
    assert _goals(world.hub) == _goals(client) == "typed meanwhile"
    _assert_settled(world, client)


@pytest.mark.parametrize("stage", STAGES)
def test_an_edit_of_a_record_this_sync_pushes_is_sent_next(world, stage):
    client = _pair(world)
    _hub_set(world, "p2", goals="from the hub")
    _set(client, goals="first")
    assert _sync_with(world, client, stage, lambda: _set(client, goals="second"))
    assert _to_push(client) == {"projects": ["P"]}
    assert world.run(client)["conflicts"] == []
    assert _goals(world.hub) == "second"
    _assert_settled(world, client)


@pytest.mark.parametrize("stage", STAGES)
def test_a_record_created_during_a_sync_is_sent_next(world, stage):
    client = _pair(world)
    _hub_set(world, "p2", goals="from the hub")

    def create():
        add_project(client.db, client.uid, "p3", "New")
        client.commit()
    assert _sync_with(world, client, stage, create)
    assert _to_push(client) == {"projects": ["New"]}
    assert _counts(world.run(client)) == [1, 0, 0, 0, 0, 0]
    assert world.hub.one(Project, id="p3") is not None
    _assert_settled(world, client)


@pytest.mark.parametrize("stage", STAGES)
def test_a_deletion_during_a_sync_is_sent_next(world, stage):
    client = _pair(world)
    _hub_set(world, "p2", goals="from the hub")

    def delete():
        client.db.delete(client.one(Project, id="p1"))
        client.commit()
    assert _sync_with(world, client, stage, delete)
    assert _to_push(client) == {"deleted": ["p1"]}
    assert _counts(world.run(client)) == [0, 0, 1, 0, 0, 0]
    assert world.hub.one(Project, id="p1") is None
    assert client.one(Project, id="p1") is None
    _assert_settled(world, client)


def test_a_sync_with_nothing_to_pull_leaves_the_edit_unsent(world):
    client = _pair(world)
    _set(client, goals="first")
    assert _sync_with(world, client, APPLYING, lambda: _set(client, goals="second"))
    assert _to_push(client) == {"projects": ["P"]}


def test_a_sync_without_local_changes_does_not_push_afterwards(world):
    client = _pair(world)
    _hub_set(world, "p2", goals="from the hub")
    world.run(client)
    assert _to_push(client) == {}


# --- The preview ----------------------------------------------------------------

def test_an_edit_while_the_preview_is_open_refuses_the_apply(world):
    client = _pair(world)
    _hub_set(world, "p2", goals="from the hub")
    world.plan(client)
    _set(client, goals="typed at the preview")
    with pytest.raises(SyncRefused) as refused:
        world.confirm(client)
    assert refused.value.refusal.code == "plan_stale"
    assert _goals(client, "p2") != "from the hub"
    summary = world.run(client)
    assert _counts(summary) == [0, 1, 0, 0, 1, 0]
    assert _goals(world.hub) == "typed at the preview"
    _assert_settled(world, client)


# --- The change meets the pull ---------------------------------------------------

@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("newer", ["local", "server"])
def test_the_same_record_edited_here_and_pulled_is_reported(world, stage, newer):
    client = _pair(world)
    _hub_set(world, "p1", goals="from the hub")
    if newer == "server":       # the hub's edit carries the later stamp
        world.hub.db.execute(text("UPDATE projects SET sync_changed_at = "
                                  "datetime(sync_changed_at, '+60 seconds') WHERE id = 'p1'"))
        world.hub.commit()
    summary = _sync_with(world, client, stage, lambda: _set(client, goals="typed meanwhile"))
    assert summary is None                              # refused, nothing overwritten
    assert _goals(client) == "typed meanwhile"
    assert _goals(world.hub) == "from the hub"

    summary = world.run(client)
    assert [(c["name"], c["kept"]) for c in summary["conflicts"]] == [("P", newer)]
    want = "typed meanwhile" if newer == "local" else "from the hub"
    assert _goals(client) == _goals(world.hub) == want
    _assert_settled(world, client)


@pytest.mark.parametrize("stage", STAGES)
def test_a_record_deleted_here_is_not_brought_back_by_the_pull(world, stage):
    client = _pair(world)
    _hub_set(world, "p1", goals="from the hub")

    def delete():
        client.db.delete(client.one(Project, id="p1"))
        client.commit()
    assert _sync_with(world, client, stage, delete) is None
    assert client.one(Project, id="p1") is None
    world.run(client)
    assert world.hub.one(Project, id="p1") is None and client.one(Project, id="p1") is None
    _assert_settled(world, client)


@pytest.mark.parametrize("stage", STAGES)
def test_a_record_edited_here_survives_the_hubs_older_deletion(world, stage):
    client = _pair(world)
    world.hub.db.delete(world.hub.one(Project, id="p1"))
    world.hub.commit()
    assert _sync_with(world, client, stage,
                      lambda: _set(client, goals="typed meanwhile")) is None
    assert _goals(client) == "typed meanwhile"
    world.run(client)
    assert _goals(client) == _goals(world.hub) == "typed meanwhile"
    _assert_settled(world, client)


# --- The last moment: between the plan's reads and the write ----------------------

def _raw_edit(node, goals):
    """An edit from another connection: this session's loaded rows don't see it."""
    rev = next_rev(node.db.connection(), node.uid)
    node.db.execute(text("UPDATE projects SET goals = :g, sync_rev = :r, sync_changed_at = "
                         "datetime('now', '+5 seconds') WHERE id = 'p1' AND user_id = :u"),
                    {"g": goals, "r": rev, "u": node.uid})


@pytest.mark.parametrize("where", ["_plan_files", "_fingerprint"])
@pytest.mark.parametrize("side", ["local", "server"])
def test_an_edit_between_the_plan_and_its_write_is_never_overwritten(world, side, where):
    """`where`: the edit lands while the plan is built, or right after its last check."""
    client = _pair(world)
    node, other = (client, world.hub) if side == "local" else (world.hub, client)
    since = other.rev()
    _set(other, goals="incoming")
    payload = export_changes(other.db, other.user, since,
                             side="server" if side == "local" else "local")
    real, fired = getattr(sync_engine, where), []

    def hooked(*args, **kwargs):
        out = real(*args, **kwargs)
        if not fired:
            fired.append(True)
            _raw_edit(node, "typed meanwhile")
        return out

    if where == "_plan_files":
        with world.mp.context() as m:
            m.setattr(sync_engine, where, hooked)
            plan = sync_engine.plan_merge(node.db, node.user, payload, side=side)
        node.db.commit()
        apply = lambda: sync_engine.apply_merge(node.db, plan, user=node.user)
    else:
        plan = sync_engine.plan_merge(node.db, node.user, payload, side=side)

        def apply():
            with world.mp.context() as m:
                m.setattr(sync_engine, where, hooked)
                sync_engine.apply_merge(node.db, plan, user=node.user)
    with pytest.raises(SyncRefused) as refused:
        apply()
    assert fired and refused.value.refusal.code == "plan_stale"


# --- Pushed, but not taken ---------------------------------------------------------

def test_a_record_the_hub_deferred_is_offered_again_after_a_pull(world):
    """The hub could not place it, and the same sync pulled something."""
    client = _pair(world)
    add_object(world.hub.db, world.hub.uid, "Veil")
    other = add_object(world.hub.db, world.hub.uid, "Pelican").record_uid
    add_framing(world.hub.db, world.hub.uid, "Veil", object_record_uid=other, ra=1.0)
    world.hub.commit()
    add_object(client.db, client.uid, "Veil")
    uid = client.one(AstroObject, object_name="Veil").record_uid
    add_framing(client.db, client.uid, "Veil", object_record_uid=uid, ra=2.0)
    client.commit()
    payload = export_changes(client.db, client.user, client.state().local_pushed_rev, side="local")
    before = client.state().local_pushed_rev
    rev = client.rev()
    plan = sync_engine.plan_merge(world.hub.db, world.hub.user, payload, side="server")
    result = sync_engine.apply_merge(world.hub.db, plan, user=world.hub.user)
    world.hub.commit()
    assert result.deferred == [("saved_framings", uid)]
    sync_engine.record_push_accepted(client.db, client.user, rev, deferred=result.deferred)

    _hub_set(world, "p2", goals="from the hub")
    pulled = export_changes(world.hub.db, world.hub.user, client.state().server_cursor,
                            side="server", exclude_revs=result.push_revs)
    pulled["records"] = {"projects": pulled["records"]["projects"]}
    pulled["tombstones"] = []
    plan = sync_engine.plan_merge(client.db, client.user, pulled, side="local")
    applied = sync_engine.apply_merge(client.db, plan, user=client.user)
    sync_engine.record_pull_applied(client.db, client.user, applied, pulled["rev"],
                                    before)
    client.commit()
    assert client.state().local_pushed_rev > before
    assert _to_push(client) == {"astro_objects": ["Veil"], "saved_framings": ["Veil"]}


# --- Download from server ------------------------------------------------------------

@pytest.mark.parametrize("when", ["preview", "files"])
def test_an_edit_during_a_download_stops_it(world, when):
    client = _pair(world)
    world.plan(client, "download")
    if when == "preview":
        _set(client, goals="typed meanwhile")
    else:
        world.mp.setattr(sync_job, "_fetch_files",
                         lambda *a, **k: _set(client, goals="typed meanwhile"))
    with pytest.raises(SyncRefused) as refused:
        world.confirm(client, "download")
    assert refused.value.refusal.code == "plan_stale"
    client.db.rollback()
    assert _goals(client) == "typed meanwhile"
    assert _to_push(client) == {"projects": ["P"]}
    assert world.plan(client, "download")["summary"]["unsynced_local_changes"] == 1


def test_an_edit_the_download_summary_did_not_count_stops_it(world, monkeypatch):
    """Made right after the unsynced changes were counted."""
    client = _pair(world)
    real = sync_job._unsynced_local_count

    def counted(*args, **kwargs):
        out = real(*args, **kwargs)
        _set(client, goals="typed meanwhile")
        return out
    with monkeypatch.context() as m:
        m.setattr(sync_job, "_unsynced_local_count", counted)
        assert world.plan(client, "download")["summary"]["unsynced_local_changes"] == 0
    with pytest.raises(SyncRefused):
        world.confirm(client, "download")
    client.db.rollback()
    assert _goals(client) == "typed meanwhile"


def test_an_edit_at_the_downloads_last_check_is_not_wiped(world):
    client = _pair(world)
    plan = sync_engine.plan_download(client.db, client.user,
                                     sync_engine.export_snapshot(world.hub.db, world.hub.user))
    real = sync_engine._fingerprint

    def hooked(*args, **kwargs):
        out = real(*args, **kwargs)
        _raw_edit(client, "typed meanwhile")
        return out
    with world.mp.context() as m:
        m.setattr(sync_engine, "_fingerprint", hooked)
        with pytest.raises(SyncRefused) as refused:
            sync_engine.apply_download(client.db, plan, user=client.user)
    assert refused.value.refusal.code == "plan_stale"


def test_an_edit_after_the_downloads_apply_is_sent_next(world, monkeypatch):
    client = _pair(world)
    real = sync_job.move_replaced_files

    def moved(*args, **kwargs):
        _set(client, goals="typed meanwhile")
        return real(*args, **kwargs)
    monkeypatch.setattr(sync_job, "move_replaced_files", moved)
    world.run(client, "download")
    assert _to_push(client) == {"projects": ["P"]}
    world.run(client)
    assert _goals(world.hub) == "typed meanwhile"


def test_an_edit_between_the_downloads_check_and_its_plan_stops_it(world):
    client = _pair(world)
    world.plan(client, "download")
    real = sync_job._load_artifact

    def loaded(*args, **kwargs):
        _set(client, goals="typed meanwhile")
        return real(*args, **kwargs)
    with world.mp.context() as m:
        m.setattr(sync_job, "_load_artifact", loaded)
        with pytest.raises(SyncRefused):
            world.confirm(client, "download")
    client.db.rollback()
    assert _goals(client) == "typed meanwhile"


# --- Not an edit, but the same promise: nothing is marked as sent that was not -------

def test_a_lost_push_file_still_sends_the_changes(world):
    """The payload saved for the preview is gone when the user applies."""
    client = _pair(world)
    _set(client, goals="mine")
    world.plan(client)
    with world.mp.context() as m:
        m.setattr(sync_job, "_load_artifact", lambda *a, **k: None)
        world.confirm(client)
    assert _goals(world.hub) == "mine"


def test_an_import_during_a_sync_is_still_noticed(world):
    client = _pair(world)
    _hub_set(world, "p2", goals="from the hub")

    def replaced():
        mark_account(client.db.connection(), client.uid, "replaced")
        client.commit()
    world.plan(client)
    real = _TestSyncClient.push_apply

    def applied(self, *args, **kwargs):
        out = real(self, *args, **kwargs)
        replaced()
        return out
    with world.mp.context() as m:
        m.setattr(_TestSyncClient, "push_apply", applied)
        with pytest.raises(SyncRefused) as refused:
            world.confirm(client)
    assert refused.value.refusal.code == "local_replaced"


# --- The one-time reconcile of exposure plans ------------------------------------------

@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("plan", [L, CLEARED])
def test_a_plan_changed_during_the_reconcile_reaches_the_hub(world, stage, plan):
    client = _plan_on_an_old_hub(world)             # HA here, NULL on the hub
    world.hub_version("new")
    _sync_with(world, client, stage, lambda: _set(client, plan))
    assert _plan(client) == plan
    world.run(client)
    assert _plan(client) == _plan(world.hub) == plan
    _assert_settled(world, client)


@pytest.mark.parametrize("stage", STAGES)
def test_a_first_plan_set_during_a_settled_sync_reaches_the_hub(world, stage):
    client = _pair(world)
    _hub_set(world, "p2", goals="from the hub")
    assert _sync_with(world, client, stage, lambda: _set(client, HA))
    assert _to_push(client) == {"projects": ["P"]}
    world.run(client)
    assert _plan(world.hub) == HA
    _assert_settled(world, client)
