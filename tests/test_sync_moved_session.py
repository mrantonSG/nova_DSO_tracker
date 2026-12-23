"""A rig or location is renamed, and a session moves to another one before the
sync: the session stays where it was moved to, on every computer.

post() sends a form through a real route on one node's own database; the real
job phases sync (World). A location has no rename form, so that one is a row write.
"""
import importlib
from types import SimpleNamespace

import pytest

import nova
import nova.sync_engine as sync_engine
from nova.models import Component, JournalSession, Location, Rig, SavedFraming
from tests.test_exposure_plan_reconcile import _assert_settled, world  # noqa: F401  (fixture)
from tests.test_sync_engine import add_framing, add_location, add_object, add_rig, add_session
from tests.test_sync_names import _content

SIDES = ["client", "hub"]
KINDS = ["rig", "location"]
UID = {"rig": "rig_record_uid", "location": "location_record_uid"}
NAME = {"rig": "rig_name_snapshot", "location": "location_name"}
MODEL = {"rig": Rig, "location": Location}
COLUMN = {"rig": "rig_name", "location": "name"}


def post(monkeypatch, node, view, *args, form=None, json=None):
    """One POST to `view` ("module.function") as this node's user."""
    module, name = view.split(".")
    module = importlib.import_module(f"nova.blueprints.{module}")
    with monkeypatch.context() as m:
        m.setattr(nova, "SINGLE_USER_MODE", False)
        for target in (nova, module):
            m.setattr(target, "UPLOAD_FOLDER", sync_engine.UPLOAD_FOLDER, raising=False)
        for attr, value in {
            "SINGLE_USER_MODE": False, "get_db": lambda: node.db,
            "current_user": SimpleNamespace(username=node.user.username, id=node.uid),
            "load_full_astro_context": lambda: None,
            "invalidate_object_caches": lambda *a, **kw: None,
            "bust_astro_context_cache": lambda *a, **kw: None,
        }.items():
            if hasattr(module, attr):
                m.setattr(module, attr, value)
        with nova.app.test_request_context("/", method="POST", data=form, json=json):
            nova.g.db_user = node.user
            response = nova.app.make_response(getattr(module, name).__wrapped__(*args))
            said = nova.session.get("_flashes", [])
    assert response.status_code in (200, 302), response.get_data(as_text=True)
    assert not [text for kind, text in said if kind == "error"], said
    node.db.expire_all()


def _synced(world, kind="rig", sessions=1):
    """Two computers and the hub: rigs (locations) B and C, sessions s0... on B."""
    client, other = world.client(), world.client()
    if kind == "rig":
        for part in ("telescope", "camera"):
            client.db.add(Component(user_id=client.uid, kind=part, name=part))
        client.commit()
    add = add_rig if kind == "rig" else add_location
    first, _second = add(client.db, client.uid, "B"), add(client.db, client.uid, "C")
    for number in range(sessions):
        add_session(client.db, client.uid, f"s{number}",
                    **{UID[kind]: first.record_uid, NAME[kind]: "B"})
    client.commit()
    _sync(world, client, other)
    return client, other


def _sync(world, *clients):
    for _ in range(3):
        for node in clients:
            world.run(node)
    for node in clients:
        _assert_settled(world, node)
        assert _content(node) == _content(world.hub)


def _named(node, kind, name):
    return node.one(MODEL[kind], **{COLUMN[kind]: name})


def _rename(monkeypatch, node, kind, old, new):
    row = _named(node, kind, old)
    if kind == "location":
        row.name = new
        node.commit()
        return
    parts = {c.kind: c.id for c in node.rows(Component)}
    post(monkeypatch, node, "tools.add_rig", form={
        "rig_id": row.id, "rig_name": new,
        "telescope_id": parts["telescope"], "camera_id": parts["camera"]})


def _move(monkeypatch, node, kind, key, to):
    """Save the session form with another rig or location (None: no rig)."""
    row = node.one(JournalSession, external_id=key)
    form = {"session_date": "2026-01-02", "location_name": row.location_name or ""}
    if kind == "rig":
        form["rig_id_snapshot"] = _named(node, kind, to).id if to else ""
    else:
        form["location_name"] = to
    post(monkeypatch, node, "journal.journal_edit", row.id, form=form)


def _where(node, kind, key="s0"):
    """(name of the linked row, name shown in the session)."""
    row = node.one(JournalSession, external_id=key)
    uid = getattr(row, UID[kind])
    owner = node.one(MODEL[kind], record_uid=uid) if uid else None
    return owner and getattr(owner, COLUMN[kind]), getattr(row, NAME[kind])


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("side", SIDES)
def test_a_moved_session_stays_moved(world, monkeypatch, side, kind):
    clients = _synced(world, kind)
    node = clients[0] if side == "client" else world.hub
    _rename(monkeypatch, node, kind, "B", "New")
    _move(monkeypatch, node, kind, "s0", "C")
    _sync(world, *clients)
    for node in (world.hub, *clients):
        assert _where(node, kind) == ("C", "C")


@pytest.mark.parametrize("kind", KINDS)
def test_the_other_side_renames(world, monkeypatch, kind):
    """The second computer gets the rename and the move in one sync."""
    clients = _synced(world, kind)
    _rename(monkeypatch, world.hub, kind, "B", "New")
    _move(monkeypatch, clients[0], kind, "s0", "C")
    _sync(world, *clients)
    for node in (world.hub, *clients):
        assert _where(node, kind) == ("C", "C")


@pytest.mark.parametrize("kind", KINDS)
def test_only_the_moved_ones_of_several_sessions(world, monkeypatch, kind):
    clients = _synced(world, kind, sessions=5)
    _rename(monkeypatch, clients[0], kind, "B", "New")
    for key in ("s1", "s2", "s3"):
        _move(monkeypatch, clients[0], kind, key, "C")
    _sync(world, *clients)
    for node in (world.hub, *clients):
        assert [_where(node, kind, f"s{n}")[0] for n in range(5)] == ["New", "C", "C", "C", "New"]


@pytest.mark.parametrize("synced_between", [False, True])
@pytest.mark.parametrize("kind", KINDS)
def test_moved_back_to_the_old_one(world, monkeypatch, kind, synced_between):
    clients = _synced(world, kind)
    _rename(monkeypatch, clients[0], kind, "B", "New")
    _move(monkeypatch, clients[0], kind, "s0", "C")
    if synced_between:
        _sync(world, *clients)
        _rename(monkeypatch, clients[0], kind, "New", "Newer")
    _move(monkeypatch, clients[0], kind, "s0", "Newer" if synced_between else "New")
    _sync(world, *clients)
    for node in (world.hub, *clients):
        assert _where(node, kind) == (("Newer",) if synced_between else ("New",)) * 2


def test_a_session_that_no_longer_has_a_rig(world, monkeypatch):
    clients = _synced(world)
    _rename(monkeypatch, clients[0], "rig", "B", "New")
    _move(monkeypatch, clients[0], "rig", "s0", None)
    _sync(world, *clients)
    for node in (world.hub, *clients):
        assert _where(node, "rig") == (None, None)


def test_a_framing_moved_to_another_rig(world, monkeypatch):
    clients = _synced(world)
    client = clients[0]
    obj = add_object(client.db, client.uid, "M 1")
    add_framing(client.db, client.uid, "M 1", object_record_uid=obj.record_uid,
                rig_record_uid=_named(client, "rig", "B").record_uid, rig_name="B")
    _sync(world, *clients)
    _rename(monkeypatch, client, "rig", "B", "New")
    framing = client.one(SavedFraming, object_name="M 1")
    framing.rig_record_uid, framing.rig_name = _named(client, "rig", "C").record_uid, "C"
    client.commit()
    _sync(world, *clients)
    for node in (world.hub, *clients):
        framing = node.one(SavedFraming, object_name="M 1")
        assert (framing.rig_record_uid, framing.rig_name) == (_named(node, "rig", "C").record_uid, "C")


@pytest.mark.parametrize("kind", KINDS)
def test_moved_away_from_one_that_gets_a_number(world, monkeypatch, kind):
    """The rename comes from the sync itself: both sides use one name."""
    clients = _synced(world, kind)
    _rename(monkeypatch, world.hub, kind, "C", "X")
    _rename(monkeypatch, clients[0], kind, "B", "X")
    add = add_rig if kind == "rig" else add_location
    add(clients[0].db, clients[0].uid, "D")
    _move(monkeypatch, clients[0], kind, "s0", "D")
    _sync(world, *clients)
    for node in (world.hub, *clients):
        assert _where(node, kind) == ("D", "D")
        assert sorted(getattr(r, COLUMN[kind]) for r in node.rows(MODEL[kind])) == ["D", "X", "X (2)"]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("side", SIDES)
def test_moved_between_two_that_swap_their_names(world, monkeypatch, side, kind):
    """The session's new name is the old name of the one it leaves."""
    clients = _synced(world, kind)
    node = clients[0] if side == "client" else world.hub
    target = _named(node, kind, "C").record_uid
    _move(monkeypatch, node, kind, "s0", "C")
    for old, new in (("B", "spare"), ("C", "B"), ("spare", "C")):
        _rename(monkeypatch, node, kind, old, new)
    row = node.one(JournalSession, external_id="s0")
    setattr(row, NAME[kind], "B")       # saved again after the swap
    node.commit()
    _sync(world, *clients)
    for node in (world.hub, *clients):
        assert _where(node, kind) == ("B", "B")
        assert _named(node, kind, "B").record_uid == target
