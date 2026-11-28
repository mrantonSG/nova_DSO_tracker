"""Startup repair of the shipped ABELL 21 / NGC 5985 entries (nova/data_repairs.py).

The PN A66 21 constants are checked against the captured SIMBAD answer
(tests/fixtures/simbad/query_object_harvard_pn_a66_21.xml), recomputed with the
same code paths and rounding as the mass lookup; nothing is typed in here.
"""

import os
import stat

import astropy.units as u
import pytest
import yaml
from astropy.coordinates import SkyCoord, get_constellation
from astropy.io.votable import parse_single_table

import nova
from modules import nova_data_fetcher
from nova import (
    _repair_catalog_entries_on_startup, _run_backfill_once_per_process, app,
)
from nova import data_repairs as dr
from nova.models import AstroObject, DbUser

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "simbad",
                       "query_object_harvard_pn_a66_21.xml")

# The wrong position as it sits in real databases (float noise included).
NOISY_RA = 0.34409600000000007
NOISY_DEC = 28.694579999999995
WRONG_FIELDS = {"type": "ClG", "constellation": "And", "magnitude": "14.4",
                "size": "18.94", "sb": "20.52"}


# --- constants come from the fixture ------------------------------------------

def test_constants_match_values_recomputed_from_fixture():
    table = parse_single_table(FIXTURE).to_table()
    name = "PN A66 21"
    ra_hours = float(table["ra"][0]) / 15.0
    dec_deg = float(table["dec"][0])
    constellation = get_constellation(
        SkyCoord(ra=ra_hours * u.hourangle, dec=dec_deg * u.deg), short_name=True)
    magnitude = str(round(float(
        nova_data_fetcher.magnitude_from_simbad_table(table, name)), 2))
    size = str(round(float(
        nova_data_fetcher.angular_size_from_simbad_table(table, name)["value"]), 2))
    # SB from the rounded magnitude and size, as mass_lookup._surface_brightness does.
    sb = str(round(float(nova_data_fetcher.calculate_surface_brightness(
        float(magnitude), float(size))), 2))

    assert dr.PN_A66_21_RA_HOURS == ra_hours
    assert dr.PN_A66_21_DEC_DEG == dec_deg
    assert dr.PN_A66_21_CONSTELLATION == str(constellation)
    assert dr.PN_A66_21_TYPE == nova_data_fetcher.object_type_from_simbad_table(table, name)
    assert dr.PN_A66_21_MAGNITUDE == magnitude
    assert dr.PN_A66_21_SIZE == size
    assert dr.PN_A66_21_SB == sb


# --- helpers -------------------------------------------------------------------

def _user(db, name):
    user = DbUser(username=name)
    db.add(user)
    db.commit()
    return user


def _obj(db, user, object_name, ra, dec, **fields):
    values = dict(WRONG_FIELDS) if dr.object_key(object_name) == "ABELL21" else {}
    values.update(fields)
    obj = AstroObject(user_id=user.id, object_name=object_name, ra_hours=ra, dec_deg=dec,
                      **values)
    db.add(obj)
    db.commit()
    return obj


def _row(db, obj_id):
    db.expire_all()
    return db.get(AstroObject, obj_id)


def _assert_repaired(row):
    assert row.ra_hours == dr.PN_A66_21_RA_HOURS
    assert row.dec_deg == dr.PN_A66_21_DEC_DEG
    assert row.constellation == dr.PN_A66_21_CONSTELLATION
    assert row.type == dr.PN_A66_21_TYPE
    assert row.magnitude == dr.PN_A66_21_MAGNITUDE
    assert row.size == dr.PN_A66_21_SIZE
    assert row.sb == dr.PN_A66_21_SB


# --- database: ABELL 21 ----------------------------------------------------------

def test_wrong_position_with_float_noise_is_repaired_for_every_user(db_session):
    a, b = _user(db_session, "ra"), _user(db_session, "rb")
    oa = _obj(db_session, a, "ABELL 21", NOISY_RA, NOISY_DEC, common_name="Medusa Nebula")
    ob = _obj(db_session, b, "ABELL 21", 0.344096, 28.69458)

    repaired = dr.repair_database(db_session)

    assert {(r["username"], r["object_name"]) for r in repaired} == {
        ("ra", "ABELL 21"), ("rb", "ABELL 21")}
    for obj_id in (oa.id, ob.id):
        _assert_repaired(_row(db_session, obj_id))
    assert _row(db_session, oa.id).common_name == "Medusa Nebula"  # not part of the fix


@pytest.mark.parametrize("name", ["ABELL21", "Abell 21", "abell  21", " ABELL 21 "])
def test_object_id_is_matched_case_and_space_insensitive(db_session, name):
    obj = _obj(db_session, _user(db_session, "rn"), name, NOISY_RA, NOISY_DEC)
    assert len(dr.repair_database(db_session)) == 1
    _assert_repaired(_row(db_session, obj.id))


@pytest.mark.parametrize("ra, dec", [
    (0.344096 + 2e-5, 28.69458),        # RA just outside 1e-5 h
    (0.344096, 28.69458 + 2e-4),        # Dec just outside 1e-4 deg
    (7.484086018172001, 13.24682987644),  # already PN A66 21
    (0.5, 30.0),                        # moved by the user
])
def test_rows_with_another_position_are_left_completely_untouched(db_session, ra, dec):
    obj = _obj(db_session, _user(db_session, "ru"), "ABELL 21", ra, dec)
    before = {c: getattr(obj, c) for c in
              ("ra_hours", "dec_deg", "type", "constellation", "magnitude", "size", "sb",
               "sync_rev", "sync_changed_at")}

    assert dr.repair_database(db_session) == []

    row = _row(db_session, obj.id)
    assert {c: getattr(row, c) for c in before} == before


def test_tolerance_edges_still_match(db_session):
    user = _user(db_session, "rt")
    inside = _obj(db_session, user, "ABELL 21", 0.344096 + 0.9e-5, 28.69458 - 0.9e-4)
    assert len(dr.repair_database(db_session)) == 1
    _assert_repaired(_row(db_session, inside.id))


def test_other_objects_near_the_wrong_position_are_not_touched(db_session):
    user = _user(db_session, "ro")
    for name in ("ABELL 210", "ABELL 2", "PN A66 21"):
        _obj(db_session, user, name, NOISY_RA, NOISY_DEC, type="ClG")
    assert dr.repair_database(db_session) == []


def test_second_run_changes_nothing(db_session):
    user = _user(db_session, "ri")
    a = _obj(db_session, user, "ABELL 21", NOISY_RA, NOISY_DEC)
    n = _obj(db_session, user, "NGC 5985", 15.66, 59.33, common_name="Leo Triplet")
    assert len(dr.repair_database(db_session)) == 2
    after_first = [(r.ra_hours, r.dec_deg, r.type, r.common_name)
                   for r in (_row(db_session, a.id), _row(db_session, n.id))]

    assert dr.repair_database(db_session) == []
    assert [(r.ra_hours, r.dec_deg, r.type, r.common_name)
            for r in (_row(db_session, a.id), _row(db_session, n.id))] == after_first


def test_repair_leaves_sync_stamps_alone(db_session):
    obj = _obj(db_session, _user(db_session, "rs"), "ABELL 21", NOISY_RA, NOISY_DEC)
    rev, stamp = obj.sync_rev, obj.sync_changed_at
    dr.repair_database(db_session)
    row = _row(db_session, obj.id)
    assert (row.sync_rev, row.sync_changed_at) == (rev, stamp)


def test_reported_changes_name_old_and_new_values(db_session):
    _obj(db_session, _user(db_session, "rc"), "ABELL 21", NOISY_RA, NOISY_DEC)
    (r,) = dr.repair_database(db_session)
    assert r["changes"]["ra_hours"] == (NOISY_RA, dr.PN_A66_21_RA_HOURS)
    assert r["changes"]["type"] == ("ClG", dr.PN_A66_21_TYPE)


# --- database: NGC 5985 ----------------------------------------------------------

@pytest.mark.parametrize("name, expected", [
    ("Leo Triplet", "Draco Triplet"),
    ("leo triplet", "leo triplet"),
    ("Leo Triplet ", "Leo Triplet "),
    ("Draco Triplet", "Draco Triplet"),
    ("My galaxy", "My galaxy"),
    (None, None),
])
def test_ngc5985_name_replaced_only_on_exact_match(db_session, name, expected):
    obj = _obj(db_session, _user(db_session, "rg"), "NGC 5985", 15.66, 59.33,
               common_name=name, type="SBbc")
    dr.repair_database(db_session)
    row = _row(db_session, obj.id)
    assert row.common_name == expected
    assert (row.ra_hours, row.dec_deg, row.type) == (15.66, 59.33, "SBbc")


def test_leo_triplet_on_other_objects_is_kept(db_session):
    user = _user(db_session, "rl")
    m66 = _obj(db_session, user, "M 66", 11.34, 12.99, common_name="Leo Triplet")
    assert dr.repair_database(db_session) == []
    assert _row(db_session, m66.id).common_name == "Leo Triplet"


# --- config_default.yaml ---------------------------------------------------------

# Shape of an older instance/configs/config_default.yaml (synthetic values).
LEGACY_YAML = """\
altitude_threshold: 20
default_location: Home
locations:
  Home:
    lat: 1.0
    lon: 2.0
    timezone: UTC
objects:
- DEC: '59.33200469074'
  Magnitude: 14.22
  Name: Leo Triplet
  Object: NGC 5985
  Project: None
  RA: '15.660292937282668'
  SB: 17.26
  Size: 4.57
  Type: SBbc
- DEC: '28.694579999999995'
  Magnitude: 14.4
  Name: Medusa Nebula
  Object: Abell 21
  Project: none
  RA: '0.34409600000000007'
  SB: 20.52
  Size: 18.94
  Type: ClG
- DEC: '11.0'
  Magnitude: 9.0
  Name: Leo Triplet
  Object: M66
  RA: '11.3'
  SB: 12.0
  Size: 9.0
  Type: Sb
"""

# Shape of the current template format (synthetic wrong values).
TEMPLATE_YAML = """\
objects:
- Object: ABELL21
  Common Name: Medusa Nebula
  RA (hours): 0.34409600000000007
  DEC (degrees): 28.694579999999995
  Type: ClG
  Constellation: And
  Magnitude: '14.4'
  Size: '18.94'
  SB: '20.52'
  description_text: 'Also known as Abell 21. Note: a colon here
    and a second line: with one too.'
- Object: NGC5985
  Common Name: Leo Triplet
  RA (hours): 15.660292937282668
  DEC (degrees): 59.33200469074
  Type: SBbc
  Constellation: Dra
"""


def _changed_lines(old, new):
    old_lines, new_lines = old.splitlines(), new.splitlines()
    assert len(old_lines) == len(new_lines)
    return [(o, n) for o, n in zip(old_lines, new_lines) if o != n]


def test_legacy_yaml_only_target_values_change():
    new, repaired = dr.repair_yaml_text(LEGACY_YAML)

    assert _changed_lines(LEGACY_YAML, new) == [
        ("  Name: Leo Triplet", "  Name: Draco Triplet"),
        ("- DEC: '28.694579999999995'", f"- DEC: '{dr.PN_A66_21_DEC_DEG!r}'"),
        ("  Magnitude: 14.4", f"  Magnitude: {dr.PN_A66_21_MAGNITUDE}"),
        ("  RA: '0.34409600000000007'", f"  RA: '{dr.PN_A66_21_RA_HOURS!r}'"),
        ("  SB: 20.52", f"  SB: {dr.PN_A66_21_SB}"),
        ("  Size: 18.94", f"  Size: {dr.PN_A66_21_SIZE}"),
        ("  Type: ClG", f"  Type: {dr.PN_A66_21_TYPE}"),
    ]
    assert [r["object_name"] for r in repaired] == ["NGC 5985", "Abell 21"]
    # No Constellation key in this format: none is added (seeding computes it).
    assert "Constellation" not in new
    data = yaml.safe_load(new)["objects"]
    assert float(data[1]["RA"]) == dr.PN_A66_21_RA_HOURS
    assert float(data[1]["DEC"]) == dr.PN_A66_21_DEC_DEG
    assert data[2]["Name"] == "Leo Triplet"  # M66 keeps its name


def test_template_yaml_only_target_values_change():
    new, _ = dr.repair_yaml_text(TEMPLATE_YAML)

    assert _changed_lines(TEMPLATE_YAML, new) == [
        ("  RA (hours): 0.34409600000000007", f"  RA (hours): {dr.PN_A66_21_RA_HOURS!r}"),
        ("  DEC (degrees): 28.694579999999995", f"  DEC (degrees): {dr.PN_A66_21_DEC_DEG!r}"),
        ("  Type: ClG", "  Type: PN"),
        ("  Constellation: And", f"  Constellation: {dr.PN_A66_21_CONSTELLATION}"),
        ("  Magnitude: '14.4'", f"  Magnitude: '{dr.PN_A66_21_MAGNITUDE}'"),
        ("  Size: '18.94'", f"  Size: '{dr.PN_A66_21_SIZE}'"),
        ("  SB: '20.52'", f"  SB: '{dr.PN_A66_21_SB}'"),
        ("  Common Name: Leo Triplet", "  Common Name: Draco Triplet"),
    ]
    first = yaml.safe_load(new)["objects"][0]
    assert first["RA (hours)"] == dr.PN_A66_21_RA_HOURS
    assert first["Magnitude"] == dr.PN_A66_21_MAGNITUDE


def test_yaml_entry_with_another_position_is_left_alone():
    moved = LEGACY_YAML.replace("RA: '0.34409600000000007'", "RA: '0.5'")
    new, repaired = dr.repair_yaml_text(moved)
    assert [r["object_name"] for r in repaired] == ["NGC 5985"]
    assert "Type: ClG" in new and "Magnitude: 14.4" in new


def test_yaml_crlf_line_endings_are_kept():
    crlf = LEGACY_YAML.replace("\n", "\r\n")
    new, repaired = dr.repair_yaml_text(crlf)
    assert len(repaired) == 2
    assert new.count("\r\n") == crlf.count("\r\n")
    assert "\n" not in new.replace("\r\n", "")


def test_yaml_file_repaired_in_place_then_idempotent(tmp_path):
    path = tmp_path / "config_default.yaml"
    path.write_text(LEGACY_YAML, encoding="utf-8")
    os.chmod(path, 0o755)

    assert len(dr.repair_config_yaml(str(path))) == 2
    repaired_text = path.read_text(encoding="utf-8")
    assert repaired_text == dr.repair_yaml_text(LEGACY_YAML)[0]
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o755
    assert not [p.name for p in tmp_path.iterdir() if p.name.startswith(".tmp_")]

    mtime = os.stat(path).st_mtime_ns
    assert dr.repair_config_yaml(str(path)) == []
    assert path.read_text(encoding="utf-8") == repaired_text
    assert os.stat(path).st_mtime_ns == mtime  # not rewritten


@pytest.mark.parametrize("template", ["config_default.yaml", "config_guest_user.yaml"])
def test_shipped_templates_need_no_repair(template):
    path = os.path.join(os.path.dirname(__file__), "..", "config_templates", template)
    with open(path, encoding="utf-8", newline="") as fh:
        text = fh.read()
    new, repaired = dr.repair_yaml_text(text)
    assert repaired == [] and new == text
    ngc = [o for o in yaml.safe_load(text)["objects"]
           if dr.object_key(o.get("Object")) == dr.NGC5985_KEY]
    assert [o["Common Name"] for o in ngc] == [dr.NGC5985_NAME]


def test_missing_yaml_file_is_a_no_op(tmp_path):
    assert dr.repair_config_yaml(str(tmp_path / "config_default.yaml")) == []


def test_yaml_not_written_when_the_check_fails(tmp_path, monkeypatch):
    path = tmp_path / "config_default.yaml"
    path.write_text(LEGACY_YAML, encoding="utf-8")
    monkeypatch.setattr(dr, "_only_intended_changes", lambda *a: False)
    assert dr.repair_config_yaml(str(path)) == []
    assert path.read_text(encoding="utf-8") == LEGACY_YAML


# --- startup hook -----------------------------------------------------------------

def test_startup_hook_repairs_db_and_yaml_logs_and_busts_caches(
        db_session, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(nova.config, "CONFIG_DIR", str(tmp_path))
    (tmp_path / "config_default.yaml").write_text(LEGACY_YAML, encoding="utf-8")
    (tmp_path / "config_guest_user.yaml").write_text(TEMPLATE_YAML, encoding="utf-8")
    # Only read by the one-time migration: left alone.
    (tmp_path / "config_someone.yaml").write_text(LEGACY_YAML, encoding="utf-8")
    user = _user(db_session, "hook_user")
    obj = _obj(db_session, user, "ABELL 21", NOISY_RA, NOISY_DEC)
    busted = []
    monkeypatch.setattr(dr, "invalidate_object_caches",
                        lambda uid, uname, names, **kw: busted.append((uid, uname, names, kw)))

    _repair_catalog_entries_on_startup()

    _assert_repaired(_row(db_session, obj.id))
    assert busted == [(user.id, "hook_user", ["ABELL 21"], {"curves": True})]
    lines = [l for l in capsys.readouterr().out.splitlines() if l.startswith(dr.LOG_PREFIX)]
    assert len(lines) == 3  # one DB row, one line per file
    assert "user 'hook_user'" in lines[0] and "ABELL 21" in lines[0]
    assert "config_default.yaml" in lines[1] and "NGC 5985" in lines[1]
    assert "config_guest_user.yaml" in lines[2] and "ABELL21" in lines[2]
    assert (tmp_path / "config_default.yaml").read_text(encoding="utf-8") == \
        dr.repair_yaml_text(LEGACY_YAML)[0]
    assert (tmp_path / "config_guest_user.yaml").read_text(encoding="utf-8") == \
        dr.repair_yaml_text(TEMPLATE_YAML)[0]
    assert (tmp_path / "config_someone.yaml").read_text(encoding="utf-8") == LEGACY_YAML

    # Second start: nothing matches, nothing logged, no cache busting.
    busted.clear()
    _repair_catalog_entries_on_startup()
    assert busted == []
    assert dr.LOG_PREFIX not in capsys.readouterr().out


def test_startup_hook_uses_private_session_not_get_db(db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(nova.config, "CONFIG_DIR", str(tmp_path))
    calls = []
    monkeypatch.setattr("nova.get_db", lambda: calls.append(1) or db_session)
    obj = _obj(db_session, _user(db_session, "priv"), "ABELL 21", NOISY_RA, NOISY_DEC)
    _repair_catalog_entries_on_startup()
    assert calls == []
    _assert_repaired(_row(db_session, obj.id))


def test_startup_hook_swallows_errors(db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(nova.config, "CONFIG_DIR", str(tmp_path))

    def boom(*a, **kw):
        raise RuntimeError("boom")

    monkeypatch.setattr(dr, "repair_database", boom)
    monkeypatch.setattr(dr, "repair_config_yaml", boom)
    _repair_catalog_entries_on_startup()  # must not raise


def test_db_failure_does_not_stop_the_yaml_repair(db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(nova.config, "CONFIG_DIR", str(tmp_path))
    (tmp_path / "config_default.yaml").write_text(LEGACY_YAML, encoding="utf-8")
    monkeypatch.setattr(dr, "repair_database",
                        lambda db: (_ for _ in ()).throw(RuntimeError("db down")))
    _repair_catalog_entries_on_startup()
    assert "Draco Triplet" in (tmp_path / "config_default.yaml").read_text(encoding="utf-8")


def test_runs_in_the_startup_data_repair_slot(db_session, monkeypatch):
    calls = []
    monkeypatch.setattr("nova._backfill_integration_on_startup", lambda: calls.append("backfill"))
    monkeypatch.setattr("nova._repair_catalog_entries_on_startup", lambda: calls.append("repair"))
    monkeypatch.delenv("NOVA_SKIP_STARTUP_BACKFILL", raising=False)

    monkeypatch.setitem(app.config, "TESTING", True)
    _run_backfill_once_per_process()
    assert calls == []

    monkeypatch.setitem(app.config, "TESTING", False)
    _run_backfill_once_per_process()
    assert calls == ["backfill", "repair"]
