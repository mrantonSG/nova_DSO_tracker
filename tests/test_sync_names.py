"""Two records that want one name (nova/sync_engine.py, _settle_names).

A name is decided once, on the names as they will be after the apply, and the
server's record keeps it. The real job phases run against the real hub
blueprint (World), so what one side decides really travels to the other.
"""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

import nova.sync_engine as sync_engine
import nova.sync_job as sync_job
from nova.blueprints.sync_tokens import renamed_message
from nova.models import AstroObject, JournalSession, Location, Project, Rig, session_projects
from nova.sync_client import SyncClient
from nova.sync_engine import SyncRefused, export_snapshot, natural_key
from nova.sync_job import load_job
from tests.test_exposure_plan_reconcile import (  # noqa: F401  (world: fixture)
    HA, _assert_settled, _counts, world,
)
from tests.test_sync_edit_during_sync import STAGES, _sync_with
from tests.test_sync_engine import (
    add_location, add_object, add_project, add_rig, add_session,
)
from tests.test_sync_local_e2e import PNG, _TestSyncClient, _write_upload

NAME = {Project: "name", Rig: "rig_name", Location: "name"}
ADD = {Project: lambda node, name: add_project(node.db, node.uid, f"{node.user.username}-{name}", name),
       Rig: lambda node, name: add_rig(node.db, node.uid, name),
       Location: lambda node, name: add_location(node.db, node.uid, name)}
# Where a session names the record.
LINK = {Rig: ("rig_record_uid", "rig_name_snapshot"),
        Location: ("location_record_uid", "location_name")}
MODELS = [Project, Rig, Location]
SIDES = ["client", "hub"]


# --- Helpers -------------------------------------------------------------------

def _pair(world, model=Project, names="ABC"):
    """A client in sync with the hub: records A, B and C on both sides."""
    client = world.client()
    for name in names:
        row = ADD[model](client, name)
        if model in LINK:
            uid_col, text_col = LINK[model]
            add_session(client.db, client.uid, f"s-{name}",
                        **{uid_col: row.record_uid, text_col: name})
    client.commit()
    world.run(client)
    _assert_settled(world, client)
    return client


def _rename(node, model, old, new):
    setattr(node.one(model, **{NAME[model]: old}), NAME[model], new)
    node.commit()


def _swap(node, model, *cycle):
    """Each name moves on to the next, as a user does it: through a spare one."""
    _rename(node, model, cycle[-1], "spare")
    for old, new in reversed(list(zip(cycle, cycle[1:]))):
        _rename(node, model, old, new)
    _rename(node, model, "spare", cycle[0])


def _delete(node, model, name):
    row = node.one(model, **{NAME[model]: name})
    if model in LINK:
        uid_col, _text = LINK[model]
        for session in node.db.query(JournalSession).filter_by(**{uid_col: row.record_uid}):
            node.db.delete(session)
    node.db.delete(row)
    node.commit()


def _names(node, model=Project):
    return sorted(getattr(row, NAME[model]) for row in node.rows(model))


def _by_key(node, model):
    return {sync_engine.row_key(model, row): getattr(row, NAME[model]) for row in node.rows(model)}


def _by_id(node):
    return {p.id.split("-")[-1]: p.name for p in node.rows(Project)}


def _content(node):
    """Everything this account syncs, files by digest, without the stamps."""
    records = export_snapshot(node.db, node.user, side="local")["records"]
    return {table: {natural_key(sync_engine.TABLE_MODEL[table], r):
                    {k: v for k, v in r.items() if k != "sync_changed_at"} for r in rows}
            for table, rows in records.items()}


def _settle(world, client, model=Project):
    """Both sides equal, and the next sync has nothing to do. A rename's text
    copies in the sessions take one more round, as they always did."""
    if model in LINK:
        world.run(client)
    _assert_settled(world, client)
    assert _content(client) == _content(world.hub)
    for node in (client, world.hub):
        assert not [n for n in _names(node, model) if "(2) (2)" in n or "\0" in n]


def _told(client):
    """What the preview and the result say, as (table, old, new)."""
    job = load_job(client.uid)
    return [[(r["table"], r["old"], r["new"]) for r in job[part].get("renamed") or []]
            for part in ("summary", "result")]


def _node(world, client, side):
    return client if side == "client" else world.hub


# --- Both sides rename to one name -----------------------------------------------

@pytest.mark.parametrize("model", MODELS)
@pytest.mark.parametrize("on_hub,on_client", [("A", "B"), ("B", "A")])
def test_two_records_renamed_to_one_name(world, model, on_hub, on_client):
    client = _pair(world, model)
    _rename(world.hub, model, on_hub, "X")
    kept = world.hub.one(model, **{NAME[model]: "X"})
    kept_key = sync_engine.row_key(model, kept)
    _rename(client, model, on_client, "X")

    world.run(client)
    table = model.__tablename__
    assert _told(client) == [[(table, "X", "X (2)")]] * 2       # once in each
    for node in (client, world.hub):
        assert _names(node, model) == ["C", "X", "X (2)"]
        # The server's record keeps the name.
        assert sync_engine.row_key(model, node.one(model, **{NAME[model]: "X"})) == kept_key
    _settle(world, client, model)
    if model in LINK:
        # The sessions show the new names on both sides.
        for node in (client, world.hub):
            shown = {s.external_id: getattr(s, LINK[model][1]) for s in node.rows(JournalSession)}
            assert shown == {f"s-{on_hub}": "X", f"s-{on_client}": "X (2)", "s-C": "C"}


def test_sessions_image_and_plan_stay_with_their_project(world, tmp_path):
    client = _pair(world)
    root = str(tmp_path / "instance")
    for letter in "AB":
        project = client.one(Project, name=letter)
        _write_upload(root, client.user.username, f"{letter}.png", PNG + letter.encode())
        _write_upload(root, client.user.username, f"s{letter}.png", PNG + b"s" + letter.encode())
        project.final_image_file, project.exposure_plan = f"{letter}.png", HA.replace("6", str(ord(letter)))
        session = add_session(client.db, client.uid, f"s-{letter}", project_id=project.id,
                              session_image_file=f"s{letter}.png")
        client.db.execute(session_projects.insert().values(session_id=session.id,
                                                           project_id=project.id))
    client.commit()
    world.run(client)
    _settle(world, client)
    before = _content(client)
    assert all(r["__files__"]["final_image_file"] for k, r in before["projects"].items()
               if not k.endswith("C"))

    _rename(world.hub, Project, "A", "X")
    _rename(client, Project, "B", "X")
    world.run(client)
    _settle(world, client)
    after = _content(client)
    for projects in (before["projects"], after["projects"]):
        for record in projects.values():
            record.pop("name")
    assert after == before


# --- One side moves names around ----------------------------------------------------

@pytest.mark.parametrize("model", MODELS)
@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("cycle", ["AB", "ABC"])
def test_a_swap_arrives_as_it_was_made(world, model, side, cycle):
    client = _pair(world, model)
    node = _node(world, client, side)
    _swap(node, model, *cycle)
    want = _by_key(node, model)
    world.run(client)
    assert _told(client) == [[], []]
    _settle(world, client, model)
    assert _by_key(client, model) == want


@pytest.mark.parametrize("side", SIDES)
def test_a_chain_arrives_as_it_was_made(world, side):
    client = _pair(world)
    node = _node(world, client, side)
    _rename(node, Project, "B", "D")
    _rename(node, Project, "A", "B")
    world.run(client)
    assert _told(client) == [[], []]
    _settle(world, client)
    assert _by_id(client) == {"A": "B", "B": "D", "C": "C"}


def test_a_rename_without_a_collision_is_stored_as_received(world):
    """Not touched by any of this: the sender's stamp, and nothing comes back."""
    client = _pair(world)
    _rename(client, Project, "A", "Y")
    stamp = client.one(Project, name="Y").sync_changed_at
    assert _counts(world.run(client)) == [0, 1, 0, 0, 0, 0]
    assert abs((world.hub.one(Project, name="Y").sync_changed_at - stamp).total_seconds()) < 1
    _settle(world, client)


def test_a_suffix_given_by_hand_is_not_reported(world):
    client = _pair(world)
    _rename(world.hub, Project, "A", "A (2)")
    world.run(client)
    assert _told(client) == [[], []]
    assert _by_id(client)["A"] == "A (2)"


@pytest.mark.parametrize("model", MODELS)
def test_a_suffix_given_by_hand_with_a_new_record_is_not_reported(world, model):
    """The new record took the old name: nothing was used twice."""
    client = _pair(world, model)
    _rename(world.hub, model, "A", "A (2)")
    ADD[model](world.hub, "A")
    world.run(client)
    assert _told(client) == [[], []]
    assert _names(client, model) == ["A", "A (2)", "B", "C"]


# --- New records ----------------------------------------------------------------------

@pytest.mark.parametrize("model", MODELS)
@pytest.mark.parametrize("renamed", ["both new", *SIDES])
def test_a_new_record_with_a_name_the_other_side_uses(world, model, renamed):
    """`renamed`: the side that renamed A to X; the other one added a new X."""
    client = _pair(world, model)
    for side in SIDES:
        if side == renamed:
            _rename(_node(world, client, side), model, "A", "X")
        else:
            ADD[model](_node(world, client, side), "X")
    kept = sync_engine.row_key(model, world.hub.one(model, **{NAME[model]: "X"}))
    world.run(client)
    assert _told(client) == [[(model.__tablename__, "X", "X (2)")]] * 2
    _settle(world, client, model)
    # Never merged into one, and the server's keeps the name.
    assert _names(client, model) == (["A"] if renamed == "both new" else []) + ["B", "C", "X", "X (2)"]
    assert sync_engine.row_key(model, client.one(model, **{NAME[model]: "X"})) == kept


@pytest.mark.parametrize("model", MODELS)
@pytest.mark.parametrize("side", SIDES)
def test_deleted_and_added_again_keeps_its_name(world, model, side):
    client = _pair(world, model)
    node = _node(world, client, side)
    _delete(node, model, "A")
    if model is Project:
        add_project(node.db, node.uid, "again-A", "A")
    else:
        ADD[model](node, "A")
    world.run(client)
    assert _told(client) == [[], []]
    _settle(world, client, model)
    assert _names(client, model) == ["A", "B", "C"]


@pytest.mark.parametrize("side", SIDES)
def test_added_again_while_the_other_side_edited_the_old_one(world, side):
    """The edit beats the delete, so there are two: the server's keeps the name."""
    client = _pair(world)
    node = _node(world, client, side)
    other = world.hub if side == "client" else client
    _delete(node, Project, "A")
    add_project(node.db, node.uid, "again-N", "A")
    other.one(Project, name="A").goals = "edited"
    other.commit()
    world.run(client)
    _settle(world, client)
    old, new = ("A", "A (2)") if side == "client" else ("A (2)", "A")
    assert _by_id(client) == {"A": old, "N": new, "B": "B", "C": "C"}
    assert client.one(Project, name=old).goals == "edited"


# --- A record deleted and added again while something still points at the old one -----------------

def _in_use(world, model):
    """A client in sync: record A with a session that names it."""
    client = world.client()
    row = ADD[model](client, "A")
    links = ({"project_id": row.id} if model is Project else
             {LINK[model][0]: row.record_uid, LINK[model][1]: "A"})
    session = add_session(client.db, client.uid, "s-A", **links)
    if model is Project:
        session.projects = [row]
    client.commit()
    world.run(client)
    _assert_settled(world, client)
    return client


def _start_over(node, model):
    """The session and record A are deleted, and a new A is added."""
    node.db.delete(node.one(JournalSession, external_id="s-A"))
    node.db.delete(node.one(model, **{NAME[model]: "A"}))
    node.commit()
    if model is Project:
        add_project(node.db, node.uid, "again-A", "A")
    else:
        ADD[model](node, "A")


@pytest.mark.parametrize("old_client", [False, True])
@pytest.mark.parametrize("model", MODELS)
@pytest.mark.parametrize("side", SIDES)
def test_started_over_while_the_other_side_edited_the_session(world, model, side, old_client):
    """The edited session stays, and so does the record it names: the plan must
    see that, or the apply refuses it again and again (plan_stale)."""
    client = _in_use(world, model)
    if old_client:
        world.client_version("old")
    _start_over(_node(world, client, side), model)
    other = _node(world, client, "hub" if side == "client" else "client")
    other.one(JournalSession, external_id="s-A").notes = "edited later"
    other.commit()
    world.run(client)
    world.run(client)
    assert _names(world.hub, model) == ["A", "A (2)"]
    assert world.hub.one(JournalSession, external_id="s-A").notes == "edited later"
    if old_client:
        return              # one from before 7.5.1 is not told the new names
    assert _by_key(client, model) == _by_key(world.hub, model)
    if (model, side) != (Project, "hub"):
        # There the hub drops the session's link to the project it deleted, and
        # the client keeps it: an older gap, not a matter of names.
        _settle(world, client, model)


@pytest.mark.parametrize("model", MODELS)
def test_started_over_on_the_hub_while_an_object_becomes_one(world, model):
    """The client's new session gets the hub's object: that write leaves its link
    to the old record alone, so the old record is still in use."""
    client = _in_use(world, model)
    mine = add_object(client.db, client.uid, "M 1")
    old = client.one(model, **{NAME[model]: "A"})
    links = ({"project_id": old.id} if model is Project else
             {LINK[model][0]: old.record_uid, LINK[model][1]: "A"})
    session = add_session(client.db, client.uid, "s-new", object_name="M 1",
                          object_record_uid=mine.record_uid, **links)
    if model is Project:
        session.projects = [old]
    client.commit()
    add_object(world.hub.db, world.hub.uid, "M 1")
    _start_over(world.hub, model)
    for _ in range(2):
        world.run(client)
    session = client.one(JournalSession, external_id="s-new")
    assert session.object_record_uid == world.hub.rows(AstroObject)[0].record_uid
    _settle(world, client, model)


# --- Suffixes ------------------------------------------------------------------------------

def test_a_suffix_never_grows_and_stays_put(world):
    client = _pair(world)
    _rename(world.hub, Project, "A", "X (2)")
    _rename(client, Project, "B", "X (2)")
    world.run(client)
    _settle(world, client)
    assert _by_id(client) == {"A": "X (2)", "B": "X (3)", "C": "C"}
    for round_ in range(3):         # edits on either side leave the names alone
        client.one(Project, name="X (3)").goals = f"client {round_}"
        client.commit()
        world.hub.one(Project, name="X (2)").goals = f"hub {round_}"
        world.hub.commit()
        world.run(client)
        assert _told(client) == [[], []]
        _settle(world, client)
        assert _by_id(client) == {"A": "X (2)", "B": "X (3)", "C": "C"}


@pytest.mark.parametrize("name,plain", [
    ("M31 (2)", "M31"), ("M31 (9)", "M31"), ("M31 (2025) (2)", "M31 (2025)"),
    ("M31 (2025)", None), ("Refractor (80)", None), ("M31 (10)", None), ("M31 (1)", None), ("M31 (0)", None),
    ("M31 (02)", None), ("M31(2)", None), ("M31 (2) b", None), ("(2)", None), (" (2)", None),
])
def test_only_2_to_9_is_a_suffix(name, plain):
    assert sync_engine._plain_name(name) == (plain or name)


@pytest.mark.parametrize("model", [Project, Rig])
@pytest.mark.parametrize("name,second,third", [
    ("M31 (2025)", "M31 (2025) (2)", "M31 (2025) (3)"),
    ("Refractor (80)", "Refractor (80) (2)", "Refractor (80) (3)"),
    ("M31 (2)", "M31 (3)", "M31 (4)"),
])
def test_a_number_in_the_name_used_twice_and_by_three_computers(world, model, name, second, third):
    first = _pair(world, model)
    other = world.client()
    world.run(other)
    keys = {n: k for k, n in _by_key(first, model).items()}
    _rename(world.hub, model, "A", name)
    _rename(first, model, "B", name)
    world.run(first)
    assert _told(first) == [[(model.__tablename__, name, second)]] * 2
    _settle(world, first, model)
    want = {keys["A"]: name, keys["B"]: second, keys["C"]: "C"}
    assert _by_key(first, model) == want

    # A later collision on the name that already has a suffix.
    _rename(other, model, "C", second)
    world.run(other)
    assert _told(other) == [[(model.__tablename__, second, third)]] * 2
    want[keys["C"]] = third
    world.run(first)                # brings it to the first computer
    for round_ in range(3):         # repeated syncs, with an edit each time
        for client in (other, first):
            _settle(world, client, model)
            assert _by_key(client, model) == want
        row = first.one(model, **{NAME[model]: second})
        if model is Project:
            row.goals = f"round {round_}"
        else:
            row.f_ratio = 4.0 + round_
        first.commit()
        world.run(first)
        assert _told(first) == [[], []]
        world.run(other)
        assert _told(other) == [[], []]


@pytest.mark.parametrize("model", [Project, Rig])
@pytest.mark.parametrize("name,names", [
    ("M31 (2025)", ["M31 (2025)", "M31 (2025) (2)", "M31 (2025) (3)"]),
    ("M31 (2)", ["M31 (2)", "M31 (3)", "M31 (4)"]),
])
def test_three_computers_use_one_name_with_a_number(world, model, name, names):
    first = _pair(world, model)
    second = world.client()
    world.run(second)
    for node, old in ((world.hub, "A"), (first, "B"), (second, "C")):
        _rename(node, model, old, name)
    for client in (first, second, first):
        world.run(client)
    for client in (first, second):
        _settle(world, client, model)
        assert _names(client, model) == names


def test_three_computers_rename_to_one_name(world):
    first = _pair(world)
    second = world.client()
    world.run(second)
    _rename(world.hub, Project, "A", "X")
    _rename(first, Project, "B", "X")
    _rename(second, Project, "C", "X")
    for client in (first, second, first):
        world.run(client)
    for client in (first, second):
        _settle(world, client)
        assert _by_id(client) == {"A": "X", "B": "X (2)", "C": "X (3)"}


def test_twelve_records_with_one_name(world):
    """More than the nine suffixes that are taken off again: still one name each,
    and later syncs leave them alone."""
    clients = [world.client() for _ in range(11)]
    for number, node in enumerate([world.hub, *clients]):
        add_project(node.db, node.uid, f"p-{number}", "X")
    for _ in range(2):
        for client in clients:
            world.run(client)
    names = {row.id: row.name for row in world.hub.rows(Project)}
    assert sorted(names.values()) == sorted(["X"] + [f"X ({n})" for n in range(2, 13)])
    for client in clients:
        _settle(world, client)
    assert {row.id: row.name for row in world.hub.rows(Project)} == names


# --- A sync that broke off, and versions before this --------------------------------------------

def _stuck(world):
    """As up to 7.5.0: the push is on the hub, the pull failed every time."""
    client = _pair(world)
    _rename(world.hub, Project, "A", "X")
    _rename(client, Project, "B", "X")

    def broken(*_args, **_kwargs):
        raise RuntimeError("UNIQUE constraint failed: projects.user_id, projects.name")
    for _ in range(2):
        world.plan(client)
        with world.mp.context() as m:
            m.setattr(sync_job, "apply_merge", broken)
            with pytest.raises(RuntimeError):
                world.confirm(client)
        client.db.rollback()
    assert _by_id(world.hub) == {"A": "X", "B": "X (2)", "C": "C"}
    assert _by_id(client) == {"A": "A", "B": "X", "C": "C"}
    return client


@pytest.mark.parametrize("edited", [None, *SIDES])
def test_a_stuck_account_is_free_after_one_sync(world, edited):
    client = _stuck(world)
    if edited:
        _node(world, client, edited).db.get(Project, client.one(Project, name="X").id).goals = "edited"
        _node(world, client, edited).commit()
    world.run(client)
    assert _told(client) == [[("projects", "X", "X (2)")]] * 2
    _settle(world, client)
    assert _by_id(client) == {"A": "X", "B": "X (2)", "C": "C"}


def test_an_old_client_is_not_sent_a_name_it_cannot_take(world):
    """7.5.0 fails for good on a new record that comes back under another name."""
    client = _pair(world)
    add_project(world.hub.db, world.hub.uid, "hub-N", "X")
    add_project(client.db, client.uid, "client-O", "X")
    since = world.hub.rev()
    world.client_version("old")
    payload = sync_engine.export_changes(client.db, client.user,
                                         client.state().local_pushed_rev, side="local")
    hub = sync_job._client_for(client.db, client.user)
    answer = hub.push_plan(payload, 0.0)
    done = hub.push_apply(answer["session_id"], answer["fingerprint"])["result"]
    assert world.hub.one(Project, id="client-O").name == "X (2)"
    back = sync_engine.export_changes(world.hub.db, world.hub.user, since, side="server",
                                      exclude_revs=done["push_revs"])
    assert "projects" not in back["records"]


def _silently_different(world):
    """As up to 7.5.0: both sides added X, each calls the other's "X (2)", and
    no change is waiting on either side."""
    client = _pair(world)
    for node, names in ((client, ("X (2)", "X")), (world.hub, ("X", "X (2)"))):
        for key, name in zip("NO", names):
            node.db.execute(text(
                "INSERT INTO projects (id, user_id, name, status, sync_changed_at, sync_rev)"
                " VALUES (:i, :u, :n, 'In Progress', '2026-01-01 00:00:00.000000', 1)"),
                {"i": f"both-{key}", "u": node.uid, "n": name})
        node.commit()
    return client


def test_silently_different_names_get_no_worse(world):
    client = _silently_different(world)
    mine, theirs = _content(client), _content(world.hub)
    assert _counts(world.run(client)) == [0] * 6
    assert (_content(client), _content(world.hub)) == (mine, theirs)
    # The next edit of either one puts both right.
    world.hub.one(Project, id="both-N").goals = "edited"
    world.hub.commit()
    world.run(client)
    _settle(world, client)
    assert (_by_id(client)["N"], _by_id(client)["O"]) == ("X", "X (2)")


def test_download_repairs_silently_different_names(world):
    client = _silently_different(world)
    # Pages of the real size: more than one page of projects is not supported.
    world.mp.setattr(_TestSyncClient, "snapshot", SyncClient.snapshot)
    world.run(client, "download")
    _settle(world, client)
    assert (_by_id(client)["N"], _by_id(client)["O"]) == ("X", "X (2)")


# --- While a sync runs ---------------------------------------------------------------------------

@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("side", SIDES)
def test_a_rename_while_the_sync_runs(world, stage, side):
    """It lands or the sync stops; either way the next one brings both together."""
    client = _pair(world)
    changed, other = ("B", "A") if side == "client" else ("A", "B")
    _rename(_node(world, client, "hub" if side == "client" else "client"), Project, other, "X")
    node, refused = _node(world, client, side), []

    def change():
        try:
            _rename(node, Project, changed, "X")
        except IntegrityError:      # the push brought X: a name in use, as ever
            node.db.rollback()
            refused.append(True)
    _sync_with(world, client, stage, change)
    assert bool(refused) == (side == "hub" and stage != "planning")
    for _ in range(2):
        world.run(client)
    _settle(world, client)
    assert _names(client) == (["A", "C", "X"] if refused else ["C", "X", "X (2)"])


# --- The write -------------------------------------------------------------------------------------

@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("fail_at", [1, 2])
def test_a_failed_write_leaves_no_placeholder(world, side, fail_at):
    client = _pair(world)
    node, other = (client, world.hub) if side == "client" else (world.hub, client)
    since = other.rev()
    _swap(other, Project, "A", "B")
    payload = sync_engine.export_changes(other.db, other.user, since,
                                         side="server" if side == "client" else "local")
    before, rev = _content(node), node.rev()
    plan = sync_engine.plan_merge(node.db, node.user, payload,
                                  side="local" if side == "client" else "server")
    real, calls, parked = sync_engine._write_row, [], []

    def failing(db, conn, *args):
        parked.append(conn.execute(text(
            "SELECT count(*) FROM projects WHERE instr(name, char(0)) = 1")).scalar())
        calls.append(1)
        if len(calls) == fail_at:
            raise RuntimeError("disk full")
        return real(db, conn, *args)
    with world.mp.context() as m:
        m.setattr(sync_engine, "_write_row", failing)
        with pytest.raises(RuntimeError):
            sync_engine.apply_merge(node.db, plan, user=node.user)
    assert parked[0] == 2           # there were placeholders to leave behind
    node.db.rollback()
    assert (_content(node), node.rev()) == (before, rev)
    world.run(client)
    _settle(world, client)
    assert _by_id(client) == {"A": "B", "B": "A", "C": "C"}


def test_a_delete_that_does_not_happen_after_all_gives_nothing_away(world):
    """Its name went to another record: stop and plan again, never keep a placeholder."""
    client = _pair(world)
    since = client.rev()
    _delete(client, Project, "B")
    _rename(client, Project, "A", "B")
    payload = sync_engine.export_changes(client.db, client.user, since, side="local")
    hub = world.hub
    plan = sync_engine.plan_merge(hub.db, hub.user, payload, side="server")
    before, real = _content(hub), sync_engine._grouped_reference_counts

    def linked(db, uid, pairs):
        pairs = list(pairs)
        return {pair: 1 for pair in pairs} if len(pairs) == 1 else real(db, uid, pairs)
    with world.mp.context() as m:
        m.setattr(sync_engine, "_grouped_reference_counts", linked)
        with pytest.raises(SyncRefused) as refused:
            sync_engine.apply_merge(hub.db, plan, user=hub.user)
    assert refused.value.refusal.code == "plan_stale"
    hub.db.rollback()
    assert _content(hub) == before


def test_a_record_that_only_gets_a_name_keeps_its_own_files(world, tmp_path):
    """This side's copy is the newer one: the hub's image must not replace it."""
    client = _pair(world)
    root = str(tmp_path / "instance")
    mine, theirs = client.one(Project, name="B"), world.hub.one(Project, name="B")
    for node, row, data in ((client, mine, b"new"), (world.hub, theirs, b"old")):
        _write_upload(root, node.user.username, "b.png", PNG + data)
        row.final_image_file = "b.png"
    theirs.name = "Z"
    world.hub.commit()
    mine.name = "X"
    client.commit()
    _rename(world.hub, Project, "A", "X")
    payload = sync_engine.export_changes(world.hub.db, world.hub.user, 0, side="server")
    plan = sync_engine.plan_merge(client.db, client.user, payload, side="local")
    assert [(r.old, r.new) for r in plan.renames] == [("X", "X (2)")]
    assert plan.placements == [] and plan.files == []


# --- What the user reads --------------------------------------------------------------------------

@pytest.mark.parametrize("lang,want", [
    ("en", 'Project "X" is now called "X (2)": the name was used twice.'),
    ("de", "Projekt „X“ heißt jetzt „X (2)“: Der Name wurde doppelt verwendet."),
    ("fr", "Le projet « X » s'appelle désormais « X (2) » : le nom était utilisé deux fois."),
    ("es", "El proyecto «X» ahora se llama «X (2)»: el nombre se usaba dos veces."),
    ("zh", "项目“X”现在名为“X (2)”：该名称被使用了两次。"),
    ("ja", "プロジェクト「X」の名前は「X (2)」になりました。同じ名前が重複していたためです。"),
])
def test_the_message_in_every_language(client, lang, want):
    from flask_babel import force_locale
    from nova import app
    names = {"old": "X", "new": "X (2)"}
    with app.test_request_context(), force_locale(lang):
        lines = [renamed_message(dict(names, table=t)) for t in ("projects", "rigs", "locations")]
    assert lines[0] == want
    assert len(set(lines)) == 3 and all("X (2)" in line for line in lines)


def test_the_page_says_it_once_in_the_preview_and_once_in_the_result(client, db_session):
    from html import unescape
    import nova
    from nova.sync_engine import start_pairing, to_iso
    from nova.sync_job import clear_job, save_job
    from nova.sync_time import utc_now
    user = nova.get_or_create_db_user(db_session, "default")
    start_pairing(db_session, user, server_url="http://hub.local", account="a")
    db_session.commit()
    uid = user.id
    names = [{"table": t, "old": f"<{t}>", "new": f"<{t}> (2)"}
             for t in ("projects", "rigs", "locations")]
    zero = {"created": 0, "updated": 1, "deleted": 0}
    job = {"kind": "sync", "phase": "awaiting_confirmation", "start_token": "t",
           "created_at": to_iso(utc_now()), "heartbeat_at": to_iso(utc_now()),
           "expires_at": to_iso(utc_now().replace(year=utc_now().year + 1)),
           "summary": {"kind": "sync", "up": zero, "down": zero, "renamed": names,
                       "files": {"up": 0, "down": 0}}}
    try:
        for phase in ("awaiting_confirmation", "done"):
            save_job(uid, dict(job, phase=phase, toast_pending=phase == "done",
                               toast_at=to_iso(utc_now()),
                               result={"up": zero, "down": zero, "renamed": names}))
            html = client.get("/sync").get_data(as_text=True)
            assert "<projects>" not in html         # escaped
            for entry in names:
                assert unescape(html).count(renamed_line(entry)) == 1, phase
        assert "is now called" not in client.get("/sync").get_data(as_text=True)
    finally:
        clear_job(uid)


def renamed_line(entry):
    word = {"projects": "Project", "rigs": "Rig", "locations": "Location"}[entry["table"]]
    return f'{word} "{entry["old"]}" is now called "{entry["new"]}": the name was used twice.'
