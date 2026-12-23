"""One object, two record_uids: deleted and added again on the hub, or added
separately on both sides.

A sync makes them one record under the hub's UID. Only the identity is decided
by that. The content follows newest-wins like any other record, the summary
names a real conflict, and after ONE sync both sides hold the same object and
the next sync has nothing to do. The real job phases run against the real hub
blueprint (World).
"""
import os
import re
from datetime import date

import pytest

from nova.models import AstroObject, JournalSession, Project, SavedFraming
from tests.test_exposure_plan_reconcile import (  # noqa: F401  (world: fixture)
    _assert_settled, _counts, world,
)
from tests.test_sync_edit_during_sync import STAGES, _sync_with, _to_push
from tests.test_sync_engine import add_framing, add_object, add_session

NAME = "ABELL 21"
UPLOADS = None


@pytest.fixture(autouse=True)
def _uploads(tmp_path):
    global UPLOADS
    UPLOADS = tmp_path / "instance" / "uploads"


def _note(node, text, image=None):
    """A note the way Trix writes it; `image` is the picture's content."""
    if image is None:
        return f"<div>{text}</div>"
    folder = UPLOADS / node.user.username
    folder.mkdir(parents=True, exist_ok=True)
    name = f"note_img_{os.urandom(6).hex()}.png"
    (folder / name).write_bytes(b"\x89PNG\r\n\x1a\n" + image.encode() * 40)
    url = f"/uploads/{node.user.username}/{name}"
    return (f'<div>{text}<figure data-trix-attachment="{{&quot;contentType&quot;:'
            f'&quot;image/png&quot;,&quot;href&quot;:&quot;{url}&quot;,'
            f'&quot;url&quot;:&quot;{url}&quot;}}" class="attachment">'
            f'<a href="{url}"><img src="{url}"></a></figure></div>')


def _add(node, mag, text, image=None, name=NAME):
    add_object(node.db, node.uid, name, magnitude=mag,
               project_name=_note(node, text, image))
    node.commit()


def _edit(node, mag, text, image=None):
    row = node.one(AstroObject, object_name=NAME)
    row.magnitude, row.project_name = mag, _note(node, text, image)
    node.commit()


def _readd(node, *content):
    node.db.delete(node.one(AstroObject, object_name=NAME))
    node.commit()
    _add(node, *content)


def _look(node, name=NAME):
    """What this side shows: UID, magnitude, note text, and each picture's
    content, for the visible and the hidden address ("LOST" without a file)."""
    node.db.expire_all()
    row = node.one(AstroObject, object_name=name)
    pictures = []
    for address in re.findall(r'(?:src="|url&quot;:&quot;)([^"&]+)', row.project_name or ""):
        path = UPLOADS / node.user.username / address.split("/")[-1]
        pictures.append(path.read_bytes()[8:].decode()[:3] if path.is_file() else "LOST")
    return (row.record_uid, row.magnitude,
            re.sub(r"<[^>]+>", "", row.project_name or ""), pictures)


def _conflicts(summary):
    return [(c["name"], c["kept"]) for c in summary["conflicts"]]


def _assert_same(world, client, uid, content):
    mag, text, image = (*content, None)[:3]
    assert _look(world.hub) == _look(client) == (uid, mag, text, [image] * 2 if image else [])
    assert len(client.rows(AstroObject)) == len(world.hub.rows(AstroObject)) == 1


# what was there, the client's edit before, the hub's new object, the client's
# edit after; then who wins and what the summary says about it
OLD, HUB, CLI = ("old", "base"), ("HUB", "hub note"), ("CLI", "client note")
NOTE_H, NOTE_C = ("old", "hub note"), ("old", "client note")
PIC, PIC_H, PIC_C = ("old", "x", "AAA"), ("old", "h", "HHH"), ("old", "c", "CCC")
VARIANTS = {
    "hub newer, client untouched": (OLD, None, HUB, None, HUB, None),
    "hub newer, client edited earlier": (OLD, CLI, HUB, None, HUB, "server"),
    "client newer": (OLD, None, HUB, CLI, CLI, "local"),
    "identical": (OLD, None, OLD, None, OLD, None),
    "identical, both edited": (OLD, HUB, HUB, None, HUB, None),
    "only notes, hub newer": (OLD, None, NOTE_H, None, NOTE_H, None),
    "only notes, client edited earlier": (OLD, NOTE_C, NOTE_H, None, NOTE_H, "server"),
    "only notes, client newer": (OLD, None, NOTE_H, NOTE_C, NOTE_C, "local"),
    "images, hub newer": (PIC, None, PIC_H, None, PIC_H, None),
    "images, client edited earlier": (PIC, PIC_C, PIC_H, None, PIC_H, "server"),
    "images, client newer": (PIC, None, PIC_H, PIC_C, PIC_C, "local"),
    "images, identical": (PIC, None, PIC, None, PIC, None),
}


@pytest.mark.parametrize("variant", VARIANTS)
def test_an_object_added_again_on_the_hub(world, variant):
    start, before, again, after, wins, kept = VARIANTS[variant]
    _add(world.hub, *start)
    client = world.client()
    world.run(client)
    if before:
        _edit(client, *before)
        world.later()
    _readd(world.hub, *again)
    uid = _look(world.hub)[0]
    assert uid != _look(client)[0]
    if after:
        world.later()
        _edit(client, *after)

    summary = world.run(client)
    assert _conflicts(summary) == ([(NAME, kept)] if kept else [])
    assert _counts(summary)[1] == (1 if kept == "local" else 0)
    _assert_same(world, client, uid, wins)
    assert _to_push(client).get("astro_objects") is None
    _assert_settled(world, client)
    _assert_same(world, client, uid, wins)


@pytest.mark.parametrize("hub,cli,first,kept", [
    (HUB, CLI, "client", "server"), (HUB, CLI, "hub", "local"),
    (PIC_H, PIC_C, "client", "server"), (PIC_H, PIC_C, "hub", "local"),
    (HUB, HUB, "client", None), (HUB, HUB, "hub", None),
    (PIC, PIC, "client", None), (PIC, PIC, "hub", None),
])
def test_an_object_added_separately_on_both_sides(world, hub, cli, first, kept):
    client = world.client()
    sides = [(world.hub, hub), (client, cli)]
    for node, content in sides if first == "hub" else sides[::-1]:
        world.later()
        _add(node, *content)
    uid = _look(world.hub)[0]
    summary = world.run(client)
    assert _conflicts(summary) == ([(NAME, kept)] if kept else [])
    wins = cli if kept == "local" else hub
    _assert_same(world, client, uid, wins)
    _assert_settled(world, client)
    _assert_same(world, client, uid, wins)


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("hub,cli", [(HUB, CLI), (PIC_H, PIC_C)])
def test_an_edit_of_the_object_while_the_takeover_runs_is_not_lost(world, stage, hub, cli):
    _add(world.hub, *(OLD if hub is HUB else PIC))
    client = world.client()
    world.run(client)
    _readd(world.hub, *hub)
    uid = _look(world.hub)[0]
    # The sync stops rather than write over the edit; the next one settles it.
    assert _sync_with(world, client, stage, lambda: _edit(client, *cli)) is None
    assert _look(client)[1:3] == cli[:2] and _look(world.hub)[1:3] == hub[:2]
    summary = world.run(client)
    assert _conflicts(summary) == [(NAME, "local")]
    _assert_same(world, client, uid, cli)
    _assert_settled(world, client)


@pytest.mark.parametrize("stage", STAGES)
def test_a_hub_edit_while_the_takeover_runs_is_not_lost(world, stage):
    _add(world.hub, *OLD)
    client = world.client()
    world.run(client)
    _readd(world.hub, *HUB)
    uid = _look(world.hub)[0]
    late = ("LATE", "typed on the server")
    _sync_with(world, client, stage, lambda: _edit(world.hub, *late))
    world.run(client)
    _assert_same(world, client, uid, late)
    _assert_settled(world, client)


@pytest.mark.parametrize("content", [OLD, HUB])
def test_what_belongs_to_the_object_follows_it(world, content):
    """A session, a framing and a project keep pointing at the object."""
    hub = world.hub
    _add(hub, *OLD)
    first = _look(hub)[0]
    add_session(hub.db, hub.uid, "s1", object_record_uid=first, object_name=NAME)
    add_framing(hub.db, hub.uid, NAME, object_record_uid=first, ra=1.0)
    hub.db.add(Project(id="p1", user_id=hub.uid, name="P", target_object_name=NAME,
                       target_object_record_uid=first))
    hub.commit()
    client = world.client()
    world.run(client)
    _readd(hub, *content)
    uid = _look(hub)[0]
    # What Nova does on the hub when the object is chosen again.
    hub.one(JournalSession, external_id="s1").object_record_uid = uid
    hub.commit()
    hub.one(SavedFraming, object_name=NAME).object_record_uid = uid
    hub.commit()
    hub.one(Project, id="p1").target_object_record_uid = uid
    hub.commit()
    world.run(client)
    for node in (hub, client):
        assert node.one(JournalSession, external_id="s1").object_record_uid == uid
        assert [f.object_record_uid for f in node.rows(SavedFraming)] == [uid]
        assert node.one(Project, id="p1").target_object_record_uid == uid
    _assert_same(world, client, uid, content)
    _assert_settled(world, client)


# --- A rename is an edit like any other -----------------------------------------

def _rename(node, old, new):
    node.one(AstroObject, object_name=old).object_name = new
    node.commit()


def _names(node):
    node.db.expire_all()
    return sorted((o.object_name, o.magnitude) for o in node.rows(AstroObject))


def test_a_rename_reaches_the_hub(world):
    _add(world.hub, *OLD)
    client = world.client()
    world.run(client)
    _rename(client, NAME, "Medusa")
    world.run(client)
    assert _names(world.hub) == _names(client) == [("Medusa", "old")]
    _assert_settled(world, client)


@pytest.mark.parametrize("stage", STAGES)
def test_a_rename_while_the_takeover_runs_reaches_the_hub(world, stage):
    _add(world.hub, *OLD)
    client = world.client()
    world.run(client)
    _readd(world.hub, *HUB)
    _sync_with(world, client, stage, lambda: _rename(client, NAME, "Medusa"))
    world.run(client)
    world.run(client)
    assert "Medusa" in dict(_names(world.hub))
    assert _names(world.hub) == _names(client)
    _assert_settled(world, client)


@pytest.mark.parametrize("first", ["hub", "client"])
def test_a_rename_onto_a_name_the_hub_added_keeps_both_objects(world, first):
    """Two different objects, not one under two UIDs: the hub holds both, so
    the client must not merge them. The one that comes second gets a "(2)"."""
    _add(world.hub, *OLD, name="A")
    client = world.client()
    world.run(client)
    renamed = _look(client, "A")[0]
    steps = [lambda: _add(world.hub, *HUB, name="B"), lambda: _rename(client, "A", "B")]
    for step in steps if first == "hub" else steps[::-1]:
        step()
    assert _conflicts(world.run(client)) == []
    assert _names(world.hub) == _names(client) == [("B", "HUB"), ("B (2)", "old")]
    assert _look(world.hub, "B (2)")[0] == _look(client, "B (2)")[0] == renamed
    _assert_settled(world, client)
    assert _names(world.hub) == _names(client) == [("B", "HUB"), ("B (2)", "old")]


@pytest.mark.parametrize("where", ["hub", "client"])
@pytest.mark.parametrize("content", [OLD, HUB])
def test_a_rename_and_a_new_object_under_the_old_name_stay_two(world, where, content):
    _add(world.hub, *OLD)
    client = world.client()
    world.run(client)
    node = world.hub if where == "hub" else client
    _rename(node, NAME, "Medusa")
    _add(node, *content)
    world.run(client)
    want = sorted([("Medusa", "old"), (NAME, content[0])])
    assert _names(world.hub) == _names(client) == want
    _assert_settled(world, client)


def test_a_session_the_hub_left_on_the_deleted_object_gets_its_link_back(world):
    """Deleting an object leaves the hub's sessions on its old UID. The client
    knows the new one, so here the next sync does have something to send: that
    link, and nothing of the object."""
    hub = world.hub
    _add(hub, *OLD)
    add_session(hub.db, hub.uid, "s1", object_record_uid=_look(hub)[0], object_name=NAME)
    client = world.client()
    world.run(client)
    _readd(hub, *HUB)
    uid = _look(hub)[0]
    world.run(client)
    _assert_same(world, client, uid, HUB)
    assert _to_push(client) == {"journal_sessions": [NAME]}
    world.run(client)
    for node in (hub, client):
        assert node.one(JournalSession, external_id="s1").object_record_uid == uid
    _assert_same(world, client, uid, HUB)
    _assert_settled(world, client)
