"""One side adds a photo, the other edits the same record later: the edit wins,
and the photo reaches the side that never had one. Real routes, real job phases."""
import io

import pytest

import nova.sync_engine as sync_engine
from nova.models import JournalSession, Project
from tests.test_exposure_plan_reconcile import _assert_settled, world  # noqa: F401  (fixture)
from tests.test_sync_edit_during_sync import APPLYING, _sync_with
from tests.test_sync_engine import add_project, add_session
from tests.test_sync_moved_session import post
from tests.test_sync_names import _content

KINDS = ["project", "session"]
PNG = b"\x89PNG\r\n\x1a\n"
SLOT = {"project": "final_image_file", "session": "session_image_file"}


def _synced(world, monkeypatch, kind, photo=None):
    clients = world.client(), world.client()
    if kind == "project":
        add_project(clients[0].db, clients[0].uid, "p1", "P")
    else:
        add_session(clients[0].db, clients[0].uid, "p1")
    clients[0].commit()
    if photo:
        _save(monkeypatch, clients[0], kind, photo=photo)
    _sync(world, *clients)
    return clients


def _sync(world, *clients):
    for _ in range(2):
        for node in clients:
            world.run(node)
    for node in clients:
        _assert_settled(world, node)


def _row(node, kind):
    return node.one(Project, id="p1") if kind == "project" else node.one(
        JournalSession, external_id="p1")


def _save(monkeypatch, node, kind, text=None, photo=None, remove=False):
    """Save the record's form on this node."""
    row = _row(node, kind)
    form = ({"name": "P", "status": "In Progress", "goals": text or row.goals or ""}
            if kind == "project" else
            {"session_date": "2026-01-02", "general_notes_problems_learnings": text or row.notes or ""})
    if photo:
        form["final_image" if kind == "project" else "session_image"] = (
            io.BytesIO(PNG + photo), "photo.png")
    if remove:
        form["delete_final_image" if kind == "project" else "delete_session_image"] = "1"
    view = "projects.project_detail" if kind == "project" else "journal.journal_edit"
    post(monkeypatch, node, view, row.id, form=form)


def _state(node, kind):
    """(text, photo bytes or None), the photo read from this node's own folder."""
    row = _row(node, kind)
    name = getattr(row, SLOT[kind])
    data = None
    if name:
        with open(f"{sync_engine.UPLOAD_FOLDER}/{node.user.username}/{name}", "rb") as handle:
            data = handle.read()[len(PNG):]
    return (row.goals if kind == "project" else row.notes), data


def _assert_all(world, clients, kind, *state):
    for node in (world.hub, *clients):
        assert _state(node, kind) == state, node.name
    for node in clients:
        assert _content(node) == _content(world.hub)


@pytest.mark.parametrize("kind", KINDS)
def test_added_on_the_server_edited_on_the_computer(world, monkeypatch, kind):
    clients = _synced(world, monkeypatch, kind)
    _save(monkeypatch, world.hub, kind, photo=b"server")
    world.later()
    _save(monkeypatch, clients[0], kind, text="later")
    _sync(world, *clients)
    _assert_all(world, clients, kind, "later", b"server")
    _save(monkeypatch, clients[0], kind, text="and again")
    _sync(world, *clients)
    _assert_all(world, clients, kind, "and again", b"server")


@pytest.mark.parametrize("kind", KINDS)
def test_a_newer_photo_on_the_computer_stays(world, monkeypatch, kind):
    clients = _synced(world, monkeypatch, kind)
    _save(monkeypatch, world.hub, kind, photo=b"server")
    world.later()
    _save(monkeypatch, clients[0], kind, text="later", photo=b"computer")
    _sync(world, *clients)
    _assert_all(world, clients, kind, "later", b"computer")


@pytest.mark.parametrize("kind", KINDS)
def test_a_photo_added_on_the_computer_during_the_sync_stays(world, monkeypatch, kind):
    clients = _synced(world, monkeypatch, kind)
    _save(monkeypatch, world.hub, kind, photo=b"server")
    world.later()
    _save(monkeypatch, clients[0], kind, text="later")
    # The sync stops ("changed meanwhile"), as for any record edited during it.
    assert _sync_with(world, clients[0], APPLYING, lambda: _save(
        monkeypatch, clients[0], kind, text="later", photo=b"computer")) is None
    assert _state(clients[0], kind) == ("later", b"computer")
    _sync(world, *clients)
    _assert_all(world, clients, kind, "later", b"computer")


@pytest.mark.parametrize("kind", KINDS)
def test_a_photo_too_large_to_travel_stays_on_the_computer(world, monkeypatch, kind):
    """The computer has a photo the sync cannot carry: not one it never had."""
    clients = _synced(world, monkeypatch, kind)
    _save(monkeypatch, world.hub, kind, photo=b"server")
    world.later()
    _save(monkeypatch, clients[0], kind, text="later", photo=b"large" * 100)
    cap = sync_engine.file_cap
    monkeypatch.setattr(sync_engine, "file_cap", lambda role: min(cap(role), 200))
    for _ in range(2):
        world.run(clients[0])
        assert _state(clients[0], kind) == ("later", b"large" * 100)
    assert _state(world.hub, kind) == ("later", b"server")


@pytest.mark.parametrize("change", [dict(photo=b"replaced"), dict(remove=True)],
                         ids=["replaced", "removed"])
@pytest.mark.parametrize("kind", KINDS)
def test_replaced_or_removed_on_the_server(world, monkeypatch, kind, change):
    """Both sides know the photo, so it belongs to the record: the newer one wins."""
    clients = _synced(world, monkeypatch, kind, photo=b"first")
    _save(monkeypatch, clients[0], kind, text="earlier")
    world.later()
    _save(monkeypatch, world.hub, kind, text="server", **change)
    _sync(world, *clients)
    _assert_all(world, clients, kind, "server", change.get("photo"))
    _save(monkeypatch, world.hub, kind, photo=b"second")
    world.later()
    _save(monkeypatch, clients[0], kind, text="later")
    summary = world.run(clients[0])
    assert [c["kept"] for c in summary["conflicts"]] == ["local"]
    _sync(world, *clients)
    # A photo the computer has replaces the server's; one it removed stays removed.
    _assert_all(world, clients, kind, "later", change.get("photo"))


@pytest.mark.parametrize("kind", KINDS)
def test_removed_on_the_computer_stays_removed(world, monkeypatch, kind):
    clients = _synced(world, monkeypatch, kind, photo=b"first")
    _save(monkeypatch, world.hub, kind, text="server", photo=b"server")
    world.later()
    _save(monkeypatch, clients[0], kind, text="later", remove=True)
    _sync(world, *clients)
    _assert_all(world, clients, kind, "later", None)
