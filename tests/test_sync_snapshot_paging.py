"""A download walks every table in pages, whatever its primary key looks like."""
import pytest

from nova.models import (
    AstroObject, Component, JournalSession, Location, Project, Rig, SavedFraming, SavedView,
    UserCustomFilter,
)
from nova.sync_client import SyncClient
from nova.sync_engine import PLAN_ORDER, export_snapshot, natural_key, TABLE_MODEL
from tests.test_exposure_plan_reconcile import _assert_settled, world  # noqa: F401  (fixture)
from tests.test_sync_engine import (
    add_filter, add_framing, add_location, add_object, add_project, add_rig, add_session, add_view,
)
from tests.test_sync_local_e2e import _TestSyncClient


def _keys(node):
    records = export_snapshot(node.db, node.user, side="local")["records"]
    return {table: sorted(natural_key(TABLE_MODEL[table], r) for r in rows)
            for table, rows in records.items() if table != "ui_prefs"}


def _page_size(world, size):
    world.mp.setattr(_TestSyncClient, "snapshot",
                     lambda self: SyncClient.snapshot(self, page_limit=size))


@pytest.mark.parametrize("size", [1, 2, 3, 500])
def test_every_table_arrives_whole(world, size):
    db, uid = world.hub.db, world.hub.uid
    # Not in id order, and ids that sort before "0" or look like a number.
    for i, pid in enumerate(["f00", "10", "9", "-dash", "0", "Zz", "a-b c"]):
        add_project(db, uid, pid, f"P{i}")
    for i in range(5):
        obj = add_object(db, uid, f"M {i}")
        add_framing(db, uid, f"M {i}", object_record_uid=obj.record_uid)
        add_location(db, uid, f"L{i}")
        add_rig(db, uid, f"R{i}")
        add_view(db, uid, f"V{i}")
        add_filter(db, uid, f"custom_{i}")
        add_session(db, uid, f"s{i}")
        db.add(Component(user_id=uid, kind="camera", name=f"C{i}"))
    world.hub.commit()
    tested = {Project, AstroObject, SavedFraming, Location, Rig, SavedView, UserCustomFilter,
              JournalSession, Component}
    assert {m.__tablename__ for m in PLAN_ORDER} - {m.__tablename__ for m in tested} == {"ui_prefs"}

    _page_size(world, size)
    client = world.client()
    world.run(client, "download")
    assert _keys(client) == _keys(world.hub)
    assert len(client.rows(Project)) == 7
    _assert_settled(world, client)


def test_501_projects(world):
    """One more than a page of the real size, for a download and for the first
    sync after an upgrade, which reads the projects the same way."""
    db, uid = world.hub.db, world.hub.uid
    db.add_all([Project(id=f"{i * 7919 % 501:04x}-p", user_id=uid, name=f"P{i}", status="In Progress")
                for i in range(501)])
    world.hub.commit()
    world.mp.setattr(_TestSyncClient, "snapshot", SyncClient.snapshot)
    client = world.client()
    world.run(client, "download")
    assert _keys(client) == _keys(world.hub) and len(client.rows(Project)) == 501
    _assert_settled(world, client)
