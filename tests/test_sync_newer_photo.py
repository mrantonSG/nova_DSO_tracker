"""One side changes a record, the other one its photo later. The later copy
stays, and so does its photo - also when the sync still writes something of the
older copy into it: a first hours plan, or the new name of its rig.
Real routes, real job phases, two computers."""
import io

import pytest

from nova import app
from nova.blueprints.sync_tokens import conflict_message
from nova.models import JournalSession, Project
from tests.test_exposure_plan_reconcile import world  # noqa: F401  (fixture)
from tests.test_sync_added_photo import (
    PNG, _assert_all, _row, _save, _state, _sync, _synced as _synced_photo,
)
from tests.test_sync_engine import add_project
from tests.test_sync_moved_session import _named, _rename, _synced as _synced_link, post

PLAN = '{"Ha": 420}'
# What the later side does with the photo: (there was one before, form, photo afterwards).
PHOTO = {"replaced": (b"first", dict(photo=b"newer"), b"newer"),
         "removed": (b"first", dict(remove=True), None),
         "added": (None, dict(photo=b"newer"), b"newer")}
ORDERS = {"planner_first": (0, 1), "planner_last": (1, 0)}


def _save_plan(monkeypatch, node, hours="7", goals=None):
    """Save the project form with a target for Ha."""
    row = _row(node, "project")
    post(monkeypatch, node, "projects.project_detail", row.id, form={
        "name": "P", "status": "In Progress", "goals": goals or row.goals or "",
        "exposure_plan_present": "1", "plan_target_Ha": hours})


def _plans(world, clients):
    return [_row(node, "project").exposure_plan for node in (world.hub, *clients)]


def _lines(summary):
    with app.test_request_context("/"):
        return [conflict_message(entry) for entry in summary["conflicts"]]


# --- Projects: the first hours plan ----------------------------------------------

@pytest.mark.parametrize("goals", [None, "from the computer"], ids=["plan", "plan+text"])
@pytest.mark.parametrize("change", PHOTO)
def test_plan_on_the_computer_photo_on_the_server(world, monkeypatch, change, goals):
    before, form, photo = PHOTO[change]
    clients = _synced_photo(world, monkeypatch, "project", photo=before)
    _save_plan(monkeypatch, clients[0], goals=goals)
    world.later()
    _save(monkeypatch, world.hub, "project", text="from the server", **form)
    summary = world.run(clients[0])
    assert _lines(summary) == [
        "P — server version kept, with the hours plan from this computer"]
    _sync(world, *clients)
    _assert_all(world, clients, "project", "from the server", photo)
    assert _plans(world, clients) == [PLAN] * 3


@pytest.mark.parametrize("goals", [None, "from the server"], ids=["plan", "plan+text"])
@pytest.mark.parametrize("change", PHOTO)
def test_plan_on_the_server_photo_on_the_computer(world, monkeypatch, change, goals):
    before, form, photo = PHOTO[change]
    clients = _synced_photo(world, monkeypatch, "project", photo=before)
    _save_plan(monkeypatch, world.hub, goals=goals)
    world.later()
    _save(monkeypatch, clients[0], "project", text="from the computer", **form)
    summary = world.run(clients[0])
    assert _lines(summary) == [
        "P — this computer's version kept, with the hours plan from the server"]
    _sync(world, *clients)
    _assert_all(world, clients, "project", "from the computer", photo)
    assert _plans(world, clients) == [PLAN] * 3


@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize("change", PHOTO)
def test_plan_on_one_computer_photo_on_the_other(world, monkeypatch, change, order):
    before, form, photo = PHOTO[change]
    clients = _synced_photo(world, monkeypatch, "project", photo=before)
    _save_plan(monkeypatch, clients[0])
    world.later()
    _save(monkeypatch, clients[1], "project", text="later", **form)
    _sync(world, *(clients[i] for i in ORDERS[order]))
    _assert_all(world, clients, "project", "later", photo)
    assert _plans(world, clients) == [PLAN] * 3


def test_plan_added_after_the_photo(world, monkeypatch):
    """The plan is then the later change. A photo the computer never had still arrives."""
    clients = _synced_photo(world, monkeypatch, "project")
    _save(monkeypatch, world.hub, "project", photo=b"newer")
    world.later()
    _save_plan(monkeypatch, clients[0], goals="later")
    assert _lines(world.run(clients[0])) == ["P — this computer's version kept"]
    _sync(world, *clients)
    _assert_all(world, clients, "project", "later", b"newer")
    assert _plans(world, clients) == [PLAN] * 3


def test_both_have_a_plan_or_an_emptied_one(world, monkeypatch):
    """Nothing of the older copy is used, so the message does not name a plan."""
    clients = _synced_photo(world, monkeypatch, "project", photo=b"first")
    _save_plan(monkeypatch, clients[0], hours="5")
    world.later()
    _save_plan(monkeypatch, world.hub)
    _save(monkeypatch, world.hub, "project", photo=b"newer")
    assert _lines(world.run(clients[0])) == ["P — server version kept"]
    _sync(world, *clients)
    _assert_all(world, clients, "project", "", b"newer")
    assert _plans(world, clients) == [PLAN] * 3

    add_project(world.hub.db, world.hub.uid, "p2", "Q")
    world.hub.commit()
    _sync(world, *clients)
    clients[0].one(Project, id="p2").exposure_plan = "{}"       # a target set and removed
    world.later()
    world.hub.one(Project, id="p2").goals = "server"
    world.hub.commit()
    assert _lines(world.run(clients[0])) == ["Q — server version kept"]


def test_the_older_photo_is_not_even_sent(world, monkeypatch):
    clients = _synced_photo(world, monkeypatch, "project", photo=b"first")
    _save_plan(monkeypatch, clients[0])
    world.later()
    _save(monkeypatch, world.hub, "project", text="server", photo=b"newer")
    files = world.plan(clients[0])["summary"]["files"]
    assert (files["up"], files["up_place"]) == (0, 0)


@pytest.mark.parametrize("plan_on", ["server", "nowhere"])
@pytest.mark.parametrize("later", ["server", "computer"])
@pytest.mark.parametrize("change", PHOTO)
def test_a_computer_that_does_not_know_hours_plans(world, monkeypatch, change, later, plan_on):
    before, form, photo = PHOTO[change]
    clients = _synced_photo(world, monkeypatch, "project", photo=before)
    world.client_version("old")
    if plan_on == "server":
        _save_plan(monkeypatch, world.hub)
        world.later()
    if later == "server":
        _save(monkeypatch, clients[0], "project", text="earlier")
        world.later()
        _save(monkeypatch, world.hub, "project", text="later", **form)
    else:
        _save(monkeypatch, world.hub, "project", text="earlier")
        world.later()
        _save(monkeypatch, clients[0], "project", text="later", **form)
    kept = {"server": "P — server version kept", "computer": "P — this computer's version kept"}
    assert _lines(world.run(clients[0])) == [kept[later]]
    for node in (*clients, *clients):
        world.run(node)
    for node in (world.hub, *clients):
        assert _state(node, "project") == ("later", photo), node.name
    assert _row(world.hub, "project").exposure_plan == (PLAN if plan_on == "server" else None)


# --- Sessions: the rig or location gets another name ------------------------------

def _save_session(monkeypatch, node, usable, photo=None, remove=False):
    row = node.one(JournalSession, external_id="s0")
    form = {"session_date": "2026-01-02", "general_notes_problems_learnings": row.notes or "",
            "location_name": row.location_name or "", "light_usable": usable}
    if row.rig_record_uid:
        form["rig_id_snapshot"] = _named(node, "rig", row.rig_name_snapshot).id
    if photo:
        form["session_image"] = (io.BytesIO(PNG + photo), "photo.png")
    if remove:
        form["delete_session_image"] = "1"
    post(monkeypatch, node, "journal.journal_edit", row.id, form=form)


@pytest.mark.parametrize("renamed_on", ["computer", "server"])
@pytest.mark.parametrize("change", PHOTO)
@pytest.mark.parametrize("kind", ["rig", "location"])
def test_renamed_and_a_newer_session_photo(world, monkeypatch, kind, change, renamed_on):
    """The older copy of the session (its usable subs changed) comes with the
    new name of its rig: only the name reaches the newer copy."""
    import nova.sync_engine as sync_engine
    before, form, photo = PHOTO[change]
    clients = _synced_link(world, kind)
    if before:
        _save_session(monkeypatch, clients[0], "1", photo=before)
        _sync(world, *clients)
    older, newer = ((clients[0], world.hub) if renamed_on == "computer"
                    else (world.hub, clients[0]))
    _save_session(monkeypatch, older, "5")
    _rename(monkeypatch, older, kind, "B", "New")
    world.later()
    _save_session(monkeypatch, newer, "9", **form)
    _sync(world, *clients)
    for node in (world.hub, *clients):
        row = node.one(JournalSession, external_id="s0")
        assert '"light_usable": 9' in row.custom_filter_data, node.name
        assert (row.rig_name_snapshot if kind == "rig" else row.location_name) == "New"
        data = None
        if row.session_image_file:
            with open(f"{sync_engine.UPLOAD_FOLDER}/{node.user.username}/{row.session_image_file}",
                      "rb") as handle:
                data = handle.read()[len(PNG):]
        assert data == photo, node.name
