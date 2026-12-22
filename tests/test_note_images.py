"""Note images keep their address: through sync, a repair at startup, and a save.

Trix stores an image's address twice: in the visible <img>/<a>, and in the
figure's data-trix-attachment JSON, from which it rebuilds the image whenever
the note is edited. Nova up to 7.5.0 misread the second one when it sent a note,
so it arrived as nova-file-missing: while the picture still showed.
"""
import html
import json
import os
import re

import pytest
from sqlalchemy import text

from nova.models import AstroObject, JournalSession, Project
from nova.sync_engine import (
    FILE_TOKEN, FILE_TOKEN_MISSING, RICH_TEXT_COLUMNS, apply_download, apply_merge,
    canonicalize_text, export_changes, export_snapshot,
    move_replaced_files, note_image_name, plan_download, plan_merge,
)
from nova.note_images import (
    MISSING as NOTE_MISSING, NOTE_COLUMNS, keep_images, mend, repair_note_images,
)
from nova.sync_job import _both_sides_changed
from nova.sync_tracking import next_rev
from tests.test_sync_files import (  # noqa: F401  (hub, local: fixtures)
    JPG, PNG, PNG_ALT, add_object, hub, local, pull, push, seed_pairing, sha,
)

OLD_NAME = "note_img_aaaaaaaaaaaa.png"
OTHER = "note_img_bbbbbbbbbbbb.jpg"
B_PNG, B_JPG = note_image_name(sha(PNG), "png"), note_image_name(sha(JPG), "jpg")
MISSING = FILE_TOKEN_MISSING


def figure(url, src=None, href=None, link=None, caption="", w=2380, name="Shot.png",
           size=1023413, quote="&quot;"):
    """One image exactly as Trix writes it. `url`/`href` hidden, `src`/`link` shown."""
    data = {"contentType": "image/png"}
    if name is not None:
        data.update(filename=name, filesize=size)
    data.update(height=1544, href=href or url, url=url, width=w)
    hidden = html.escape(json.dumps(data, separators=(",", ":"), ensure_ascii=False),
                         quote=False).replace('"', quote)
    attrs = ('{&quot;caption&quot;:&quot;%s&quot;,&quot;presentation&quot;:&quot;gallery&quot;}'
             % html.escape(html.escape(caption)))
    src = src or url
    return (f'<figure data-trix-attachment="{hidden}" data-trix-content-type="image/png" '
            f'data-trix-attributes="{attrs}" class="attachment attachment--preview">'
            f'<a href="{link or src}"><img src="{src}" width="{w}" height="1544">'
            f'<figcaption class="attachment__caption">{html.escape(caption)}</figcaption>'
            f'</a></figure>')


def at(user, name):
    return f"/uploads/{user}/{name}"


def damaged(user="local", old=OLD_NAME, new=B_PNG, **kw):
    """What a sync up to 7.5.0 left behind: shown correctly, hidden address gone."""
    return figure(MISSING + old, src=at(user, new), href=at(user, old), **kw)


def resaved(user="local", old=OLD_NAME, **kw):
    """The same note after one more save in Trix: the shown address is gone too."""
    return figure(MISSING + old, src=MISSING + old, href=at(user, old),
                  link=at(user, old), **kw)


def addresses(note):
    """[(hidden url, hidden href, shown src, shown link)] of every image."""
    out = []
    for fig in re.findall(r"<figure.*?</figure>", note or "", re.S):
        data = json.loads(html.unescape(re.search(r'data-trix-attachment="([^"]*)"', fig)[1]))
        out.append((data["url"], data["href"], re.search(r'<img src="([^"]*)"', fig)[1],
                    re.search(r'<a href="([^"]*)"', fig)[1]))
    return out


def trix_save(note):
    """What Trix hands the server after load + save: every image from hidden data."""
    def rebuild(m):
        fig = m[0]
        data = json.loads(html.unescape(re.search(r'data-trix-attachment="([^"]*)"', fig)[1]))
        fig = re.sub(r'(<img src=")[^"]*', lambda x: x[1] + html.escape(data["url"]), fig)
        return re.sub(r'(<a href=")[^"]*', lambda x: x[1] + html.escape(data["href"]), fig)
    return re.sub(r"<figure.*?</figure>", rebuild, note, flags=re.S)


def good(user="local", name=B_PNG):
    return (at(user, name),) * 4


# --- 1. Sync, both directions ----------------------------------------------------------

FIELDS = [(m, c) for m, cols in RICH_TEXT_COLUMNS.items() for c in cols if c != "image_url"]


def _row(node, model, column, note):
    if model is AstroObject:
        row = add_object(node, "M 31")
    elif model is Project:
        row = Project(id="p1", user_id=node.uid, name="P")
        node.db.add(row)
    else:
        row = JournalSession(user_id=node.uid, external_id="s1", object_name="M 31",
                             date_utc=__import__("datetime").date(2026, 1, 2))
        node.db.add(row)
    setattr(row, column, note)
    node.commit()
    return row


def _note(node, model, column):
    node.db.expire_all()
    return getattr(node.db.query(model).filter_by(user_id=node.uid).one(), column)


@pytest.mark.parametrize("model,column", FIELDS, ids=lambda v: getattr(v, "__name__", v))
def test_every_note_field_arrives_with_both_addresses(hub, local, model, column):
    hub.put(OLD_NAME, PNG)
    _row(hub, model, column, "<div>a</div>" + figure(at("hub", OLD_NAME), caption="x"))
    seed_pairing(local, hub)
    pull(local, hub)
    note = _note(local, model, column)
    assert addresses(note) == [good()]
    assert local.read(B_PNG) == PNG
    assert addresses(trix_save(note)) == [good()]

    # And back: an edit here keeps both addresses on the hub.
    setattr(local.db.query(model).filter_by(user_id=local.uid).one(), column, note + "<div>b</div>")
    local.commit()
    push(local, hub)
    assert "<div>b</div>" in _note(hub, model, column)
    assert addresses(_note(hub, model, column)) == [good("hub")]


def test_several_images_captions_links_and_odd_characters(hub, local):
    hub.put(OLD_NAME, PNG)
    hub.put(OTHER, JPG)
    one = figure(at("hub", OLD_NAME), caption='H\u03b1 & "OIII" <2h> it\'s', name='Bild "1" & \u00e4.png')
    two = figure(at("hub", OTHER), name=None, link="https://example.org/a?b=1&amp;c=2",
                 href="https://example.org/a?b=1&c=2")
    source = f"<h1>T &amp; U</h1>{one}<div>mid &quot;q&quot;</div>{two}{one}<div>end</div>"
    _row(hub, Project, "framing_notes", source)
    seed_pairing(local, hub)
    pull(local, hub)
    note = _note(local, Project, "framing_notes")
    assert note == source.replace(at("hub", OLD_NAME), at("local", B_PNG)).replace(
        at("hub", OTHER), at("local", B_JPG))


@pytest.mark.parametrize("quote", ["&quot;", "&#34;"])
def test_both_ways_of_writing_a_quote(hub, quote):
    hub.put(OLD_NAME, PNG)
    wire, refs = canonicalize_text(hub.db, hub.user, Project, "goals",
                                   figure(at("hub", OLD_NAME), quote=quote), "p1",
                                   hub.instance_path)
    assert MISSING not in wire and wire.count(FILE_TOKEN) == 4 and len(refs) == 1


@pytest.mark.parametrize("url", [
    "https://example.org/uploads/bob/pic.jpg",
    "https://example.org/wp-content/uploads/2020/05/pic.jpg?w=300&amp;h=2",
    "http://192.0.2.1:8080/uploads/default/note_img_cccccccccccc.jpg",
    "//cdn.example.org/uploads/x/pic.jpg",
    "https://upload.wikimedia.org/a/b.jpg",
])
def test_an_image_from_another_host_is_left_alone(hub, local, url):
    shown = url
    note = figure(html.unescape(url), src=shown, name=None)
    _row(hub, Project, "goals", note)
    seed_pairing(local, hub)
    pull(local, hub)
    assert _note(local, Project, "goals") == note


def test_an_image_that_is_really_gone_stays_reported_as_missing(hub, local):
    hub.put(OTHER, JPG)
    _row(hub, Project, "goals", figure(at("hub", "note_img_dddddddddddd.png")) + figure(at("hub", OTHER)))
    seed_pairing(local, hub)
    payload = export_changes(hub.db, hub.user, 0, side="server", instance_path=hub.instance_path)
    assert [s["name"] for s in payload["skipped_files"]] == ["note_img_dddddddddddd.png"]
    pull(local, hub)
    note = _note(local, Project, "goals")
    assert MISSING not in note              # an ordinary broken link, in all four places
    assert addresses(note) == [good(name="note_img_dddddddddddd.png"), good(name=B_JPG)]


# --- 7.4.0 on the other side -------------------------------------------------------------

def _old_sender(payload, table="projects", column="framing_notes"):
    """The payload as 7.4.0 writes it: every hidden address reads as missing."""
    for record in payload["records"][table]:
        record[column] = re.sub(
            r'data-trix-attachment="[^"]*"',
            lambda m: re.sub(r"nova-file:[0-9a-f]{64}\.\w+", MISSING + OLD_NAME, m[0]),
            record[column] or "")
    return payload


def test_a_damaged_note_from_740_is_mended_on_arrival(hub, local):
    hub.put(OLD_NAME, PNG)
    _row(hub, Project, "framing_notes", figure(at("hub", OLD_NAME)))
    seed_pairing(local, hub)
    payload = _old_sender(export_changes(hub.db, hub.user, 0, side="server",
                                         instance_path=hub.instance_path))
    plan = plan_merge(local.db, local.user, payload, side="local", instance_path=local.instance_path)
    apply_merge(local.db, plan, user=local.user)
    local.commit()
    assert addresses(_note(local, Project, "framing_notes")) == [good()]


def _synced_pair(hub, local):
    """The same good note on both sides, nothing left to send."""
    hub.put(OLD_NAME, PNG)
    _row(hub, Project, "framing_notes", "<div>v1</div>" + figure(at("hub", OLD_NAME)))
    seed_pairing(local, hub)
    pull(local, hub)
    push(local, hub)
    assert addresses(_note(local, Project, "framing_notes")) == [good()]


def _saved_by_740(node, note):
    """A save on 7.4.0: a new rev and stamp, and no guard."""
    rev = next_rev(node.db.connection(), node.uid)
    node.db.execute(text("UPDATE projects SET framing_notes = :v, sync_rev = :r, "
                         "sync_changed_at = datetime('now', '+5 seconds')"), {"v": note, "r": rev})
    node.db.commit()
    node.db.expire_all()


def test_the_same_note_damaged_again_changes_nothing(hub, local):
    """A 7.4.0 hub re-sends a note this side has repaired: no write, no conflict."""
    _synced_pair(hub, local)
    before, rev = _note(local, Project, "framing_notes"), local.rev()
    payload = _old_sender(export_changes(hub.db, hub.user, 0, side="server",
                                         instance_path=hub.instance_path))
    plan = plan_merge(local.db, local.user, payload, side="local", instance_path=local.instance_path)
    assert plan.actions == [] and plan.conflicts == []
    assert _note(local, Project, "framing_notes") == before and local.rev() == rev
    mine = export_changes(local.db, local.user, 0, side="local", instance_path=local.instance_path)
    assert [c for c in _both_sides_changed(mine, payload, 0.0) if c["table"] == "projects"] == []


@pytest.mark.parametrize("side", ["server", "local"])
@pytest.mark.parametrize("words", ["<div>v1</div>", "<div>v2</div>"])
def test_a_newer_note_that_lost_its_image_keeps_the_receivers(hub, local, side, words):
    """A 7.4.0 copy was saved again, so even its shown address is gone."""
    _synced_pair(hub, local)
    node, other, user = (hub, local, "hub") if side == "server" else (local, hub, "local")
    start = other.rev()
    _saved_by_740(other, words + resaved(other.name))
    payload = export_changes(other.db, other.user, start, instance_path=other.instance_path,
                             side="local" if side == "server" else "server")
    assert MISSING in payload["records"]["projects"][0]["framing_notes"]
    plan = plan_merge(node.db, node.user, payload, side=side, instance_path=node.instance_path)
    result = apply_merge(node.db, plan, user=node.user)
    node.commit()
    note = _note(node, Project, "framing_notes")
    name = OLD_NAME if side == "server" else B_PNG
    assert words in note and addresses(note) == [good(user, name)]
    # Under the "changed" rev, so the side that lost it gets it back.
    assert result.r_changed is not None
    back = export_changes(node.db, node.user, result.r_changed - 1, instance_path=node.instance_path,
                          side=side)
    assert MISSING not in back["records"]["projects"][0]["framing_notes"]


def test_a_download_keeps_an_image_the_hub_lost(hub, local):
    _synced_pair(hub, local)
    _saved_by_740(hub, "<div>hub</div>" + resaved("hub"))
    os.remove(hub.upload_path(OLD_NAME))
    snapshot = export_snapshot(hub.db, hub.user, side="server", instance_path=hub.instance_path)
    plan = plan_download(local.db, local.user, snapshot, instance_path=local.instance_path)
    apply_download(local.db, plan, user=local.user)
    local.commit()
    move_replaced_files(local.db, plan, local.user, instance_path=local.instance_path)
    note = _note(local, Project, "framing_notes")
    assert "<div>hub</div>" in note and addresses(note) == [good()]
    assert local.read(B_PNG) == PNG         # and its file was not moved aside


# --- 4. The safety net on a save -----------------------------------------------------------

@pytest.mark.parametrize("model,column", FIELDS, ids=lambda v: getattr(v, "__name__", v))
def test_saving_a_damaged_note_keeps_its_image(local, model, column):
    note = "<div>a</div>" + damaged(caption="M 42 & co")
    row = _row(local, model, column, "")
    _raw(local, model, column, note)
    sent = trix_save(note).replace("<div>a</div>", "<div>edited</div>")
    assert MISSING + OLD_NAME in re.search(r'<img src="([^"]*)"', sent)[1]
    row = local.db.query(model).filter_by(user_id=local.uid).one()
    setattr(row, column, sent)
    local.commit()
    saved = _note(local, model, column)
    assert "<div>edited</div>" in saved and "M 42 &amp; co" in saved
    assert addresses(saved) == [good()]


def _raw(node, model, column, value):
    """Behind the ORM's back, as an older version would have left it."""
    node.db.execute(text(f"UPDATE {model.__tablename__} SET {column} = :v"), {"v": value})
    node.db.commit()
    node.db.expire_all()


def test_a_save_never_guesses_between_two_images(local):
    """Two pictures no detail tells apart: neither gets the other's file."""
    _row(local, Project, "goals", "")
    _raw(local, Project, "goals", figure(at("local", B_PNG), name=None) + figure(at("local", B_JPG), name=None))
    lost = resaved(old="note_img_eeeeeeeeeeee.png", name=None)
    local.db.query(Project).one().goals = lost
    local.commit()
    assert _note(local, Project, "goals") == lost


def test_a_pasted_picture_of_the_same_size_is_not_taken_for_the_lost_one(local):
    """No file name, no byte count: equal dimensions prove nothing."""
    _row(local, Project, "goals", "")
    _raw(local, Project, "goals", figure(at("local", B_PNG), name=None))
    lost = resaved(old="note_img_eeeeeeeeeeee.png", name=None)
    local.db.query(Project).one().goals = lost
    local.commit()
    assert _note(local, Project, "goals") == lost


def test_a_save_leaves_every_other_change_alone(local):
    _row(local, Project, "goals", figure(at("local", B_PNG)))
    for value in ("", None, "<div>image removed</div>", figure(at("local", B_JPG)), "nova-file-missing: is text"):
        local.db.query(Project).one().goals = value
        local.commit()
        assert _note(local, Project, "goals") == value


# --- 2 and 3. The repair at startup -----------------------------------------------------------

@pytest.fixture
def disk(local, monkeypatch):
    """The repair looks at `local`'s instance directory."""
    monkeypatch.setattr("nova.config.INSTANCE_PATH", local.instance_path)
    monkeypatch.setattr("nova.config.UPLOAD_FOLDER", os.path.join(local.instance_path, "uploads"))
    return local


def _store(node, note, column="framing_notes"):
    if node.db.query(Project).count() == 0:
        _row(node, Project, column, "")
    _raw(node, Project, column, note)


def _aside(node, name, data, stamp="20261110T083116Z"):
    folder = os.path.join(node.replaced_dir(), stamp)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, name), "wb") as handle:
        handle.write(data)


def _stamps(node):
    return node.db.execute(text("SELECT sync_rev, sync_changed_at FROM projects")).all() + [node.rev()]


@pytest.mark.parametrize("model,column", FIELDS, ids=lambda v: getattr(v, "__name__", v))
def test_the_repair_covers_every_note_field(disk, model, column):
    disk.put(B_PNG, PNG)
    _row(disk, model, column, "")
    _raw(disk, model, column, "<div>a &amp; b</div>" + damaged(caption="c"))
    assert repair_note_images(disk.db) == (1, 1, [])
    assert _note(disk, model, column) == "<div>a &amp; b</div>" + figure(at("local", B_PNG), caption="c")


def test_the_repair_knows_the_same_fields_as_sync():
    assert {(m, c) for m, cols in NOTE_COLUMNS.items() for c in cols} == set(FIELDS)
    assert NOTE_MISSING == FILE_TOKEN_MISSING


def test_the_repair_changes_only_addresses_and_only_once(disk):
    disk.put(B_PNG, PNG)
    disk.put(B_JPG, JPG)
    fine = figure(at("local", B_JPG), caption="fine")
    elsewhere = figure("https://example.org/uploads/x/a.jpg")
    linked = damaged(name=None).replace(f"&quot;href&quot;:&quot;{at('local', OLD_NAME)}",
                                        "&quot;href&quot;:&quot;https://example.org/page")
    note = f"<h1>&quot;T&quot;</h1>{damaged()}<div>x\n y</div>{fine}{elsewhere}{linked}<div>nova-file-missing: text</div>"
    _store(disk, note)
    before = _stamps(disk)
    assert repair_note_images(disk.db) == (2, 1, [])
    after = _note(disk, Project, "framing_notes")
    assert after == note.replace(MISSING + OLD_NAME, at("local", B_PNG)).replace(
        at("local", OLD_NAME), at("local", B_PNG))
    assert "https://example.org/page" in after
    assert _stamps(disk) == before                      # not an edit: nothing to send
    assert repair_note_images(disk.db) == (0, 0, [])
    assert _note(disk, Project, "framing_notes") == after


def test_a_dead_hidden_address_without_the_marker_is_repaired_too(disk):
    disk.put(B_PNG, PNG)
    _store(disk, figure(at("local", OLD_NAME), src=at("local", B_PNG)))
    assert repair_note_images(disk.db)[0] == 1
    assert addresses(_note(disk, Project, "framing_notes")) == [good()]


def test_a_visible_address_without_its_file_repairs_nothing(disk):
    _store(disk, damaged())
    assert repair_note_images(disk.db) == (0, 0, [("local", "projects", "P", "framing_notes", OLD_NAME)])
    assert _note(disk, Project, "framing_notes") == damaged()


def test_a_lost_image_is_proven_by_the_file_a_download_moved_aside(disk):
    disk.put(B_PNG, PNG)
    _aside(disk, OLD_NAME, PNG)
    _store(disk, "<div>t</div>" + resaved())
    assert repair_note_images(disk.db) == (1, 1, [])
    assert addresses(_note(disk, Project, "framing_notes")) == [good()]


def test_a_lost_image_whose_own_file_is_still_here_gets_it_back(disk):
    disk.put(OLD_NAME, PNG)
    _store(disk, resaved())
    assert repair_note_images(disk.db)[0] == 1
    assert addresses(_note(disk, Project, "framing_notes")) == [good(name=OLD_NAME)]


@pytest.mark.parametrize("why", ["nothing moved aside", "two different files moved aside",
                                 "its present file is gone", "its present file is another",
                                 "only another account has it"])
def test_without_proof_a_lost_image_is_only_reported(disk, why):
    if why != "its present file is gone":
        disk.put(B_PNG, PNG_ALT if why == "its present file is another" else PNG)
    if why == "only another account has it":
        os.makedirs(os.path.join(disk.instance_path, "uploads", "bob"))
        with open(os.path.join(disk.instance_path, "uploads", "bob", OLD_NAME), "wb") as handle:
            handle.write(PNG)
    elif why != "nothing moved aside":
        _aside(disk, OLD_NAME, PNG)
    if why.startswith("two"):
        _aside(disk, OLD_NAME, PNG_ALT, "20261113T000000Z")
    _store(disk, resaved())
    images, _notes, broken = repair_note_images(disk.db)
    assert images == 0 and [b[-1] for b in broken] == [OLD_NAME]
    assert _note(disk, Project, "framing_notes") == resaved()


def test_a_note_saved_while_the_repair_runs_is_not_overwritten(disk, monkeypatch):
    disk.put(B_PNG, PNG)
    _store(disk, damaged())
    import nova.note_images as note_images
    real = note_images.repair_text

    def repaired(text_, files):
        out = real(text_, files)
        _raw(disk, Project, "framing_notes", "<div>typed meanwhile</div>")
        return out
    monkeypatch.setattr(note_images, "repair_text", repaired)
    assert repair_note_images(disk.db)[:2] == (0, 0)
    assert _note(disk, Project, "framing_notes") == "<div>typed meanwhile</div>"


def test_repaired_notes_are_no_news_for_the_other_side(hub, disk):
    """Both repaired, one repaired, none repaired: a sync has nothing to do."""
    local = disk
    _synced_pair(hub, local)
    for here, there in ((False, True), (True, False), (True, True)):
        _raw(local, Project, "framing_notes", "<div>v1</div>" + (
            figure(at("local", B_PNG)) if here else damaged()))
        _raw(hub, Project, "framing_notes", "<div>v1</div>" + (
            figure(at("hub", OLD_NAME)) if there else damaged("hub", "note_img_ffffffffffff.png", OLD_NAME)))
        for sender, node, side in ((hub, local, "local"), (local, hub, "server")):
            payload = export_changes(sender.db, sender.user, 0, instance_path=sender.instance_path,
                                     side="server" if side == "local" else "local")
            assert MISSING not in payload["records"]["projects"][0]["framing_notes"]
            plan = plan_merge(node.db, node.user, payload, side=side, instance_path=node.instance_path)
            assert plan.actions == [] and plan.conflicts == []


def test_a_repair_then_an_edit_on_the_other_side(hub, disk):
    local = disk
    _synced_pair(hub, local)
    _raw(local, Project, "framing_notes", "<div>v1</div>" + damaged())
    assert repair_note_images(local.db)[0] == 1
    start = hub.rev()
    hub.db.query(Project).one().framing_notes = "<div>newer</div>" + figure(at("hub", OLD_NAME))
    hub.commit()
    payload = export_changes(hub.db, hub.user, start, side="server", instance_path=hub.instance_path)
    plan = plan_merge(local.db, local.user, payload, side="local", instance_path=local.instance_path)
    assert plan.conflicts == []
    apply_merge(local.db, plan, user=local.user)
    local.commit()
    note = _note(local, Project, "framing_notes")
    assert "newer" in note and addresses(note) == [good()]


def test_the_startup_hook_runs_once_at_a_time_and_never_raises(monkeypatch, capsys, db_session):
    import nova
    monkeypatch.setitem(nova.app.config, "TESTING", False)
    monkeypatch.delenv("NOVA_SKIP_STARTUP_BACKFILL", raising=False)
    for other in ("_backfill_integration_on_startup", "_repair_catalog_entries_on_startup"):
        monkeypatch.setattr(nova, other, lambda: None)
    runs = []

    def repair(_db):
        runs.append(1)
        nova._run_backfill_once_per_process()           # a second worker, meanwhile
        raise RuntimeError("disk")
    monkeypatch.setattr("nova.note_images.run_startup_repair", repair)
    nova._run_backfill_once_per_process()
    assert runs == [1]
    assert "note image repair failed" in capsys.readouterr().out


def test_an_embedded_picture_does_not_slow_the_reading_down(local):
    import time
    note = '<img src="data:image/png;base64,' + "ab//" * 500_000 + '">' + damaged()
    begin = time.perf_counter()
    canonicalize_text(local.db, local.user, Project, "goals", note, "p1", local.instance_path)
    mend(note), keep_images(note, note)
    assert time.perf_counter() - begin < 5
