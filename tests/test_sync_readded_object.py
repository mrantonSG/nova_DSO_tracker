"""An object is deleted and added again on one side before the sync: it stays, on
every side, also when its content is the same as before. Real routes, real job
phases, two computers."""
import re

import pytest

import nova.sync_engine as sync_engine
from nova.models import (AstroObject, Component, JournalSession, Location, Project, Rig, SavedFraming,
                         SavedView, SyncTombstone, UiPref, UserCustomFilter)
from nova.sync_client import SyncTransportError
from nova.sync_time import utc_now
from tests.test_exposure_plan_reconcile import stale_tombstones, world  # noqa: F401  (fixture)
from tests.test_sync_added_photo import PNG, _sync
from tests.test_sync_engine import (add_filter, add_framing, add_location, add_object, add_project,
                                    add_rig, add_session, add_view)
from tests.test_sync_local_e2e import _write_upload
from tests.test_sync_moved_session import post
from tests.test_sync_names import _content

SIDES = ["client", "hub"]
NOTE = "<div>as before</div>"


def _add(monkeypatch, node, notes=NOTE):
    post(monkeypatch, node, "core.confirm_object", json={
        "object": "M 31", "name": "Andromeda", "ra": "0.712", "dec": "41.27", "type": "G",
        "constellation": "And", "magnitude": "3.4", "size": "190", "sb": "13.5",
        "project": notes, "shared_notes": "", "is_shared": False, "is_active": False})


def _object(node):
    return node.one(AstroObject)


def _delete(monkeypatch, node, route="config_form"):
    obj = _object(node)
    if route == "config_form":
        post(monkeypatch, node, "core.config_form",
             form={"submit_objects": "1", f"delete_{obj.object_name}": "on"})
    else:
        post(monkeypatch, node, "api.bulk_update_objects",
             json={"action": "delete", "object_ids": [obj.object_name]})
        # A bulk DELETE goes past the session, which here outlives the request.
        node.db.expunge(obj)
    assert node.rows(AstroObject) == []


def _frame(monkeypatch, node, survey="same"):
    post(monkeypatch, node, "api.save_framing", json={
        "object_name": _object(node).object_name, "ra": 10.7, "dec": 41.3, "survey": survey})


def _session(monkeypatch, node):
    post(monkeypatch, node, "journal.journal_add", form={
        "session_date": "2026-01-02", "target_object_id": _object(node).object_name,
        "project_selection": "new_project", "new_project_name": "P"})


def _synced(world, monkeypatch, framed=False, notes=NOTE):
    clients = world.client(), world.client()
    _add(monkeypatch, clients[0], notes)
    if framed:
        _frame(monkeypatch, clients[0])
    _sync(world, *clients)
    return clients


def _everywhere(world, clients, notes=NOTE):
    """The object is on every side, once, under one UID, and all sides are equal."""
    uids = set()
    for node in (world.hub, *clients):
        obj, = node.rows(AstroObject)
        assert obj.project_name == notes, node.name
        uids.add(obj.record_uid)
        for model, column in ((SavedFraming, "object_record_uid"),
                              (JournalSession, "object_record_uid"),
                              (Project, "target_object_record_uid")):
            assert {getattr(row, column) for row in node.rows(model)} <= {obj.record_uid}
    assert len(uids) == 1
    for node in clients:
        assert _content(node) == _content(world.hub)


@pytest.mark.parametrize("notes", [NOTE, "<div>changed</div>"], ids=["unchanged", "changed"])
@pytest.mark.parametrize("route", ["config_form", "bulk"])
@pytest.mark.parametrize("side", SIDES)
def test_it_stays(world, monkeypatch, side, route, notes):
    clients = _synced(world, monkeypatch)
    here = clients[0] if side == "client" else world.hub
    _delete(monkeypatch, here, route)
    _add(monkeypatch, here, notes)
    _sync(world, *clients)
    _everywhere(world, clients, notes)


@pytest.mark.parametrize("made_on", ["same side", "other side"])
@pytest.mark.parametrize("side", SIDES)
def test_with_a_framing_a_project_and_a_session(world, monkeypatch, side, made_on):
    """Made after it was added again, or meanwhile on the side that still has it."""
    clients = _synced(world, monkeypatch, framed=True)
    here, there = (clients[0], world.hub) if side == "client" else (world.hub, clients[0])
    _delete(monkeypatch, here)
    world.later()
    if made_on == "other side":
        _frame(monkeypatch, there, "meanwhile")
        _session(monkeypatch, there)
        world.later()
    _add(monkeypatch, here)
    if made_on == "same side":
        _frame(monkeypatch, here)
        _session(monkeypatch, here)
    _sync(world, *clients)
    _everywhere(world, clients)
    for node in (world.hub, *clients):
        framing, = node.rows(SavedFraming)
        assert framing.survey == ("same" if made_on == "same side" else "meanwhile")
        session, = node.rows(JournalSession)
        project, = node.rows(Project)
        assert session.project_id == project.id
        assert session.object_record_uid == project.target_object_record_uid \
            == _object(node).record_uid


def test_a_framing_deleted_with_it_stays_deleted(world, monkeypatch):
    clients = _synced(world, monkeypatch, framed=True)
    _delete(monkeypatch, clients[0])
    _add(monkeypatch, clients[0])
    _sync(world, *clients)
    _everywhere(world, clients)
    for node in (world.hub, *clients):
        assert node.rows(SavedFraming) == []


@pytest.mark.parametrize("side", SIDES)
def test_with_a_note_image(world, monkeypatch, side):
    def notes(node):
        return f'<div>n<img src="/uploads/{node.user.username}/note_img_{node.name}.png"></div>'

    def images(node):
        found = []
        for name in re.findall(r"/uploads/[^/]+/([^\"]+)", _object(node).project_name):
            with open(f"{sync_engine.UPLOAD_FOLDER}/{node.user.username}/{name}", "rb") as handle:
                found.append(handle.read())
        return found
    clients = world.client(), world.client()
    root = sync_engine.UPLOAD_FOLDER.rsplit("/uploads", 1)[0]
    _write_upload(root, clients[0].user.username, f"note_img_{clients[0].name}.png", PNG + b"note")
    _add(monkeypatch, clients[0], notes(clients[0]))
    _sync(world, *clients)
    here = clients[0] if side == "client" else world.hub
    kept = _object(here).project_name
    _delete(monkeypatch, here)
    _add(monkeypatch, here, kept)
    _sync(world, *clients)
    for node in (world.hub, *clients):
        assert images(node) == [PNG + b"note"], node.name
    for node in clients:
        assert _content(node) == _content(world.hub)


@pytest.mark.parametrize("editor", ["server", "other computer"])
@pytest.mark.parametrize("when", ["before it is added again", "afterwards"])
def test_the_old_one_is_edited_elsewhere(world, monkeypatch, editor, when):
    """An edit on the other computer always stays: the copy added again is no edit.
    On the server the newer of the two stays, as for any record."""
    clients = _synced(world, monkeypatch)
    there = world.hub if editor == "server" else clients[1]
    _delete(monkeypatch, clients[0])
    world.later()
    if when == "afterwards":
        _add(monkeypatch, clients[0])
        world.later()
    _add(monkeypatch, there, "<div>edited</div>")
    if when != "afterwards":
        world.later()
        _add(monkeypatch, clients[0])
    _sync(world, *clients)
    _everywhere(world, clients, NOTE if (
        editor == "server" and when != "afterwards") else "<div>edited</div>")


def test_deleted_on_the_other_computer_too(world, monkeypatch):
    """That computer syncs first: the server has no such object any more."""
    clients = _synced(world, monkeypatch)
    _delete(monkeypatch, clients[1])
    world.later()
    _delete(monkeypatch, clients[0])
    _add(monkeypatch, clients[0])
    _sync(world, *reversed(clients))
    _everywhere(world, clients)


def test_added_again_on_both_computers(world, monkeypatch):
    clients = _synced(world, monkeypatch)
    for node in clients:
        _delete(monkeypatch, node)
        _add(monkeypatch, node)
        world.later()
    _sync(world, *clients)
    _everywhere(world, clients)


@pytest.mark.parametrize("synced_between", [False, True])
@pytest.mark.parametrize("side", SIDES)
def test_deleted_added_and_deleted_again(world, monkeypatch, side, synced_between):
    clients = _synced(world, monkeypatch)
    here = clients[0] if side == "client" else world.hub
    _delete(monkeypatch, here)
    _add(monkeypatch, here)
    if synced_between:
        _sync(world, *clients)
    world.later()
    _delete(monkeypatch, here)
    _sync(world, *clients)
    for node in (world.hub, *clients):
        assert node.rows(AstroObject) == [], node.name


@pytest.mark.parametrize("side", SIDES)
def test_a_plain_delete_goes_everywhere(world, monkeypatch, side):
    clients = _synced(world, monkeypatch, framed=True)
    _delete(monkeypatch, clients[0] if side == "client" else world.hub)
    _sync(world, *clients)
    for node in (world.hub, *clients):
        assert (node.rows(AstroObject), node.rows(SavedFraming)) == ([], []), node.name


@pytest.mark.parametrize("model, add", [(SavedView, add_view), (UserCustomFilter, add_filter),
                                        (SavedFraming, add_framing)])
@pytest.mark.parametrize("side", SIDES)
def test_a_view_a_filter_or_a_framing(world, monkeypatch, side, model, add):
    """Their key is their name (a framing's is its object), so it does not change."""
    clients = _synced(world, monkeypatch)
    here = clients[0] if side == "client" else world.hub
    more = {"object_record_uid": _object(here).record_uid} if model is SavedFraming else {}
    add(here.db, here.uid, "M31" if model is SavedFraming else "same", **more)
    _sync(world, *clients)
    here.db.delete(here.one(model))
    here.commit()
    add(here.db, here.uid, "M31" if model is SavedFraming else "same", **more)
    _sync(world, *clients)
    for node in (world.hub, *clients):
        assert len(node.rows(model)) == 1, node.name
    _everywhere(world, clients)


# --- The deletion record of an object that is back -----------------------------------

def _full_disk(world, monkeypatch):
    """The server cannot place a file. Returns the undo."""
    real = sync_engine._place_one

    def place(db, user, *args, **kwargs):
        if user.id == world.hub.uid:
            raise OSError(28, "No space left on device")
        return real(db, user, *args, **kwargs)
    monkeypatch.setattr(sync_engine, "_place_one", place)
    return lambda: monkeypatch.setattr(sync_engine, "_place_one", real)


@pytest.mark.parametrize("framed", [False, True])
@pytest.mark.parametrize("space_again", [True, False])
def test_it_stays_when_the_server_cannot_store_a_photo(world, monkeypatch, framed, space_again):
    """The server owes the file, so the next sync sends this one's changes again."""
    clients = _synced(world, monkeypatch, framed=framed)
    here = clients[0]
    _delete(monkeypatch, here)
    _add(monkeypatch, here)
    if framed:
        _frame(monkeypatch, here)
    root = sync_engine.UPLOAD_FOLDER.rsplit("/uploads", 1)[0]
    _write_upload(root, here.user.username, "photo.png", PNG + b"photo")
    here.db.add(JournalSession(user_id=here.uid, external_id="other", object_name="M42",
                               date_utc=utc_now().date(), session_image_file="photo.png"))
    here.commit()
    undo = _full_disk(world, monkeypatch)
    world.run(here)
    if space_again:
        undo()
    for _ in range(2):
        for node in clients:
            world.run(node)
    undo()
    _sync(world, *clients)
    for node in (world.hub, *clients):
        assert _object(node).project_name == NOTE, node.name
        assert len(node.rows(SavedFraming)) == framed
        assert len(node.rows(JournalSession)) == 1


@pytest.mark.parametrize("arrives", [False, True], ids=["request lost", "answer lost"])
@pytest.mark.parametrize("step", range(6))
def test_the_connection_is_lost_at_any_step(world, monkeypatch, step, arrives):
    clients = _synced(world, monkeypatch, framed=True)
    here = clients[0]
    _delete(monkeypatch, here)
    _add(monkeypatch, here)
    _frame(monkeypatch, here)
    real, calls = world.session.post, []

    def post_(*args, **kwargs):
        calls.append(args)
        if len(calls) - 1 == step:
            if arrives:
                real(*args, **kwargs)
            raise SyncTransportError("lost")
        return real(*args, **kwargs)
    world.session.post = post_
    try:
        world.run(here)
    except SyncTransportError:
        here.db.rollback()
    world.session.post = real
    assert len(calls) > step
    _sync(world, *clients)
    _everywhere(world, clients)
    assert [len(node.rows(SavedFraming)) for node in (world.hub, *clients)] == [1, 1, 1]
    world.later()
    _delete(monkeypatch, here)
    _sync(world, *clients)
    assert [node.rows(AstroObject) for node in (world.hub, *clients)] == [[], [], []]


def _leftover(node, model, key):
    """As a sync before this fix left it: the record is back, its deletion record too."""
    rev = sync_engine.next_rev(node.db.connection(), node.uid)
    node.db.add(SyncTombstone(user_id=node.uid, table_name=model.__tablename__, record_key=key,
                              deleted_at=utc_now(), sync_rev=rev))
    node.commit()


@pytest.mark.parametrize("side", SIDES)
def test_a_leftover_from_before_the_update_is_never_sent(world, monkeypatch, side):
    clients = _synced(world, monkeypatch, framed=True)
    here = clients[0] if side == "client" else world.hub
    uid = _object(here).record_uid
    _leftover(here, AstroObject, uid)
    _leftover(here, SavedFraming, uid)
    assert len(stale_tombstones(here)) == 2
    _sync(world, *clients)
    _everywhere(world, clients)
    assert [len(node.rows(SavedFraming)) for node in (world.hub, *clients)] == [1, 1, 1]
    assert stale_tombstones(here) == []
    world.later()
    _delete(monkeypatch, here)      # and it can still be deleted
    _sync(world, *clients)
    assert [node.rows(AstroObject) for node in (world.hub, *clients)] == [[], [], []]


def test_every_table_and_only_records_that_exist(world):
    node, other = world.hub, world.client()
    uid = add_object(node.db, node.uid, "M31").record_uid
    add_framing(node.db, node.uid, "M31", object_record_uid=uid)
    add_framing(node.db, node.uid, "By name")
    add_location(node.db, node.uid, "L")
    add_rig(node.db, node.uid, "R")
    add_session(node.db, node.uid, "s1")
    add_project(node.db, node.uid, "p1", "P")
    add_view(node.db, node.uid, "V")
    add_filter(node.db, node.uid, "F")
    node.db.add_all([Component(user_id=node.uid, kind="camera", name="C"),
                     UiPref(user_id=node.uid, json_blob="{}")])
    # A row with no key at all (from an old version) must not hide the others.
    keyless = add_object(node.db, node.uid, "Old")
    node.commit()
    node.db.execute(sync_engine.text("UPDATE astro_objects SET record_uid = NULL WHERE id = :i"),
                    {"i": keyless.id})
    node.commit()
    models = (AstroObject, SavedFraming, Location, Rig, JournalSession, Project, SavedView,
              UserCustomFilter, Component, UiPref)
    assert set(models) == set(sync_engine.PLAN_ORDER)
    # The same key in an account that does not have the record is a real deletion.
    keys = {(m, sync_engine.row_key(m, row)) for m in models for row in node.rows(m)}
    keys = {(m, key) for m, key in keys if key}
    for model, key in keys:
        _leftover(node, model, key)
        _leftover(other, model, key)
    gone = {(m.__tablename__, "gone") for m in models if m is not UiPref}
    for model in set(models) - {UiPref}:
        _leftover(node, model, "gone")
    for payload in (sync_engine.export_changes(node.db, node.user, 0, side="server"),
                    sync_engine.export_snapshot(node.db, node.user)):
        assert {(t["table"], t["key"]) for t in payload["tombstones"]} == gone
    assert sync_engine.drop_stale_tombstones(node.db, node.uid)
    assert not sync_engine.drop_stale_tombstones(node.db, node.uid)
    node.commit()
    assert {(t.table_name, t.record_key) for t in node.rows(SyncTombstone)} == gone
    assert not sync_engine.drop_stale_tombstones(other.db, other.uid)
    assert len(other.rows(SyncTombstone)) == len(keys)
