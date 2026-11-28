"""Startup data repairs for two wrong catalog entries shipped to existing installs.

1. ABELL 21 was stored with the position (RA 0.344096 h, Dec +28.69458 deg)
   and the type (ClG), magnitude, size and SB of a different object. The
   object meant is the planetary nebula PN A66 21 (Medusa Nebula). A row is
   repaired only while it still holds the wrong position; a user who moved it
   keeps their row exactly as it is.
2. NGC 5985 was named "Leo Triplet". It belongs to the Draco Triplet; only the
   exact wrong name is replaced.

Both repairs run on every start (see nova._run_backfill_once_per_process) and
are idempotent: a repaired row no longer matches, so steady state is one SELECT
and one file read. No schema change and no "done" flag.

The same corrections are applied to the two YAML files Nova still seeds users
from after the YAML-to-DB migration: instance/configs/config_default.yaml (new
users) and config_guest_user.yaml (guest_user, created or re-seeded when it has
no locations). They are surgical line edits, so the rest of each file keeps its
exact bytes. Other config_<user>.yaml files are only read by the one-time
migration, which skips a populated database, so they are left alone.

The PN A66 21 values below were derived once from
tests/fixtures/simbad/query_object_harvard_pn_a66_21.xml with the same code
paths and rounding as the mass lookup; tests/test_data_repairs.py recomputes
them from that fixture and asserts they still match.
"""

import os
import re
import shutil
import traceback

import yaml
from sqlalchemy import func, select, update

from nova import config as nova_config
from nova.helpers import invalidate_object_caches, write_file_atomic
from nova.models import AstroObject, DbUser

# --- ABELL 21 -----------------------------------------------------------------
ABELL21_KEY = "ABELL21"

# The wrong position still held by unrepaired rows. Stored values carry float
# noise (0.34409600000000007), hence the tolerances.
ABELL21_WRONG_RA_HOURS = 0.344096
ABELL21_WRONG_DEC_DEG = 28.69458
ABELL21_RA_TOLERANCE_HOURS = 1e-5
ABELL21_DEC_TOLERANCE_DEG = 1e-4

# PN A66 21. RA/Dec at the fixture's full precision (RA hours = ra / 15);
# magnitude, size and SB as 2-decimal strings like the mass lookup writes them.
PN_A66_21_RA_HOURS = 7.484086018172001
PN_A66_21_DEC_DEG = 13.24682987644
PN_A66_21_CONSTELLATION = "Gem"
PN_A66_21_TYPE = "PN"
PN_A66_21_MAGNITUDE = "15.99"
PN_A66_21_SIZE = "10.25"
PN_A66_21_SB = "20.78"

ABELL21_FIX = {
    "ra_hours": PN_A66_21_RA_HOURS,
    "dec_deg": PN_A66_21_DEC_DEG,
    "constellation": PN_A66_21_CONSTELLATION,
    "type": PN_A66_21_TYPE,
    "magnitude": PN_A66_21_MAGNITUDE,
    "size": PN_A66_21_SIZE,
    "sb": PN_A66_21_SB,
}

# --- NGC 5985 -----------------------------------------------------------------
NGC5985_KEY = "NGC5985"
NGC5985_WRONG_NAME = "Leo Triplet"
NGC5985_NAME = "Draco Triplet"

# --- YAML keys (both spellings Nova reads, see migration._migrate_objects) ----
_YAML_KEYS = {
    "ra_hours": ("RA", "RA (hours)"),
    "dec_deg": ("DEC", "DEC (degrees)"),
    "constellation": ("Constellation",),
    "type": ("Type",),
    "magnitude": ("Magnitude",),
    "size": ("Size",),
    "sb": ("SB",),
    "common_name": ("Common Name", "Name"),
}
_YAML_ID_KEYS = ("Object", "object", "object_name")

# Files in instance/configs/ that Nova still reads to seed users (see docstring).
SEED_YAML_FILES = ("config_default.yaml", "config_guest_user.yaml")

LOG_PREFIX = "[STARTUP] data repair:"


def object_key(name):
    """Object ID as matched here: uppercase, all whitespace removed."""
    if name is None:
        return ""
    return re.sub(r"\s+", "", str(name)).upper()


def _as_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def abell21_has_wrong_position(ra_hours, dec_deg):
    ra = _as_float(ra_hours)
    dec = _as_float(dec_deg)
    if ra is None or dec is None:
        return False
    return (abs(ra - ABELL21_WRONG_RA_HOURS) <= ABELL21_RA_TOLERANCE_HOURS
            and abs(dec - ABELL21_WRONG_DEC_DEG) <= ABELL21_DEC_TOLERANCE_DEG)


def _describe(changes):
    return ", ".join(f"{field} {old!r} -> {new!r}" for field, (old, new) in changes.items())


# --- Database -------------------------------------------------------------------

def repair_database(db):
    """Repair matching astro_objects rows of every user. Commits when it changed anything.

    Returns a list of {user_id, username, object_name, changes} with
    changes = {field: (old, new)}. The writes are bare Core UPDATEs (like
    helpers.backfill_integration_minutes): the sync change-tracking listener
    never sees them, so sync_rev / sync_changed_at stay as they are. Every
    install repairs its own rows on start, so nothing needs to travel by sync.
    """
    table = AstroObject.__table__
    key_expr = func.upper(func.replace(table.c.object_name, " ", ""))
    columns = [table.c.id, table.c.user_id, table.c.object_name, table.c.common_name]
    columns += [table.c[field] for field in ABELL21_FIX]
    rows = db.execute(
        select(*columns, DbUser.username)
        .select_from(table.outerjoin(DbUser.__table__, DbUser.id == table.c.user_id))
        .where(key_expr.in_((ABELL21_KEY, NGC5985_KEY)))
        .order_by(table.c.id)
    ).mappings().all()

    repaired = []
    for row in rows:
        # The SQL filter only strips spaces; match exactly as specified.
        key = object_key(row["object_name"])
        if key == ABELL21_KEY and abell21_has_wrong_position(row["ra_hours"], row["dec_deg"]):
            changes = {f: (row[f], new) for f, new in ABELL21_FIX.items() if row[f] != new}
            # The WHERE repeats the match, so a row edited since the SELECT is left alone.
            result = db.execute(
                update(table)
                .where(table.c.id == row["id"],
                       table.c.ra_hours.between(
                           ABELL21_WRONG_RA_HOURS - ABELL21_RA_TOLERANCE_HOURS,
                           ABELL21_WRONG_RA_HOURS + ABELL21_RA_TOLERANCE_HOURS),
                       table.c.dec_deg.between(
                           ABELL21_WRONG_DEC_DEG - ABELL21_DEC_TOLERANCE_DEG,
                           ABELL21_WRONG_DEC_DEG + ABELL21_DEC_TOLERANCE_DEG))
                .values(**ABELL21_FIX))
        elif key == NGC5985_KEY and row["common_name"] == NGC5985_WRONG_NAME:
            changes = {"common_name": (NGC5985_WRONG_NAME, NGC5985_NAME)}
            result = db.execute(
                update(table)
                .where(table.c.id == row["id"], table.c.common_name == NGC5985_WRONG_NAME)
                .values(common_name=NGC5985_NAME))
        else:
            continue
        if result.rowcount:
            repaired.append({"user_id": row["user_id"], "username": row["username"],
                             "object_name": row["object_name"], "changes": changes})
    if repaired:
        db.commit()
    return repaired


# --- config_default.yaml ----------------------------------------------------------

_ITEM_START = re.compile(r"^- ")
_KEY_LINE = re.compile(r"^(?:- |  )(?P<key>[^\s:'\"][^:]*?|'[^']*'|\"[^\"]*\"):(?P<sep>[ \t]+)(?P<raw>\S.*?)(?P<eol>\r?\n?)$")


def _scalar_text(value, old_raw):
    """New scalar text for a value, quoted the way the old one was."""
    text = repr(value) if isinstance(value, float) else str(value)
    if old_raw.startswith("'"):
        return "'" + text.replace("'", "''") + "'"
    if old_raw.startswith('"'):
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'
    # Plain style stays plain when YAML reads it back as the same text or the
    # same number (a plain `Magnitude: 14.4` becomes `Magnitude: 15.99`, as in
    # the rest of such a file); anything else is single-quoted.
    try:
        loaded = yaml.safe_load(text)
    except yaml.YAMLError:
        loaded = None
    if loaded == text or (isinstance(loaded, (int, float)) and not isinstance(loaded, bool)
                          and loaded == float(text)):
        return text
    return "'" + text.replace("'", "''") + "'"


def _objects_block(lines):
    """(start, end) line indexes of the top-level `objects:` list, or None."""
    start = None
    for i, line in enumerate(lines):
        if start is None:
            if re.match(r"^objects:\s*(#.*)?\r?\n?$", line):
                start = i + 1
        elif line.strip() and not line.startswith((" ", "-", "#")):
            return start, i
    return (start, len(lines)) if start is not None else None


def _items(lines, start, end):
    """Yield (first, last+1) line ranges of the list items in lines[start:end]."""
    first = None
    for i in range(start, end):
        if _ITEM_START.match(lines[i]):
            if first is not None:
                yield first, i
            first = i
    if first is not None:
        yield first, end


def _item_fields(lines, first, last):
    """{key: (line index, raw value text)} for the item's single-line top-level keys."""
    fields = {}
    for i in range(first, last):
        m = _KEY_LINE.match(lines[i])
        if m:
            key = m.group("key").strip("'\"")
            fields.setdefault(key, (i, m.group("raw")))
    return fields


def _load_scalar(raw):
    try:
        return yaml.safe_load(raw)
    except yaml.YAMLError:
        return None


def repair_yaml_text(text):
    """Apply the repairs to a config YAML text. Returns (new_text, repaired).

    repaired lists {object_name, changes} per changed entry. Only the value
    part of the affected `Key: value` lines is replaced; keys an entry does not
    have are not added (Nova computes a missing constellation from RA/Dec when
    it seeds a user from this file).
    """
    lines = text.splitlines(keepends=True)
    block = _objects_block(lines)
    if block is None:
        return text, []

    repaired = []
    for first, last in _items(lines, *block):
        fields = _item_fields(lines, first, last)
        id_key = next((k for k in _YAML_ID_KEYS if k in fields), None)
        if id_key is None:
            continue
        object_name = _load_scalar(fields[id_key][1])
        key = object_key(object_name)

        if key == ABELL21_KEY:
            ra_key = next((k for k in _YAML_KEYS["ra_hours"] if k in fields), None)
            dec_key = next((k for k in _YAML_KEYS["dec_deg"] if k in fields), None)
            if ra_key is None or dec_key is None or not abell21_has_wrong_position(
                    _load_scalar(fields[ra_key][1]), _load_scalar(fields[dec_key][1])):
                continue
            targets = ABELL21_FIX
        elif key == NGC5985_KEY:
            name_key = next((k for k in _YAML_KEYS["common_name"] if k in fields), None)
            if name_key is None or _load_scalar(fields[name_key][1]) != NGC5985_WRONG_NAME:
                continue
            targets = {"common_name": NGC5985_NAME}
        else:
            continue

        changes = {}
        for field, new_value in targets.items():
            for yaml_key in _YAML_KEYS[field]:
                if yaml_key not in fields:
                    continue
                index, raw = fields[yaml_key]
                old_value = _load_scalar(raw)
                if field == "common_name" and old_value != NGC5985_WRONG_NAME:
                    continue
                new_raw = _scalar_text(new_value, raw)
                if new_raw == raw:
                    continue
                m = _KEY_LINE.match(lines[index])
                lines[index] = lines[index][:m.start("raw")] + new_raw + m.group("eol")
                changes[yaml_key] = (old_value, new_value)
        if changes:
            repaired.append({"object_name": object_name, "changes": changes})

    return "".join(lines), repaired


def repair_config_yaml(path):
    """Repair one config YAML file in place. Returns the repaired entries ([] if none).

    The file is rewritten atomically (mode kept) only when something changed,
    and only after the new text parses to the old data with just the intended
    values changed; otherwise it is left untouched and an error is logged.
    """
    if not os.path.isfile(path):
        return []
    with open(path, "r", encoding="utf-8", newline="") as fh:
        old_text = fh.read()
    new_text, repaired = repair_yaml_text(old_text)
    if not repaired:
        return []

    if not _only_intended_changes(old_text, new_text, repaired):
        print(f"{LOG_PREFIX} ERROR: {os.path.basename(path)} not changed: "
              f"the edited text did not parse back to the expected data")
        return []

    def _write_repaired_yaml(tmp):
        with open(tmp, "w", encoding="utf-8", newline="") as out:
            out.write(new_text)
        shutil.copymode(path, tmp)

    write_file_atomic(path, _write_repaired_yaml)
    return repaired


def _only_intended_changes(old_text, new_text, repaired):
    old_data = yaml.safe_load(old_text)
    new_data = yaml.safe_load(new_text)
    if not isinstance(old_data, dict) or not isinstance(new_data, dict):
        return False
    old_objects = old_data.get("objects")
    new_objects = new_data.get("objects")
    if not isinstance(old_objects, list) or not isinstance(new_objects, list) \
            or len(old_objects) != len(new_objects):
        return False
    if {k: v for k, v in old_data.items() if k != "objects"} != \
            {k: v for k, v in new_data.items() if k != "objects"}:
        return False
    expected = {object_key(r["object_name"]): r["changes"] for r in repaired}
    for old_obj, new_obj in zip(old_objects, new_objects):
        if not isinstance(old_obj, dict) or not isinstance(new_obj, dict):
            if old_obj != new_obj:
                return False
            continue
        if old_obj.keys() != new_obj.keys():
            return False
        obj_name = next((old_obj.get(k) for k in _YAML_ID_KEYS if old_obj.get(k)), None)
        wanted = expected.get(object_key(obj_name), {}) if old_obj != new_obj else {}
        for k in old_obj:
            if k in wanted:
                if _as_comparable(new_obj[k]) != _as_comparable(wanted[k][1]):
                    return False
            elif old_obj[k] != new_obj[k]:
                return False
    return True


def _as_comparable(value):
    number = _as_float(value)
    return number if number is not None else value


# --- Startup entry point --------------------------------------------------------

def run_startup_repairs(db):
    """Run both repairs, log one line per changed row / file. Never raises.

    db is a private session owned by the caller. Returns
    {"rows": [...], "yaml": [...]} for tests.
    """
    rows, yaml_repaired = [], []
    try:
        rows = repair_database(db)
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        print(f"{LOG_PREFIX} ERROR: database repair failed:")
        traceback.print_exc()
    for r in rows:
        print(f"{LOG_PREFIX} user '{r['username']}' (id {r['user_id']}) "
              f"{r['object_name']}: {_describe(r['changes'])}")

    by_user = {}
    for r in rows:
        by_user.setdefault((r["user_id"], r["username"]), []).append(r["object_name"])
    for (user_id, username), names in by_user.items():
        invalidate_object_caches(user_id, username, names, curves=True)

    for filename in SEED_YAML_FILES:
        path = os.path.join(nova_config.CONFIG_DIR, filename)
        try:
            repaired = repair_config_yaml(path)
        except Exception:
            print(f"{LOG_PREFIX} ERROR: {path} repair failed:")
            traceback.print_exc()
            continue
        if repaired:
            yaml_repaired.append({"file": filename, "entries": repaired})
            print(f"{LOG_PREFIX} {path}: " + "; ".join(
                f"{r['object_name']}: {_describe(r['changes'])}" for r in repaired))
    return {"rows": rows, "yaml": yaml_repaired}
