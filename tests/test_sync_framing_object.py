"""An object is deleted and added again on one side while the other saves a
framing for it: the framing goes to the new object, and later edits arrive."""
import pytest

from nova.models import AstroObject, SavedFraming
from tests.test_exposure_plan_reconcile import _assert_settled, world  # noqa: F401  (fixture)
from tests.test_sync_engine import add_framing, add_object

SIDES = ["client", "hub"]


def _start(world, framed):
    client, other = world.client(), world.client()
    obj = add_object(client.db, client.uid, "M 1")
    if framed:
        add_framing(client.db, client.uid, "M 1", object_record_uid=obj.record_uid, survey="old")
    for node in (client, other):
        world.run(node)
    return client, other


def _add_again(node):
    for row in [*node.rows(SavedFraming), *node.rows(AstroObject)]:
        node.db.delete(row)
    node.commit()
    return add_object(node.db, node.uid, "M 1")


def _save(node, survey):
    framing = node.one(SavedFraming, object_name="M 1")
    if framing is None:
        add_framing(node.db, node.uid, "M 1", survey=survey,
                    object_record_uid=node.one(AstroObject, object_name="M 1").record_uid)
        return
    framing.survey = survey
    node.commit()


def _settle(world, clients, survey):
    for _ in range(2):
        for node in clients:
            world.run(node)
    uids = set()
    for node in clients:
        _assert_settled(world, node)
    for node in (world.hub, *clients):
        obj, = node.rows(AstroObject)
        framing, = node.rows(SavedFraming)
        assert (framing.object_record_uid, framing.survey) == (obj.record_uid, survey)
        uids.add(obj.record_uid)
    assert len(uids) == 1


@pytest.mark.parametrize("framed", [False, True])
@pytest.mark.parametrize("side", SIDES)
def test_the_framing_moves_to_the_new_object(world, side, framed):
    client, other = _start(world, framed)
    here, there = (client, world.hub) if side == "client" else (world.hub, client)
    _add_again(here)
    world.later()
    _save(there, "first")
    _settle(world, (client, other), "first")
    for number, node in enumerate((client, other, world.hub)):      # and stays reachable
        _save(node, f"edit {number}")
        _settle(world, (client, other), f"edit {number}")


@pytest.mark.parametrize("newer", SIDES)
def test_a_framing_left_on_the_gone_object_by_an_older_version(world, newer):
    """As up to 7.5.0 left it: the hub's framing names an object that is gone, the
    client's the new one. The next save brings them together; the newer one stays."""
    client, other = _start(world, True)
    _settle(world, (client, other), "old")
    for node in (client, world.hub):
        framing = node.one(SavedFraming, object_name="M 1")
        if node is world.hub:
            framing.object_record_uid = "gone"
            node.commit()
    for node in ((client, world.hub) if newer == "hub" else (world.hub, client)):
        world.later()
        _save(node, f"saved on {'hub' if node is world.hub else 'client'}")
    _settle(world, (client, other), f"saved on {newer}")
