"""Deleting a rig takes its saved framings along - on every computer.

The real route deletes; the real job phases sync (World).
"""
import pytest
from flask import Flask, g

import nova.blueprints.tools as tools
from nova.models import Rig, SavedFraming
from tests.test_exposure_plan_reconcile import _assert_settled, world  # noqa: F401  (fixture)
from tests.test_sync_engine import add_framing, add_object, add_rig

SIDES = ["client", "hub"]


def _delete_rig(monkeypatch, node, name):
    """POST /delete_rig on this node's own database. Returns what the page says."""
    said = []
    with monkeypatch.context() as m:
        m.setattr(tools, "get_db", lambda: node.db)
        m.setattr(tools, "_", lambda text, **kw: text % kw if kw else text)
        m.setattr(tools, "flash", lambda text, kind: said.append((kind, text)))
        m.setattr(tools, "url_for", lambda *a, **kw: "/")
        rig = node.one(Rig, rig_name=name)
        with Flask("t").test_request_context("/delete_rig", method="POST",
                                             data={"rig_id": rig.id}):
            g.db_user = node.user
            tools.delete_rig.__wrapped__()
    node.db.expire_all()
    return said


def _synced(world):
    """Two computers and the hub, each with a rig with two framings and one without."""
    client, other = world.client(), world.client()
    rig = add_rig(client.db, client.uid, "Framed")
    add_rig(client.db, client.uid, "Bare")
    for name in ("M 1", "M 2"):
        obj = add_object(client.db, client.uid, name)
        add_framing(client.db, client.uid, name, object_record_uid=obj.record_uid,
                    rig_record_uid=rig.record_uid, rig_name="Framed", survey="old")
    for node in (client, other):
        world.run(node)
        _assert_settled(world, node)
    return client, other


@pytest.mark.parametrize("side", SIDES)
def test_a_rig_and_its_framings_go_everywhere(world, monkeypatch, side):
    client, other = _synced(world)
    said = _delete_rig(monkeypatch, client if side == "client" else world.hub, "Framed")
    assert said == [("success", "Rig deleted successfully. Deleted 2 saved framing(s) that used it.")]
    for node in (client, other):
        world.run(node)
    for node in (client, other):
        _assert_settled(world, node)
    for node in (world.hub, client, other):
        assert [r.rig_name for r in node.rows(Rig)] == ["Bare"]
        assert node.rows(SavedFraming) == []


@pytest.mark.parametrize("side", SIDES)
def test_a_framing_edited_later_elsewhere_stays_with_its_rig(world, monkeypatch, side):
    client, other = _synced(world)
    here, there = (client, world.hub) if side == "client" else (world.hub, client)
    _delete_rig(monkeypatch, here, "Framed")
    world.later()
    there.one(SavedFraming, object_name="M 1").survey = "edited later"
    there.commit()
    for _ in range(2):
        for node in (client, other):
            world.run(node)
    for node in (client, other):
        _assert_settled(world, node)
    for node in (world.hub, client, other):
        framing, = node.rows(SavedFraming)
        assert (framing.object_name, framing.survey) == ("M 1", "edited later")
        assert framing.rig_record_uid == node.one(Rig, rig_name="Framed").record_uid


@pytest.mark.parametrize("side", SIDES)
def test_a_rig_without_framings(world, monkeypatch, side):
    client, _other = _synced(world)
    said = _delete_rig(monkeypatch, client if side == "client" else world.hub, "Bare")
    assert said == [("success", "Rig deleted successfully.")]
    world.run(client)
    _assert_settled(world, client)
    for node in (world.hub, client):
        assert [r.rig_name for r in node.rows(Rig)] == ["Framed"]
        assert len(node.rows(SavedFraming)) == 2
