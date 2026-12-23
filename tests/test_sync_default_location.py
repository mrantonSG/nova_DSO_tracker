"""The default location is stored by name. When the sync gives a location a
"(2)", the setting follows it, and no other setting is lost."""
import json

import pytest

from nova.models import Location, Project, Rig, UiPref
from tests.test_exposure_plan_reconcile import _assert_settled, world  # noqa: F401  (fixture)
from tests.test_sync_engine import add_location, add_project, add_rig
from tests.test_sync_moved_session import post
from tests.test_sync_names import _content

SIDES = ["client", "hub"]


def _choose(monkeypatch, node, location=None, order=None, **settings):
    """Choose a location in the header, sort the rigs, change other settings."""
    if location:
        post(monkeypatch, node, "core.set_location_api", json={"location": location})
    if order:
        post(monkeypatch, node, "tools.set_rig_sort_preference", json={"sort": order})
    if settings:
        row, = node.rows(UiPref)
        row.json_blob = json.dumps({**json.loads(row.json_blob), **settings})
        node.commit()


def _settings(node):
    row, = node.rows(UiPref)
    return json.loads(row.json_blob)


def _synced(world, monkeypatch):
    clients = world.client(), world.client()
    add_location(world.hub.db, world.hub.uid, "Site")
    _choose(monkeypatch, world.hub, "Site", "name-asc", altitude_threshold=20, imaging_criteria="old")
    _sync(world, *clients)
    return clients


def _sync(world, *clients):
    for _ in range(3):
        for node in clients:
            world.run(node)
    for node in clients:
        _assert_settled(world, node)
        assert _content(node) == _content(world.hub)


def _assert_all(world, clients, **settings):
    for node in (world.hub, *clients):
        got = _settings(node)
        assert {key: got.get(key) for key in settings} == settings, node.name
        assert node.one(Location, name=got["default_location"]) is not None


def _same_location(world, client):
    """Both add "Dup": the server's keeps the name, the computer's gets "(2)"."""
    mine = add_location(client.db, client.uid, "Dup").record_uid
    add_location(world.hub.db, world.hub.uid, "Dup")
    return mine


# Who chooses "Dup" and who changes something else, in this order. "Dup" is the
# location of the computer that chose it, so the setting must follow that one.
@pytest.mark.parametrize("steps,want", [
    # Only one side chose it.
    ([("client", dict(location="Dup"))], dict(default_location="Dup (2)", rig_sort="name-asc")),
    ([("hub", dict(location="Dup"))], dict(default_location="Dup", rig_sort="name-asc")),
    # Both did: the later one.
    ([("client", dict(location="Dup")), ("hub", dict(location="Dup"))], dict(default_location="Dup")),
    ([("hub", dict(location="Dup")), ("client", dict(location="Dup"))], dict(default_location="Dup (2)")),
    # Other settings changed later on the server: its settings are the newer ones.
    ([("client", dict(location="Dup")), ("hub", dict(order="fr-asc"))],
     dict(default_location="Site", rig_sort="fr-asc")),
    ([("client", dict(location="Dup", altitude_threshold=30)),
      ("hub", dict(location="Dup", order="fr-asc", imaging_criteria="new"))],
     dict(default_location="Dup", rig_sort="fr-asc", altitude_threshold=20, imaging_criteria="new")),
    # Several on both sides, later on the computer: its settings are the newer ones.
    ([("hub", dict(order="fr-asc", imaging_criteria="new")),
      ("client", dict(location="Dup", order="name-desc", altitude_threshold=30))],
     dict(default_location="Dup (2)", rig_sort="name-desc", altitude_threshold=30, imaging_criteria="old")),
    # A setting only one side has is never lost.
    ([("client", dict(location="Dup", mine=1)), ("hub", dict(location="Dup", theirs=1))],
     dict(default_location="Dup", mine=1, theirs=1)),
    ([("hub", dict(location="Dup", theirs=1)), ("client", dict(location="Dup", mine=1))],
     dict(default_location="Dup (2)", mine=1, theirs=1)),
])
def test_the_setting_follows_the_location_that_was_chosen(world, monkeypatch, steps, want):
    clients = _synced(world, monkeypatch)
    mine = _same_location(world, clients[0])
    for side, change in steps:
        world.later()
        _choose(monkeypatch, clients[0] if side == "client" else world.hub, **change)
    _sync(world, *clients)
    _assert_all(world, clients, **want)
    for node in (world.hub, *clients):
        assert node.one(Location, record_uid=mine).name == "Dup (2)"


def test_the_first_settings_of_an_account(world, monkeypatch):
    """The server has no settings yet: the computer's arrive as a new record."""
    client = world.client()
    mine = _same_location(world, client)
    _choose(monkeypatch, client, "Dup", "fr-asc")
    _sync(world, client)
    _assert_all(world, (client,), default_location="Dup (2)", rig_sort="fr-asc")
    assert world.hub.one(Location, record_uid=mine).name == "Dup (2)"


def test_an_old_client_keeps_its_own_name(world, monkeypatch):
    """It is not told the "(2)", so its setting must not name it either. (Its
    version is imitated by switching the features off.)"""
    client = _synced(world, monkeypatch)[0]
    _same_location(world, client)
    _choose(monkeypatch, client, "Dup")
    world.client_version("old")
    world.run(client)
    assert _settings(client)["default_location"] == "Dup"
    assert client.one(Location, name="Dup") is not None


@pytest.mark.parametrize("model,add", [
    (Rig, add_rig), (Project, lambda db, uid, name: add_project(db, uid, f"{uid}-{name}", name))],
    ids=["rig", "project"])
@pytest.mark.parametrize("later", SIDES)
def test_a_rig_or_project_with_a_number_changes_no_setting(world, monkeypatch, model, add, later):
    """The default location is called the same as the rig or project."""
    clients = _synced(world, monkeypatch)
    add_location(world.hub.db, world.hub.uid, "Dup")
    _choose(monkeypatch, world.hub, "Dup")
    _sync(world, *clients)
    for node in (clients[0], world.hub):
        add(node.db, node.uid, "Dup")
    here, there = (world.hub, clients[0]) if later == "client" else (clients[0], world.hub)
    _choose(monkeypatch, here, order="fr-asc", mine=1)
    world.later()
    _choose(monkeypatch, there, altitude_threshold=30)
    _sync(world, *clients)
    _assert_all(world, clients, default_location="Dup", mine=1, altitude_threshold=30)
    column = "rig_name" if model is Rig else "name"
    for node in (world.hub, *clients):
        assert sorted(getattr(r, column) for r in node.rows(model)) == ["Dup", "Dup (2)"]
