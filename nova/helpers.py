import os
import re
import json
import hashlib
import uuid
import logging
import tempfile
import shutil
import traceback
import time
import unicodedata
import yaml
import requests
import numpy as np
import pytz
from datetime import datetime, timedelta, timezone
from pathlib import Path
from math import atan, degrees, floor, isfinite
from urllib.parse import urlsplit
from typing import Optional
from collections.abc import Mapping

from flask import g, has_request_context, current_app, session, request
from flask_babel import lazy_gettext as _l
from sqlalchemy import update as sa_update
from sqlalchemy.orm import selectinload
from astropy.coordinates import SkyCoord, get_constellation, EarthLocation, AltAz, get_body
from astropy.time import Time
import astropy.units as u

from nova.models import (
    SessionLocal, Location, AstroObject, Component, SavedFraming,
    DbUser, Project, SavedView, HorizonPoint, Rig, JournalSession, UiPref,
    UserCustomFilter, session_projects,
    SyncCounter, SyncState, SyncToken, SyncTombstone,
)
from nova.record_links import framed_object_uids
import nova  # module-qualified so runtime reads of nova.SINGLE_USER_MODE stay live (see nova/config.py)
from modules import simbad_service
from nova.config import (
    INSTANCE_PATH, BACKUP_DIR, ALLOWED_EXTENSIONS,
    nightly_curves_cache, NOVA_CATALOG_URL, CATALOG_MANIFEST_CACHE, DEFAULT_HTTP_TIMEOUT,
    CACHE_DIR, astro_context_cache, observable_objects_cache,
    UPLOAD_FOLDER, CONFIG_DIR, ADMIN_USERS,
)
from modules.astro_calculations import (
    get_common_time_arrays, hms_to_hours, dms_to_degrees,
    calculate_transit_time, calculate_observable_duration_vectorized,
    ra_dec_to_alt_az, get_utc_time_for_local_11pm_on, interpolate_horizon
)

logger = logging.getLogger(__name__)

try:
    import fcntl
    _HAS_FCNTL = True
except Exception:
    _HAS_FCNTL = False


# === Core DB helper ===

def get_db():
    """
    Get a database session.

    Returns a thread-local scoped session. The session is automatically
    cleaned up at the end of each request context by the Flask
    @app.teardown_appcontext hook that calls SessionLocal.remove().

    No manual close() or remove() calls are needed in route handlers.
    """
    return SessionLocal()


def get_user_log_string(user_id, username):
    """Creates a privacy-aware but debuggable log string."""

    # This logic handles the None user_id case
    user_id_str = str(user_id) if user_id is not None else "None"

    # This logic handles the None/empty username case
    if not username or not str(username).strip():
        log_name = "unknown"
    else:
        # This logic handles the name hint
        try:
            username_clean = str(username).strip()  # Clean it
            parts = username_clean.split()
            if len(parts) > 1:
                # "Jane van der Beek" -> "Jane B."
                log_name = f"{parts[0]} {parts[-1][0]}."
            else:
                # "mrantonSG" -> "mrantonSG"
                log_name = username_clean
        except Exception:
            # Fallback for any weird names
            log_name = f"{username_clean[:5]}..."

    # Return with the parentheses
    return f"({user_id_str} | {log_name})"


def get_outlook_cache_path(safe_log_key: str, lat: float,
                            lon: float, date_suffix: str = "") -> str:
    lat_grid = round(lat * 2) / 2   # 0.5° resolution ≈ 55km
    lon_grid = round(lon * 2) / 2
    suffix = f"_{date_suffix}" if date_suffix else ""
    filename = f"outlook_cache_{safe_log_key}_{lat_grid:.1f}_{lon_grid:.1f}{suffix}.json"
    return os.path.join(CACHE_DIR, filename)


def cache_fingerprint(parts: dict) -> str:
    payload = json.dumps(parts, sort_keys=True, default=str)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def heatmap_fingerprint(location_id, lat, lon, tz_name, horizon_mask,
                        altitude_threshold, week_start_date, objects) -> str:
    """
    Fingerprint of everything a heatmap chunk set depends on.
    `objects` must be the exact list the heatmap iterates (enabled, RA/Dec set,
    geometric visibility filter applied). The route and the worker both call
    this so they always agree on the filename.
    """
    # Route passes a sorted mask, worker an unsorted one -> normalise both
    mask = sorted([float(p[0]), float(p[1])] for p in (horizon_mask or []))
    obj_parts = sorted(
        (
            (o.object_name, o.ra_hours, o.dec_deg, o.common_name, o.type,
             bool(o.active_project), o.constellation, o.magnitude, o.size, o.sb)
            for o in objects
        ),
        key=lambda t: (t[0] or "", json.dumps(t, default=str)),
    )
    return cache_fingerprint({
        "version": "v7",
        "location_id": location_id,
        "lat": lat,
        "lon": lon,
        "tz": tz_name,
        "horizon_mask": mask,
        "altitude_threshold": altitude_threshold,
        "week_start_date": week_start_date,
        "objects": obj_parts,
    })


def heatmap_cache_path(user_id, location_id, fingerprint: str, part_index: int) -> str:
    return os.path.join(CACHE_DIR, f"heatmap_v7_{user_id}_{location_id}_{fingerprint}.part{part_index}.json")


def resolve_sampling_interval(user_config) -> int:
    """
    Sampling interval in minutes, same rule as load_effective_settings but
    without g: single-user reads the config value (None counts as missing),
    multi-user reads CALCULATION_PRECISION. Defaults to 15.
    """
    if nova.SINGLE_USER_MODE:
        return (user_config or {}).get('sampling_interval_minutes') or 15
    return int(os.environ.get('CALCULATION_PRECISION', 15))


def resolve_altitude_threshold(user_config, location=None):
    """
    Altitude threshold in degrees: the location's override if set, else the
    global setting, else 20. None counts as missing; 0 is a valid value.
    `location` may be a location dict, a Location row or None.
    """
    if isinstance(location, dict):
        loc_threshold = location.get("altitude_threshold")
    else:
        loc_threshold = getattr(location, "altitude_threshold", None)
    if loc_threshold is not None:
        return loc_threshold
    global_threshold = (user_config or {}).get("altitude_threshold")
    return global_threshold if global_threshold is not None else 20


def resolve_default_location_name(locations, ui_pref_value=None):
    """
    Default location name for config export, so it is never None while the
    user has locations. `locations` is a list of Location rows. Order:
    the is_default row, else `ui_pref_value` if it names an active location,
    else the first active location by name (same order as /get_locations),
    else the first location by name. None only when there are no locations.
    Pure: no DB access, no writes.
    """
    ordered = sorted(locations or [], key=lambda l: l.name)
    if not ordered:
        return None
    flagged = next((l.name for l in ordered if l.is_default), None)
    if flagged:
        return flagged
    active = [l for l in ordered if l.active]
    if ui_pref_value and any(l.name == ui_pref_value for l in active):
        return ui_pref_value
    return (active or ordered)[0].name


def outlook_cache_file(user_id, location_name, user_config, sim_date=None) -> str:
    """
    Fingerprinted Outlook cache path for one user + location.
    Hashes the location inputs update_outlook_cache reads (location, horizon,
    threshold, sampling interval, imaging criteria, start date), so any change
    to them yields a new filename. Active objects and framings are not part of
    it: sync_outlook_cache updates the file in place when they change.
    `user_config` must be the same dict passed to update_outlook_cache.
    """
    loc_cfg = (user_config.get("locations") or {}).get(location_name) or {}
    db_id = loc_cfg.get("db_id")
    if db_id is None:
        raise ValueError(f"Location '{location_name}' has no db_id; cannot build Outlook cache filename.")

    lat = loc_cfg.get("lat")
    lon = loc_cfg.get("lon")
    tz_name = loc_cfg.get("timezone", "UTC")
    mask = sorted([float(p[0]), float(p[1])] for p in (loc_cfg.get("horizon_mask") or []))

    # Same rule as the callers of update_outlook_cache
    sampling_interval = resolve_sampling_interval(user_config)

    # Start date: same parsing and fallback as update_outlook_cache
    start_date = None
    if sim_date:
        try:
            start_date = datetime.strptime(sim_date, '%Y-%m-%d').date()
        except ValueError:
            start_date = None
    if start_date is None:
        try:
            start_date = datetime.now(pytz.timezone(tz_name)).date()
        except pytz.exceptions.UnknownTimeZoneError:
            start_date = datetime.now(pytz.utc).date()

    fp = cache_fingerprint({
        "version": "v4",
        "location_id": db_id,
        "lat": float(lat) if lat is not None else None,
        "lon": float(lon) if lon is not None else None,
        "tz": tz_name,
        "horizon_mask": mask,
        "altitude_threshold": resolve_altitude_threshold(user_config, loc_cfg),
        "sampling_interval": sampling_interval,
        "imaging_criteria": user_config.get("imaging_criteria"),
        "start_date": start_date.isoformat(),
    })
    suffix = ""
    if sim_date:
        try:
            parsed = datetime.strptime(sim_date, "%Y-%m-%d")
            suffix = f"_{parsed.date().isoformat()}"
        except ValueError:
            pass
    return os.path.join(CACHE_DIR, f"outlook_v4_{user_id}_{db_id}_{fp}{suffix}.json")


def bust_astro_context_cache(user_id: int) -> None:
    """Invalidate the astro context cache for a user after any
    AstroObject or Location write."""
    astro_context_cache.pop(user_id, None)


def bust_nightly_curves_cache(username: str) -> None:
    """Invalidate all nightly curves cache entries for a user
    after any Location write (horizon mask or coordinates may
    have changed)."""
    keys_to_remove = [k for k in list(nightly_curves_cache.keys())
                      if k.startswith(f"{username}_")]
    for k in keys_to_remove:
        nightly_curves_cache.pop(k, None)


_CURVES_DATE_SUFFIX_RE = re.compile(r'^\d{4}-\d{2}-\d{2}_')


def bust_object_curves(username: str, object_name: str) -> None:
    """Invalidate nightly curves cache entries for a single object
    (all dates/locations) after an AstroObject coordinate edit."""
    norm = object_name.lower().replace(' ', '_')
    prefix = f"{username}_{norm}_"
    keys_to_remove = [k for k in list(nightly_curves_cache.keys())
                      if k.startswith(prefix)
                      and _CURVES_DATE_SUFFIX_RE.match(k[len(prefix):])]
    for k in keys_to_remove:
        nightly_curves_cache.pop(k, None)


def bust_observable_objects_cache(username: str) -> None:
    """Invalidate all observable objects cache entries for a user."""
    prefix = f"obs_objects:{username}:"
    keys_to_remove = [k for k in list(observable_objects_cache.keys())
                      if k.startswith(prefix)]
    for k in keys_to_remove:
        observable_objects_cache.pop(k, None)


PURGE_NOTE_FILENAME = "purged_users.json"
PURGE_NOTE_MAX_ENTRIES = 500


def purge_note_path() -> str:
    """Shared note of purged users, read by every Gunicorn worker (see
    nova.apply_purge_note). Built per call so a patched CACHE_DIR is used."""
    return os.path.join(CACHE_DIR, PURGE_NOTE_FILENAME)


def read_purge_note() -> list:
    """Purge note entries, oldest first. A missing note is empty; an
    unreadable or malformed one raises."""
    try:
        with open(purge_note_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return []
    if not isinstance(data, list):
        raise ValueError("purge note is not a JSON list")
    return [e for e in data if isinstance(e, dict)]


def append_purge_note(user_id, username: str) -> None:
    """Add a purged user to the shared note (last PURGE_NOTE_MAX_ENTRIES kept).
    Atomic replace under _FileLock, which is a no-op without fcntl. Never raises."""
    path = purge_note_path()
    try:
        with _FileLock(path):
            try:
                entries = read_purge_note()
            except Exception as e:
                logger.warning(f"[PURGE] Purge note unreadable, starting a new one: {e}")
                entries = []
            entries.append({"user_id": user_id, "username": username,
                            "purged_at": datetime.now(timezone.utc).isoformat()})
            entries = entries[-PURGE_NOTE_MAX_ENTRIES:]
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".purged_users.", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(entries, f)
                os.replace(tmp, path)
            except BaseException:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise
    except Exception as e:
        logger.warning(f"[PURGE] Could not record purge of '{username}' for other workers: {e}")


def delete_outlook_files(user_id: int) -> None:
    """Delete all outlook cache files for a user.
    Current format: outlook_v4_{user_id}_{db_id}_{fp}[_{sim_date}].json (+ _debug.yaml).
    Legacy formats: outlook_v3_... (the local-noon Moon), outlook_v2_...,
    outlook_cache_(123_Name)_lat_lon.json"""
    import glob as _glob
    patterns = (
        f"outlook_v4_{user_id}_*.json",
        f"outlook_v4_{user_id}_*_debug.yaml",
        f"outlook_v3_{user_id}_*.json",          # files written before the Moon rule
        f"outlook_v3_{user_id}_*_debug.yaml",
        f"outlook_v2_{user_id}_*.json",
        f"outlook_v2_{user_id}_*_debug.yaml",
        f"outlook_cache_({user_id}_*.json",
    )
    for pattern in patterns:
        for cf in _glob.glob(os.path.join(CACHE_DIR, pattern)):
            try:
                os.remove(cf)
            except FileNotFoundError:
                pass


def invalidate_object_caches(user_id: int, username: str, object_names=(),
                             curves: bool = False, outlook: bool = False) -> None:
    """Invalidate caches affected by AstroObject edits. Never raises."""
    try:
        bust_astro_context_cache(user_id)
    except Exception as e:
        print(f"[CACHE] Failed to bust astro context for user {user_id}: {e}")
    try:
        bust_observable_objects_cache(username)
    except Exception as e:
        print(f"[CACHE] Failed to bust observable objects for {username}: {e}")
    if curves:
        for name in object_names:
            try:
                bust_object_curves(username, name)
            except Exception as e:
                print(f"[CACHE] Failed to bust curves for {username}/{name}: {e}")
    # outlook is kept for compatibility; fingerprinted Outlook filenames make deletion unnecessary.


# === File & YAML IO helpers ===

def allowed_file(filename):
    return '.' in filename and \
           filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def _convert_numpy_scalars(obj):
    """Recursively convert numpy scalar types to native Python for JSON/YAML serialization."""
    if isinstance(obj, dict):
        return {k: _convert_numpy_scalars(v) for k, v in obj.items()}
    elif isinstance(obj, (list, tuple)):
        return type(obj)(_convert_numpy_scalars(v) for v in obj)
    elif hasattr(np, 'str_') and isinstance(obj, np.str_):
        return str(obj)
    elif hasattr(np, 'int_') and isinstance(obj, (np.int_, np.integer)):
        return int(obj)
    elif hasattr(np, 'float_') and isinstance(obj, (np.float_, np.floating)):
        return float(obj)
    elif hasattr(np, 'bool_') and isinstance(obj, (np.bool_, np.bool_)):
        return bool(obj)
    else:
        return obj


def _yaml_dump_pretty(data):
    return yaml.safe_dump(_convert_numpy_scalars(data), sort_keys=False, allow_unicode=True)


def _mkdirp(path):
    os.makedirs(path, exist_ok=True)
    return path


def _backup_with_rotation(src_path: str, keep: int = 10):
    try:
        _mkdirp(BACKUP_DIR)
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        stem = Path(src_path).stem
        dst = os.path.join(BACKUP_DIR, f"{stem}_{ts}.yaml")
        if os.path.exists(src_path):
            shutil.copy2(src_path, dst)
        # prune old
        siblings = sorted([p for p in Path(BACKUP_DIR).glob(f"{stem}_*.yaml")],
                          key=lambda p: p.stat().st_mtime, reverse=True)
        for p in siblings[keep:]:
            try: p.unlink()
            except OSError as e:
                import logging
                logging.getLogger(__name__).warning("[BACKUP] failed to delete old backup %s: %s", p, e)
        return dst
    except Exception as e:
        print(f"[BACKUP] warning: {e}")


def _atomic_write_yaml(path: str, data: dict):
    dir_ = os.path.dirname(path)
    _mkdirp(dir_)
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", dir=dir_, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(_yaml_dump_pretty(data))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)  # atomic on POSIX
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass


def write_file_atomic(path: str, writer) -> None:
    """Write `path` atomically: writer(tmp) then fsync + os.replace.

    A file written this way never mutates its previous inode, so a hard-link
    snapshot taken before the write still holds the old bytes — instance sync's
    backup relies on exactly this (its snapshot hard-links uploads/ and logs/,
    and placement elsewhere uses os.replace, so a replaced file keeps its old
    inode under the backup link).

    `writer` receives the temporary path and must write the full contents there
    (e.g. ``lambda p: file.save(p)`` for a Werkzeug FileStorage, or
    ``lambda p: img.save(p, quality=85)`` for a PIL Image).
    """
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    # Keep the target's extension on the temp name: Pillow infers an image's
    # format from the path extension, and a bare ".tmp_xxxx" has none, so an
    # Image.save(tmp) without an explicit format= raises
    # "unknown file extension: " (regression from the atomic-write switch).
    suffix = os.path.splitext(path)[1]
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", suffix=suffix, dir=directory)
    os.close(fd)
    try:
        writer(tmp)
        # Flush the file to disk before it is renamed into place.
        try:
            handle = os.open(tmp, os.O_RDONLY)
            try:
                os.fsync(handle)
            finally:
                os.close(handle)
        except OSError:
            pass
        os.replace(tmp, path)  # atomic on POSIX
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
        raise


# The middle of a browser upload's temporary name. Instance sync's leftover
# sweep never touches a name carrying it: a browser upload may be in flight,
# and sync_lock does not cover browser writes.
UPLOAD_TMP_MARKER = ".upload-"


class DeferredWrites:
    """Browser uploads that reach their live name only after the DB commit.

    Instance sync places a file under the same live name a browser upload
    writes ("<session id>.<ext>", "project_<id>.<ext>", "<id>_<log name>"),
    and a placement lands only while the row still carries the rev and stamp
    it was decided on. A browser that wrote the live name BEFORE its commit
    could have its bytes overwritten by a placement for the row as it stood
    before that commit, leaving the committed row naming the wrong file.

    So the bytes go to ".<name>.upload-<hex>.tmp" in the live name's directory
    first (same filesystem, so os.replace is atomic). After the caller's
    db.commit() succeeds, publish() renames each onto its live name: a
    placement for the old row either landed before this commit (and is then
    replaced here) or finds the row moved on and is dropped. If the commit
    fails, discard() removes the temporaries and the live files are untouched.

        writes = DeferredWrites()
        try:
            writes.add(live_path, lambda p: file.save(p))
            ...
            db.commit()
            writes.publish()
        finally:
            writes.discard()          # no-op after publish()

    `before`/`after` run right before/after the rename (a stale thumbnail goes
    before the original is replaced; a fresh one is built after it). Neither
    may fail the request: their errors are logged and swallowed.
    """

    def __init__(self):
        self._pending = []      # (tmp, live, before, after)

    def __bool__(self):
        return bool(self._pending)

    def add(self, path: str, writer, before=None, after=None) -> str:
        """Write `path`'s new bytes to a temporary beside it. Returns the
        temporary path, which the caller may read (a thumbnail, a check)."""
        directory = os.path.dirname(path) or "."
        os.makedirs(directory, exist_ok=True)
        tmp = os.path.join(directory, ".%s%s%s.tmp" % (
            os.path.basename(path), UPLOAD_TMP_MARKER, uuid.uuid4().hex))
        try:
            writer(tmp)
            try:
                handle = os.open(tmp, os.O_RDONLY)
                try:
                    os.fsync(handle)
                finally:
                    os.close(handle)
            except OSError:
                pass
        except Exception:
            _remove_quietly(tmp)
            raise
        self._pending.append((tmp, path, before, after))
        return tmp

    def publish(self) -> None:
        """After the caller's commit: move every staged upload onto its live
        name, in the order they were added."""
        pending, self._pending = self._pending, []
        for tmp, live, before, after in pending:
            _run_hook(before, live)
            try:
                os.replace(tmp, live)
            except OSError:
                _remove_quietly(tmp)
                logging.getLogger(__name__).exception(
                    "upload: publishing a file failed")
                continue
            _run_hook(after, live)

    def discard(self) -> None:
        """The commit did not happen: drop the temporaries, touch nothing live."""
        pending, self._pending = self._pending, []
        for tmp, _live, _before, _after in pending:
            _remove_quietly(tmp)


def _remove_quietly(path: str) -> None:
    try:
        if path and os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def _run_hook(hook, live: str) -> None:
    if hook is None:
        return
    try:
        hook(live)
    except Exception:
        logging.getLogger(__name__).warning("upload: hook failed", exc_info=True)


class _FileLock:
    """Simple advisory lock; no-ops if fcntl is unavailable."""
    def __init__(self, path: str):
        self.path = path
        self._fh = None
    def __enter__(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
        except Exception:
            pass
        try:
            self._fh = open(self.path + ".lock", "a+")
            if _HAS_FCNTL:
                fcntl.flock(self._fh, fcntl.LOCK_EX)
        except Exception:
            pass
        return self
    def __exit__(self, exc_type, exc, tb):
        try:
            if self._fh:
                if _HAS_FCNTL:
                    fcntl.flock(self._fh, fcntl.LOCK_UN)
                self._fh.close()
        except Exception:
            pass


def try_acquire_file_lock(path: str):
    """Non-blocking advisory lock on path + ".lock".

    Returns the open handle if acquired, or None if another holder has it.
    Without fcntl the handle is returned unlocked (no cross-process guard).
    """
    fh = open(path + ".lock", "a+")
    if not _HAS_FCNTL:
        return fh
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        return None
    except OSError:
        # flock unsupported here (e.g. some network filesystems): run unguarded
        return fh
    return fh


def release_file_lock(fh) -> None:
    """Release and close a handle from try_acquire_file_lock. Never raises."""
    if not fh:
        return
    try:
        if _HAS_FCNTL:
            fcntl.flock(fh, fcntl.LOCK_UN)
    except Exception:
        pass
    try:
        fh.close()
    except Exception:
        pass


def to_yaml_filter(data):
    """Jinja2 filter to convert a Python object to a YAML string for form display."""
    if data is None:
        return ''
    try:
        # CORRECT: Force flow style AND provide a large width to prevent any wrapping.
        return yaml.dump(data, default_flow_style=True, width=9999, sort_keys=False).strip()
    except Exception:
        return ''


# === Log file storage helpers ===

LOGS_DIR = os.path.join(INSTANCE_PATH, 'logs')
ASIAIR_LOGS_DIR = os.path.join(LOGS_DIR, 'asiair')
PHD2_LOGS_DIR = os.path.join(LOGS_DIR, 'phd2')
NINA_LOGS_DIR = os.path.join(LOGS_DIR, 'nina')


def _ensure_log_dirs():
    """Ensure log directories exist."""
    os.makedirs(ASIAIR_LOGS_DIR, exist_ok=True)
    os.makedirs(PHD2_LOGS_DIR, exist_ok=True)
    os.makedirs(NINA_LOGS_DIR, exist_ok=True)


def save_log_to_filesystem(session_id: int, log_type: str, content: str, original_filename: str = None, db=None,
                           writes=None) -> str:
    """
    Save log content to filesystem and return the relative path.

    Args:
        session_id: The session ID
        log_type: 'asiair', 'phd2', or 'nina'
        content: The raw log content
        original_filename: Optional original filename for reference
        writes: a DeferredWrites; when given, the log is only staged beside its
            live name and the caller publishes it after its commit

    Returns:
        Relative path like 'instance/logs/asiair/278_Autorun_Log.txt'
    """
    _ensure_log_dirs()

    # Sanitize filename
    safe_name = re.sub(r'[^a-zA-Z0-9_\-\.]', '_', original_filename or 'log.txt')
    if len(safe_name) > 100:
        safe_name = safe_name[:100]

    filename = unique_log_name(db, log_type, f"{session_id}_{safe_name}", session_id)

    if log_type == 'asiair':
        filepath = os.path.join(ASIAIR_LOGS_DIR, filename)
    elif log_type == 'phd2':
        filepath = os.path.join(PHD2_LOGS_DIR, filename)
    elif log_type == 'nina':
        filepath = os.path.join(NINA_LOGS_DIR, filename)
    else:
        raise ValueError(f"Unknown log_type: {log_type}")

    writer = lambda p: open(p, 'w', encoding='utf-8', errors='ignore').write(content)
    if writes is not None:
        # The caller publishes it after its commit (see DeferredWrites).
        writes.add(filepath, writer)
    else:
        write_file_atomic(filepath, writer)

    # Return path relative to instance/
    return os.path.join('instance', 'logs', log_type, filename)


def log_file_path(db_value: str) -> str:
    """The absolute path a stored log value names, or "" when it is raw content.

    The same resolution read_log_content() does, exposed so a caller that needs
    the path itself (instance sync's file export) does not have to repeat it.
    """
    if not is_log_path(db_value):
        return ""
    if db_value.startswith('instance/'):
        return os.path.join(os.path.dirname(INSTANCE_PATH), db_value)
    return db_value


def read_log_content(db_value: str) -> str:
    """
    Read log content from either filesystem path or raw content.

    Args:
        db_value: Either a filesystem path or raw log content

    Returns:
        The raw log content
    """
    if not db_value:
        return None

    # Check if it's a filesystem path (no newlines = path, has newlines = raw content)
    if '\n' not in db_value and db_value.startswith('instance/logs/'):
        # It's a filesystem path - read from file
        filepath = log_file_path(db_value)

        try:
            with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
                return f.read()
        except FileNotFoundError:
            return None
    else:
        # It's raw content (legacy format)
        return db_value


def is_log_path(db_value: str) -> bool:
    """Check if the db_value is a filesystem path vs raw content."""
    if not db_value:
        return False
    return '\n' not in db_value and db_value.startswith('instance/logs/')


_LOG_COLUMN_BY_TYPE = {
    "asiair": "asiair_log_content",
    "phd2": "phd2_log_content",
    "nina": "nina_log_content",
}


def log_path_owners(db) -> dict:
    """Path-form log value -> set of user_ids whose journal_sessions rows store it.

    The referential ownership source of truth: a log path is owned by a user
    only when every row that stores it (in any of the three *_log_content
    columns) is that user's. Raw content never appears here — the LIKE below
    matches only the "instance/logs/..." path form.
    """
    from sqlalchemy import text
    rows = db.execute(text(
        "SELECT user_id, value FROM ("
        " SELECT user_id, asiair_log_content AS value FROM journal_sessions"
        "  WHERE asiair_log_content LIKE 'instance/logs/%'"
        " UNION ALL"
        " SELECT user_id, phd2_log_content FROM journal_sessions"
        "  WHERE phd2_log_content LIKE 'instance/logs/%'"
        " UNION ALL"
        " SELECT user_id, nina_log_content FROM journal_sessions"
        "  WHERE nina_log_content LIKE 'instance/logs/%'"
        ")"
    )).fetchall()
    owners = {}
    for user_id, value in rows:
        owners.setdefault(value, set()).add(user_id)
    return owners


def shared_log_paths(db) -> set:
    """Path-form log values referenced by more than one distinct user.

    Such a path is withheld from every sync and every purge: no single user
    owns it.
    """
    return {value for value, uids in log_path_owners(db).items() if len(uids) > 1}


def unique_log_name(db, log_type: str, filename: str, exclude_session_id) -> str:
    """`filename`, suffixed until no other session row stores that log path.

    Same-row replacement keeps the name; a name another row already references
    is made unique so a write never overwrites a file a different row names.
    """
    column = getattr(JournalSession, _LOG_COLUMN_BY_TYPE[log_type])

    def claimed(name):
        if db is None:
            return False
        path = os.path.join("instance", "logs", log_type, name)
        return db.query(JournalSession.id).filter(
            column == path, JournalSession.id != exclude_session_id).first() is not None

    if not claimed(filename):
        return filename
    stem, ext = os.path.splitext(filename)
    counter = 1
    while True:
        candidate = f"{stem}_{counter}{ext}"
        if not claimed(candidate):
            return candidate
        counter += 1


# === Derived image files ===

def thumb_path_for(image_path: str) -> str:
    """The thumbnail path that belongs beside a live image path."""
    return os.path.join(os.path.dirname(image_path),
                        "thumb_" + os.path.basename(image_path))


def remove_thumbnail(image_path: str) -> bool:
    """Delete the derived thumbnail of `image_path`, if one is on disk.

    A thumbnail is regenerated on first read (journal_rows.session_image_url for
    session photos, the project block in core.graph_dashboard for project
    images), so one left over from a replaced original is stale and must go.
    Best effort: a failure here must never fail the request that is replacing
    the original. Returns True when a file was removed.
    """
    try:
        path = thumb_path_for(image_path)
        if os.path.isfile(path):
            os.remove(path)
            return True
    except OSError as e:
        print(f"[THUMB] Could not remove thumbnail for {image_path}: {e}")
    return False


# === Data conversion helpers ===

import math

def calculate_dither_recommendation(
    main_pixel_size_um: float,
    main_focal_length_mm: float,
    guide_pixel_size_um: float,
    guide_focal_length_mm: float,
    desired_main_shift_px: int = 10
) -> dict:
    """
    Calculate dither pixel recommendation for guide-based capture systems (ASIAIR, etc.).

    The dither value in these systems is based on the guide camera's pixel scale,
    not the main camera. This function computes the recommended dither pixels
    to achieve a desired shift on the main sensor.

    Args:
        main_pixel_size_um: Main camera pixel size in micrometers
        main_focal_length_mm: Main telescope focal length in millimeters
        guide_pixel_size_um: Guide camera pixel size in micrometers
        guide_focal_length_mm: Guide scope focal length in millimeters
        desired_main_shift_px: Desired shift on main sensor in pixels (default 10)

    Returns:
        dict with:
            - main_scale_arcsec_px: Main camera plate scale
            - guide_scale_arcsec_px: Guide camera plate scale
            - ratio: Guide scale / main scale
            - raw_pixels: Unrounded dither pixels
            - recommended_pixels: Ceil-rounded dither pixels for ASIAIR
            - desired_main_shift_px: Input desired shift
        Returns None if any input is invalid (zero, negative, or None)
    """
    # Validate inputs - all must be positive non-zero values
    if not all(v is not None and v > 0 for v in [
        main_pixel_size_um, main_focal_length_mm,
        guide_pixel_size_um, guide_focal_length_mm
    ]):
        return None

    try:
        # Plate scale formula: (pixel_size_um / focal_length_mm) * 206.265 = arcsec/pixel
        main_scale = (main_pixel_size_um / main_focal_length_mm) * 206.265
        guide_scale = (guide_pixel_size_um / guide_focal_length_mm) * 206.265

        # Ratio of guide to main plate scale
        ratio = guide_scale / main_scale

        # Calculate raw pixels needed on guide camera
        raw_pixels = desired_main_shift_px / ratio

        # Round up for ASIAIR (conservative - ensures at least desired shift)
        recommended = math.ceil(raw_pixels)

        return {
            "main_scale_arcsec_px": round(main_scale, 2),
            "guide_scale_arcsec_px": round(guide_scale, 2),
            "ratio": round(ratio, 2),
            "raw_pixels": round(raw_pixels, 2),
            "recommended_pixels": recommended,
            "desired_main_shift_px": desired_main_shift_px,
        }
    except (ZeroDivisionError, ValueError, TypeError):
        return None


def safe_float(value_str):
    """Safely converts a string to a float, returning None if empty or invalid."""
    if value_str is None or str(value_str).strip() == "":
        return None
    try:
        return float(value_str)
    except (ValueError, TypeError):
        print(f"Warning: Could not convert '{value_str}' to float.")
        return None


def dither_display(session) -> str:
    """
    Returns a human-readable dither string.

    Uses structured fields if present, falls back to legacy dither_details.

    Args:
        session: A JournalSession instance

    Returns:
        A formatted dither string like "7 px, every 3 subs (disabled for Ha)"
        or the legacy dither_details value if structured fields are not set.
    """
    if session.dither_pixels is None:
        return session.dither_details or ''

    parts = [f"{session.dither_pixels} px"]

    if session.dither_every_n:
        if session.dither_every_n == 1:
            parts.append("every sub")
        else:
            parts.append(f"every {session.dither_every_n} subs")

    result = ', '.join(parts)

    if session.dither_notes:
        result += f" ({session.dither_notes})"

    return result


def safe_int(value_str):
    """Safely converts a string to an integer, returning None if empty or invalid."""
    if value_str is None or str(value_str).strip() == "":
        return None
    try:
        # Convert to float first to handle inputs like "10.0"
        return int(float(value_str))
    except (ValueError, TypeError, OverflowError):  # OverflowError: inf, 1e999
        print(f"Warning: Could not convert '{value_str}' to int.")
        return None


# The seven fixed filters every journal session can record subs/exposure for.
FIXED_FILTER_KEYS = ("L", "R", "G", "B", "Ha", "OIII", "SII")


def compute_integration_minutes(values):
    """Total integration time in minutes, recomputed from a session's synced
    columns — None when the session has no subs data.

    The single source of truth for
    JournalSession.calculated_integration_time_minutes. It mirrors the write
    path's formula (light subs × exposure, the seven fixed filters, then the
    session's custom filters), but iterates the STORED keys of
    `custom_filter_data` rather than the user's current UserCustomFilter
    definitions: a filter whose definition was deleted still counts toward the
    time the session recorded, and a session synced before its filter
    definition arrived is still counted in full.

    `values` is a Mapping (column name -> value) or an object exposing those
    attributes. Pure — no database access. Returns round(total/60.0, 1) when
    the total is positive, else None.
    """
    def _get(name):
        return values.get(name) if isinstance(values, Mapping) else getattr(values, name, None)

    def _num(value):
        if value is None or value == "":
            return 0
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return 0

    total = 0
    subs = _get("number_of_subs_light")
    exp = _get("exposure_time_per_sub_sec")
    if subs and exp:
        total += _num(subs) * _num(exp)
    for key in FIXED_FILTER_KEYS:
        total += _num(_get(f"filter_{key}_subs")) * _num(_get(f"filter_{key}_exposure_sec"))

    custom_raw = _get("custom_filter_data")
    if custom_raw:
        try:
            custom = json.loads(custom_raw)
        except (TypeError, ValueError):
            custom = {}
        if isinstance(custom, dict):
            for key, subs in custom.items():
                if key.startswith("filter_") and key.endswith("_subs"):
                    exp = custom.get(key[: -len("_subs")] + "_exposure_sec")
                    total += _num(subs) * _num(exp)

    return round(total / 60.0, 1) if total > 0 else None


def backfill_integration_minutes(db, *, dry_run=True, user_id=None):
    """Recompute calculated_integration_time_minutes for every journal session
    whose value is NULL (a synced session the receiver never recomputed).

    Returns {"scanned": n, "fillable": k, "no_subs": m, "filled": f}. In
    dry-run `filled` is 0 and nothing is written; a session with no subs data is
    left NULL (compute_integration_minutes returns None) and never written.

    The write is a bare Core UPDATE of the single column, so the sync
    change-tracking listener never sees it: sync_rev and sync_changed_at are
    left exactly as they are, and no tombstone or counter bump occurs.
    """
    query = db.query(JournalSession).filter(
        JournalSession.calculated_integration_time_minutes.is_(None))
    if user_id is not None:
        query = query.filter(JournalSession.user_id == user_id)

    scanned = 0
    fillable = []
    no_subs = 0
    for row in query.all():
        scanned += 1
        value = compute_integration_minutes(row)
        if value is None:
            no_subs += 1
        else:
            fillable.append((row.id, row.user_id, value))

    if dry_run:
        return {"scanned": scanned, "fillable": len(fillable),
                "no_subs": no_subs, "filled": 0}

    table = JournalSession.__table__
    for row_id, uid, value in fillable:
        db.execute(
            sa_update(table)
            .where(table.c.id == row_id, table.c.user_id == uid)
            .values(calculated_integration_time_minutes=value))
    db.commit()
    return {"scanned": scanned, "fillable": len(fillable),
            "no_subs": no_subs, "filled": len(fillable)}


# --- Usable subs and project exposure plans ----------------------------------
#
# A session's usable-sub counts are extra keys inside custom_filter_data, next
# to the custom filters' own subs/exposure keys:
#   light_usable            the main light subs (OSC)
#   filter_<K>_usable       a fixed filter (L, R, G, B, Ha, OIII, SII)
#   filter_<custom>_usable  a custom filter, by its filter_key
# None of them ends in "_subs", so compute_integration_minutes (captured time)
# and every older reader of the column skip them, and an older instance passes
# them through untouched. A missing key means "not sorted yet" (every taken sub
# counts as usable); 0 means none were usable.
LIGHT_USABLE_KEY = "light_usable"

# A project's exposure_plan is JSON text {filter key: target minutes}. Keys are
# the fixed filter names, a custom filter's filter_key, or "osc:" + the
# normalised name of an OSC session's main-light filter. The reserved entry
# "_labels" ({osc key: name as typed}) names OSC targets no session uses yet.
PLAN_OSC_PREFIX = "osc:"
PLAN_LABELS_KEY = "_labels"
PLAN_LABEL_MAX = 128        # journal_sessions.filter_used_session
PLAN_FORM_PREFIX = "plan_target_"
# A target added by filter name: plan_new_name_<n> + plan_new_hours_<n>.
PLAN_NEW_NAME_PREFIX = "plan_new_name_"
PLAN_NEW_HOURS_PREFIX = "plan_new_hours_"
PLAN_MAX_HOURS = 100000
# Matches every key custom_filter_key() can create, and "custom_" alone: up to
# 7.5.0 every label without a-z/0-9 (e.g. an all-CJK one) got that key.
_CUSTOM_PLAN_KEY = re.compile(r"^custom_[a-z0-9_]{0,40}$")


def custom_filter_key(label):
    """The filter_key of a new custom filter: "custom_" + a slug of its label.

    A label without any a-z/0-9 has no slug and gets a digest of itself, so the
    same label has the same key on every computer. Stored keys never change.
    """
    slug = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")[:40]
    if not slug:
        text = unicodedata.normalize("NFKC", label).casefold()
        slug = "x" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    return f"custom_{slug}"


def usable_key(filter_key):
    """The custom_filter_data key holding a filter's usable-sub count."""
    return f"filter_{filter_key}_usable"


def usable_form_keys(custom_filter_keys=()):
    """Every usable-subs key (and form field name): main light, the fixed
    filters, then the given custom filter keys."""
    return ([LIGHT_USABLE_KEY] + [usable_key(k) for k in FIXED_FILTER_KEYS]
            + [usable_key(k) for k in custom_filter_keys])


def parse_usable(value):
    """A submitted or stored usable-sub count as an int >= 0, else None."""
    if isinstance(value, bool):
        return None
    number = safe_int(value)
    return number if number is not None and number >= 0 else None


def apply_usable_fields(custom_data, form, custom_filter_keys):
    """Write the usable-subs fields of `form` into `custom_data` (a dict).

    Only submitted fields are touched: a field the form does not carry leaves
    its key as it is, and a submitted empty, negative or non-numeric value
    removes the key (= not sorted). Returns `custom_data`.
    """
    for key in usable_form_keys(custom_filter_keys):
        if key not in form:
            continue
        value = parse_usable(form.get(key))
        if value is None:
            custom_data.pop(key, None)
        else:
            custom_data[key] = value
    return custom_data


def cap_usable_fields(custom_data, session):
    """Lower every usable count in `custom_data` that is above the subs the
    session took with that filter. Unknown subs cap nothing. Call it once the
    session's own sub counts are set. Returns `custom_data`."""
    for key in usable_form_keys(
            k[len("filter_"):-len("_usable")] for k in list(custom_data)
            if k.startswith("filter_") and k.endswith("_usable")):
        if key not in custom_data:
            continue
        subs_key = ("number_of_subs_light" if key == LIGHT_USABLE_KEY
                    else key[:-len("_usable")] + "_subs")
        subs = parse_usable(getattr(session, subs_key, custom_data.get(subs_key)))
        usable = parse_usable(custom_data[key])
        if subs is not None and usable is not None and usable > subs:
            custom_data[key] = subs
    return custom_data


def _alnum_casefold(text):
    return "".join(ch for ch in (text or "").casefold() if ch.isalnum())


def osc_filter_plan_key(name):
    """The plan key of an OSC session's main-light filter: "osc:" + the name
    casefolded with only letters and digits kept, so "L-Extreme" and
    "l extreme" are both "osc:lextreme". A blank name is "Light"."""
    text = (name or "").strip() or "Light"
    return PLAN_OSC_PREFIX + (_alnum_casefold(text) or "light")


def normalize_plan_key(key):
    """A plan key in canonical form, or None when it names no filter."""
    if not isinstance(key, str):
        return None
    key = key.strip()
    if key in FIXED_FILTER_KEYS:
        return key
    if key.startswith(PLAN_OSC_PREFIX):
        rest = _alnum_casefold(key[len(PLAN_OSC_PREFIX):])
        return PLAN_OSC_PREFIX + rest if rest else None
    if _CUSTOM_PLAN_KEY.match(key):
        return key
    return None


def parse_exposure_plan(raw):
    """A project's exposure_plan as {filter key: target minutes > 0}.

    Accepts the stored JSON text or an already-parsed dict. Anything
    unreadable, and any entry that is not a known key with a positive whole
    number of minutes, is left out.
    """
    if not raw:
        return {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return {}
    if not isinstance(raw, dict):
        return {}
    plan = {}
    for key, minutes in raw.items():
        canonical = normalize_plan_key(key)
        if canonical is None or isinstance(minutes, bool):
            continue
        value = safe_int(minutes)
        if value is not None and 0 < value <= PLAN_MAX_HOURS * 60:
            plan[canonical] = value
    return plan


def parse_plan_labels(raw):
    """The names stored with a plan as {osc key: name}: only text that really
    normalises to its key."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return {}
    labels = raw.get(PLAN_LABELS_KEY) if isinstance(raw, dict) else None
    if not isinstance(labels, dict):
        return {}
    return {key: name.strip()[:PLAN_LABEL_MAX] for key, name in labels.items()
            if isinstance(name, str) and name.strip()
            and osc_filter_plan_key(name.strip()[:PLAN_LABEL_MAX]) == key}


def dump_exposure_plan(plan, labels=None):
    """JSON text for projects.exposure_plan. An empty plan is "{}", not NULL:
    in sync a NULL plan means "this side never had one" and is never sent
    over a value, while "{}" is a real, cleared plan. A label is stored only
    beside its target."""
    out = {k: int(v) for k, v in plan.items()}
    kept = {k: v for k, v in (labels or {}).items() if k in plan}
    if kept:
        out[PLAN_LABELS_KEY] = kept
    return json.dumps(out, sort_keys=True)


def normalize_exposure_plan_value(raw):
    """A plan value from an outside source (a YAML file) as stored JSON text,
    or None when there is no readable plan."""
    if raw is None:
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return None
    if not isinstance(raw, dict):
        return None
    return dump_exposure_plan(parse_exposure_plan(raw), parse_plan_labels(raw))


def plan_hours_to_minutes(value):
    """A submitted target in hours (decimals allowed) as whole minutes > 0;
    0 for "no target" (empty or zero); None for anything invalid (negative,
    non-numeric, absurdly large, or too small to be a minute)."""
    if value is None or not str(value).strip():
        return 0
    hours = safe_float(value)
    if hours is None or not isfinite(hours) or hours < 0 or hours > PLAN_MAX_HOURS:
        return None
    if hours == 0:
        return 0
    return int(round(hours * 60)) or None


def exposure_plan_from_form(current_raw, form):
    """The project's new exposure_plan text after a form save.

    Starts from the stored plan and applies every submitted
    plan_target_<filter key> field (hours): a positive value sets the target,
    empty or 0 removes it, an invalid one keeps the stored target. Fields the
    form does not carry leave their targets alone. Then the targets added by
    name: plan_new_name_<n> is a colour-camera filter as the user writes it,
    keyed exactly like a session with that filter, so a name that is already
    in the plan changes that target. A project that had no plan (NULL) and
    still has none stays NULL.
    """
    plan = parse_exposure_plan(current_raw)
    labels = parse_plan_labels(current_raw)
    for field in form:
        if not field.startswith(PLAN_FORM_PREFIX):
            continue
        key = normalize_plan_key(field[len(PLAN_FORM_PREFIX):])
        if key is None:
            continue
        minutes = plan_hours_to_minutes(form.get(field))
        if minutes:
            plan[key] = minutes
        elif minutes == 0:
            plan.pop(key, None)
    for field in form:
        if not field.startswith(PLAN_NEW_NAME_PREFIX):
            continue
        name = (form.get(field) or "").strip()[:PLAN_LABEL_MAX]
        minutes = plan_hours_to_minutes(
            form.get(PLAN_NEW_HOURS_PREFIX + field[len(PLAN_NEW_NAME_PREFIX):]))
        if name and minutes:
            key = osc_filter_plan_key(name)
            plan[key] = minutes
            labels.setdefault(key, name)
    if not plan and current_raw is None:
        return None
    return dump_exposure_plan(plan, labels)


def convert_to_native_python(val):
    """Converts a NumPy data type to a native Python type if necessary."""
    if isinstance(val, np.generic):
        return val.item()  # .item() is the key function here
    return val


def recursively_clean_numpy_types(data):
    """
    Recursively traverses a dict or list and converts any NumPy
    numeric types to native Python types. Needed before jsonify.
    """
    if isinstance(data, dict):
        return {key: recursively_clean_numpy_types(value) for key, value in data.items()}
    elif isinstance(data, list):
        return [recursively_clean_numpy_types(item) for item in data]
    elif isinstance(data, np.generic):
        return data.item()
    return data


# === Guiding RMS Quality Bands ===

# MUST STAY IN SYNC with GUIDING_RMS_FACTORS and GUIDING_RMS_MIN_SCALE in
# static/js/journal_section.js (updateGuidingRmsHint uses the same fractions
# of the rig's image scale, floored at the 1.0 arcsec/px minimum scale).
GUIDING_RMS_FACTORS = (1 / 3, 0.5, 1.0, 1.5)
GUIDING_RMS_MIN_SCALE = 1.0


def guiding_rms_limits(scale):
    """
    Guiding RMS band limits (arcsec) for the rig's image scale (arcsec/px).

    Returns (excellent, good, acceptable, borderline) upper limits, or None
    when scale is missing, non-numeric, or <= 0.
    Limits are max(scale, 1.0) x factor, rounded to 2 decimals half-up
    (floor(x * 100 + 0.5) / 100) to match the JS Math.round.
    """
    try:
        scale_f = float(scale)
    except (TypeError, ValueError):
        return None
    if not isfinite(scale_f) or scale_f <= 0:
        return None

    return tuple(floor(max(scale_f, GUIDING_RMS_MIN_SCALE) * factor * 100 + 0.5) / 100 for factor in GUIDING_RMS_FACTORS)


def guiding_rms_band(rms, scale):
    """
    Classify guiding RMS against the rig's image scale (arcsec/px).

    Returns 'excellent', 'good', 'acceptable', 'borderline' or 'unusable',
    or None when rms or scale is missing, non-numeric, or <= 0.
    Limits come from guiding_rms_limits(); the first band whose rounded
    limit rms does not exceed wins, above all four -> 'unusable'.
    """
    try:
        rms_f = float(rms)
    except (TypeError, ValueError):
        return None
    if not isfinite(rms_f) or rms_f <= 0:
        return None

    limits = guiding_rms_limits(scale)
    if limits is None:
        return None
    for band, limit in zip(('excellent', 'good', 'acceptable', 'borderline'), limits):
        if rms_f <= limit:
            return band
    return 'unusable'


# === Settings helpers ===

def load_effective_settings():
    """
    Determines the effective settings for telemetry and calculation precision
    based on the application mode (single-user vs. multi-user).
    """
    if nova.SINGLE_USER_MODE:
        # In single-user mode, read from the user's config file.
        g.sampling_interval = resolve_sampling_interval(g.user_config)
        # --- START FIX ---
        # Handle case where 'telemetry' key exists but is None
        telemetry_config = g.user_config.get('telemetry') or {}
        g.telemetry_enabled = telemetry_config.get('enabled', True)
        # --- END FIX ---

    else:
        # In multi-user mode, read from the .env file with hardcoded defaults.
        g.sampling_interval = resolve_sampling_interval(g.user_config)
        g.telemetry_enabled = os.environ.get('TELEMETRY_ENABLED', 'true').lower() == 'true'


def get_imaging_criteria():
    """
    Return normalized imaging criteria from the current user config (g.user_config)
    with safe defaults.
    """
    defaults = {
        "min_observable_minutes": 60,
        "min_max_altitude": 30,
        "max_moon_illumination": 20,
        "min_angular_separation": 30,
        "search_horizon_months": 6
    }
    try:
        cfg = getattr(g, 'user_config', {}) or {}
        raw = cfg.get("imaging_criteria") or {}
        out = dict(defaults) # Start with defaults

        if isinstance(raw, dict):
            def _update_key(key, cast_func):
                if key in raw and raw[key] is not None:
                    try:
                        out[key] = cast_func(str(raw[key]))
                    except (ValueError, TypeError):
                        pass # Keep default if parsing fails

            _update_key("min_observable_minutes", int)
            _update_key("min_max_altitude", float)
            _update_key("max_moon_illumination", int)
            _update_key("min_angular_separation", int)
            _update_key("search_horizon_months", int)

        # Clamp to sensible ranges
        out["min_observable_minutes"] = max(0, out.get("min_observable_minutes", 0))
        out["min_max_altitude"] = max(0.0, min(90.0, out.get("min_max_altitude", 0.0)))
        out["max_moon_illumination"] = max(0, min(100, out.get("max_moon_illumination", 100)))
        out["min_angular_separation"] = max(0, min(180, out.get("min_angular_separation", 0)))
        out["search_horizon_months"] = max(1, min(12, out.get("search_horizon_months", 1)))
        return out
    except Exception:
        return dict(defaults)


# === Session ID Generation ===

def generate_session_id():
    """Generates a unique session ID."""
    return uuid.uuid4().hex


# === Rig Metrics Computation ===

def _compute_rig_metrics_from_components(telescope: Optional["Component"],
                                          camera: Optional["Component"],
                                          reducer: Optional["Component"]):
    """
    Compute (effective_focal_length_mm, f_ratio, image_scale_arcsec_per_px, fov_w_arcmin)
    based on Component columns.
    telescope: uses focal_length_mm and aperture_mm
    camera: uses pixel_size_um and sensor_width_mm
    reducer: uses factor (e.g., 0.8 for reducer, 2.0 for extender)
    """
    try:
        if not telescope or not camera:
            return (None, None, None, None)
        fl = telescope.focal_length_mm
        ap = telescope.aperture_mm
        px = camera.pixel_size_um
        sw = camera.sensor_width_mm
        fac = reducer.factor if (reducer and reducer.factor is not None) else 1.0
        if fl is None or ap is None:
            return (None, None, None, None)
        efl = fl * fac if fl is not None else None
        f_ratio = (efl / ap) if (efl and ap) else None
        image_scale = (206.265 * px / efl) if (efl and px) else None
        fov_w_arcmin = (degrees(2 * atan((sw / 2.0) / efl)) * 60.0) if (sw and efl) else None
        return (efl, f_ratio, image_scale, fov_w_arcmin)
    except Exception as calc_err:
        logger.warning(f"[RIG METRICS] Failed to compute metrics for telescope={telescope.name if telescope else None}, camera={camera.name if camera else None}: {calc_err}")
        return (None, None, None, None)


# === Astro Context Loading ===

def load_full_astro_context():
    """
    Loads heavy astro data (locations, objects) into the global 'g' context.
    Assumes g.db_user and g.user_config are already populated.
    """
    # If this is already loaded for this request, don't do it again
    if hasattr(g, 'locations'):
        return

    # If there's no user, there's nothing to load
    if not hasattr(g, 'db_user') or not g.db_user:
        g.locations, g.active_locations, g.objects_list, g.objects_map = {}, {}, [], {}
        g.lat, g.lon, g.tz_name, g.selected_location = None, None, "UTC", None
        g.altitude_threshold = 20
        g.times_local, g.times_utc = [], []
        return

    # --- Cache check (Class A: pure DB reads) ---
    user_id = g.db_user.id
    cached = astro_context_cache.get(user_id)

    if cached is None:
        # --- Class A: DB block (only runs on cache miss) ---
        db = get_db()
        try:
            # --- Load Locations with Horizon Points (Fixes N+1 query) ---
            loc_rows = db.query(Location).options(
                selectinload(Location.horizon_points)
            ).filter_by(user_id=user_id).all()

            locations = {}

            for l in loc_rows:
                mask = [[hp.az_deg, hp.alt_min_deg] for hp in sorted(l.horizon_points, key=lambda p: p.az_deg)]
                loc_data = {
                    "db_id": l.id, "name": l.name, "lat": l.lat, "lon": l.lon,
                    "timezone": l.timezone, "altitude_threshold": l.altitude_threshold,
                    "is_default": l.is_default, "horizon_mask": mask, "active": l.active,
                    "comments": l.comments
                }
                locations[l.name] = loc_data

            # --- Load Objects ---
            obj_rows = db.query(AstroObject).filter_by(user_id=user_id).all()
            objects_list = []
            objects_map = {}
            alternative_names = {}
            projects = {}
            objects = []

            for o in obj_rows:
                obj_data = o.to_dict()
                objects_list.append(obj_data)
                objects.append(o.object_name)
                if o.object_name:
                    obj_key = o.object_name.lower()
                    objects_map[obj_key] = obj_data
                    alternative_names[obj_key] = o.common_name
                    projects[obj_key] = o.project_name

            astro_context_cache[user_id] = {
                'locations':         locations,
                'objects_list':      objects_list,
                'objects_map':       objects_map,
                'alternative_names': alternative_names,
                'projects':          projects,
                'objects':           objects,
            }
            cached = astro_context_cache[user_id]

        except Exception as e:
            print(f"Error in load_full_astro_context: {e}")
            traceback.print_exc()
            return

    # --- Populate Class A g attributes from cached dict ---
    g.locations         = cached['locations']
    g.objects_list      = cached['objects_list']
    g.objects_map       = cached['objects_map']
    g.alternative_names = cached['alternative_names']
    g.projects          = cached['projects']
    g.objects           = cached['objects']

    # --- Class B: Derived values (re-derived every request from cached A) ---
    g.active_locations = {
        name: loc for name, loc in g.locations.items()
        if loc.get('active')
    }
    default_loc_name = g.user_config.get("default_location")
    validated_location = default_loc_name
    if not default_loc_name or default_loc_name not in g.active_locations:
        validated_location = next(iter(g.active_locations), None)

    g.selected_location = validated_location
    g.altitude_threshold = resolve_altitude_threshold(g.user_config, g.locations.get(g.selected_location))

    if g.selected_location:
        loc_cfg = g.locations.get(g.selected_location, {})
        g.lat = loc_cfg.get("lat")
        g.lon = loc_cfg.get("lon")
        g.tz_name = loc_cfg.get("timezone", "UTC")
    else:
        g.lat, g.lon, g.tz_name = None, None, "UTC"

    # --- Class C: Time arrays (always compute fresh) ---
    if g.tz_name:
        local_tz = pytz.timezone(g.tz_name)
        local_date = datetime.now(local_tz).strftime('%Y-%m-%d')
        g.times_local, g.times_utc = get_common_time_arrays(g.tz_name, local_date, g.sampling_interval)
    else:
        g.times_local, g.times_utc = [], []

    # --- User-config compatibility mutations ---
    g.user_config["objects"] = g.objects_list
    g.user_config["locations"] = g.locations


# === RA/DEC Lookup ===

def list_simbad_common_names(ids):
    """
    Collect the human-readable "NAME ..." identifiers from a SIMBAD 'ids'
    value, ordered so the best candidate for a user to pick comes first.

    Pure function: no network, no astropy types. `ids` is the pipe-separated
    identifier string (e.g. "NAME Crab Nebula|NAME Crab|NGC  1952"). Returns a
    de-duplicated, sorted list of names (possibly empty).
    """
    if ids is None:
        return []
    if np.ma.is_masked(ids):
        return []
    if isinstance(ids, (bytes, bytearray)):
        try:
            ids = ids.decode('utf-8')
        except UnicodeDecodeError:
            return []
    if not isinstance(ids, str):
        return []

    seen = set()
    names = []
    for part in ids.split('|'):
        part = part.strip()
        if not part.startswith('NAME '):
            continue
        name = ' '.join(part[len('NAME '):].split()).strip()
        if not name or not any(c.islower() for c in name):
            continue
        if name in seen:
            continue
        seen.add(name)
        names.append(name)

    def sort_key(name):
        words = name.split()
        last_word = words[-1] if words else ''
        return (
            1 if any(c.isdigit() for c in name) else 0,
            0 if last_word in ('Nebula', 'Galaxy', 'Cluster') else 1,
            -len(name),
            name,
        )

    return sorted(names, key=sort_key)


def pick_simbad_common_name(names):
    """
    Best short name from list_simbad_common_names(): the first entry that
    contains no digit, or None if there is none. Pure function.
    """
    for name in names or []:
        if not any(c.isdigit() for c in name):
            return name
    return None


def _simbad_text_cell(result, column):
    """
    First-row text of a SIMBAD result column (column name matched in any case),
    with runs of whitespace collapsed. None when the column is missing, masked
    or empty.
    """
    col = next((c for c in result.colnames if c.lower() == column), None)
    if col is None:
        return None
    try:
        value = result[col][0]
    except Exception:
        return None
    if value is None or np.ma.is_masked(value):
        return None
    if isinstance(value, (bytes, bytearray)):
        value = value.decode('utf-8', errors='replace')
    text = ' '.join(str(value).split())
    return text or None


# Readable labels for common deep-sky SIMBAD object types, keyed by the short
# otype code SIMBAD returns. Codes and meanings from SIMBAD's otypedef table
# (Harvard mirror, 2026-11-26). Codes not listed here are shown as-is.
SIMBAD_OTYPE_LABELS = {
    # Galaxies
    "G": _l("Galaxy"),
    "AGN": _l("Active galaxy"),
    "LIN": _l("Active galaxy"),
    "SyG": _l("Seyfert galaxy"),
    "Sy1": _l("Seyfert galaxy"),
    "Sy2": _l("Seyfert galaxy"),
    "SBG": _l("Starburst galaxy"),
    "rG": _l("Radio galaxy"),
    "IG": _l("Interacting galaxies"),
    "PaG": _l("Pair of galaxies"),
    "GiP": _l("Galaxy in a pair"),
    "GiG": _l("Galaxy in a group"),
    "GiC": _l("Galaxy in a cluster"),
    "BiC": _l("Brightest galaxy in a cluster"),
    "LSB": _l("Low surface brightness galaxy"),
    "bCG": _l("Blue compact galaxy"),
    "EmG": _l("Emission-line galaxy"),
    "H2G": _l("HII galaxy"),
    # Groups and clusters of galaxies
    "ClG": _l("Cluster of galaxies"),
    "GrG": _l("Group of galaxies"),
    "CGG": _l("Compact group of galaxies"),
    # Nebulae
    "PN": _l("Planetary nebula"),
    "HII": _l("HII region"),
    "GNe": _l("Nebula"),
    "RNe": _l("Reflection nebula"),
    "DNe": _l("Dark nebula"),
    "SNR": _l("Supernova remnant"),
    # Star clusters
    "OpC": _l("Open cluster"),
    "GlC": _l("Globular cluster"),
    "Cl*": _l("Star cluster"),
    # Star formation
    "SFR": _l("Star-forming region"),
    "MoC": _l("Molecular cloud"),
}


def simbad_object_type_label(otype):
    """
    Readable, translated label for a SIMBAD otype code ("G" -> "Galaxy").
    Unknown codes come back unchanged; empty input gives None.
    """
    if not otype:
        return None
    label = SIMBAD_OTYPE_LABELS.get(otype)
    return str(label) if label is not None else otype


def get_ra_dec(object_name, objects_map=None):
    """
    Looks up RA/DEC and other details for an object.
    Prioritizes the provided objects_map (if given), then falls back to g.objects_map (in request context),
    then queries SIMBAD.
    """
    obj_key = object_name.lower()

    # --- Use the provided map first, then g, then None ---
    obj_map_to_use = objects_map  # Use the one passed in (e.g., from the worker thread)
    if obj_map_to_use is None and has_request_context():
        # Fallback to g ONLY if in a request context and no map was passed
        obj_map_to_use = getattr(g, 'objects_map', None)

    obj_entry = obj_map_to_use.get(obj_key) if obj_map_to_use else None  # Use the determined map

    # --- Define defaults ---
    default_type = "N/A"
    default_magnitude = "N/A"
    default_size = "N/A"
    default_sb = "N/A"
    default_project = "none"
    default_constellation = "N/A"
    default_active_project = False

    # --- Path 1: Object found in config (using obj_map_to_use) ---
    if obj_entry:
        ra_str = obj_entry.get("RA")
        dec_str = obj_entry.get("DEC")
        constellation_val = obj_entry.get("Constellation", default_constellation)
        type_val = obj_entry.get("Type", default_type)
        magnitude_val = obj_entry.get("Magnitude", default_magnitude)
        size_val = obj_entry.get("Size", default_size)
        sb_val = obj_entry.get("SB", default_sb)
        project_val = obj_entry.get("Project", default_project)
        common_name_val = obj_entry.get("Name", object_name)  # Uses "Name" for config form compatibility
        active_project_val = obj_entry.get("ActiveProject", default_active_project)

        if ra_str is not None and dec_str is not None:
            try:
                ra_hours_float = float(ra_str)
                dec_degrees_float = float(dec_str)
                if constellation_val in [None, "N/A", ""]:
                    try:
                        coords = SkyCoord(ra=ra_hours_float * u.hourangle, dec=dec_degrees_float * u.deg)
                        constellation_val = get_constellation(coords, short_name=True)
                    except Exception:
                        constellation_val = "N/A"
                return {
                    "Object": object_name, "Constellation": constellation_val, "Common Name": common_name_val,
                    "RA (hours)": ra_hours_float, "DEC (degrees)": dec_degrees_float, "Project": project_val,
                    "Type": type_val or default_type, "Magnitude": magnitude_val or default_magnitude,
                    "Size": size_val or default_size, "SB": sb_val or default_sb, "ActiveProject": active_project_val
                }
            except ValueError:
                # Return error but keep other config data
                return {
                    "Object": object_name, "Constellation": "N/A", "Common Name": "Error: Invalid RA/DEC in config",
                    "RA (hours)": None, "DEC (degrees)": None, "Project": project_val, "Type": type_val,
                    "Magnitude": magnitude_val, "Size": size_val, "SB": sb_val, "ActiveProject": active_project_val
                }
        # Fall through to SIMBAD if coordinates missing in config

    # --- Path 2: Object not in config OR missing coords -> Query SIMBAD ---
    project_to_use = obj_entry.get("Project", default_project) if obj_entry else default_project
    active_project_to_use = obj_entry.get("ActiveProject", default_active_project) if obj_entry else default_active_project

    not_found = False
    try:
        # Request standard coordinates. Our parsing logic handles both Decimal
        # (try block) and Sexagesimal (except block).
        result = simbad_service.query_object(
            object_name, fields=('main_id', 'ra', 'dec', 'otype', 'ids'))
        if result is None or len(result) == 0:
            not_found = True
            raise ValueError(f"No results for '{object_name}' in SIMBAD.")

        # Find the columns (handling the rename to generic 'ra'/'dec')
        ra_col = next((c for c in result.colnames if c.lower() in ['ra', 'ra(d)', 'ra_d']), 'ra')
        dec_col = next((c for c in result.colnames if c.lower() in ['dec', 'dec(d)', 'dec_d']), 'dec')

        val_ra = result[ra_col][0]
        val_dec = result[dec_col][0]

        # --- CRITICAL FIX: FORCE DEGREE CONVERSION ---
        # Since we requested ra(d), any numeric result IS degrees.
        # We unconditionally divide numeric results by 15.0 to get hours.
        try:
            # Try to treat as pure decimal degrees
            ra_float = float(val_ra)
            ra_hours_simbad = ra_float / 15.0  # 14.75 deg / 15 = 0.98 hours
            dec_degrees_simbad = float(val_dec)  # Dec is already in degrees
        except (ValueError, TypeError):
            # If Simbad ignored us and sent a string (e.g. "00 59 01"), use the parser
            ra_hours_simbad = hms_to_hours(str(val_ra))
            dec_degrees_simbad = dms_to_degrees(str(val_dec))

        try:
            coords = SkyCoord(ra=ra_hours_simbad * u.hourangle, dec=dec_degrees_simbad * u.deg)
            constellation_simbad = get_constellation(coords, short_name=True)
            constellation_name_simbad = get_constellation(coords)  # full Latin name
        except Exception:
            constellation_simbad = "N/A"
            constellation_name_simbad = None

        simbad_ids = result['ids'][0] if 'ids' in result.colnames and len(result['ids']) > 0 else None
        simbad_names = list_simbad_common_names(simbad_ids)
        return {
            "Object": object_name, "Constellation": constellation_simbad, "Common Name": object_name,
            "RA (hours)": ra_hours_simbad, "DEC (degrees)": dec_degrees_simbad, "Project": project_to_use,
            "Type": "N/A",
            "SIMBAD Names": simbad_names,
            "SIMBAD Name": pick_simbad_common_name(simbad_names),
            "SIMBAD Main ID": _simbad_text_cell(result, 'main_id'),
            "SIMBAD Object Type": _simbad_text_cell(result, 'otype'),
            "Constellation Name": constellation_name_simbad,
            "Magnitude": "N/A", "Size": "N/A", "SB": "N/A", "ActiveProject": active_project_to_use
        }
    except simbad_service.SimbadUnavailableError:
        return {
            "Object": object_name, "Constellation": "N/A",
            "Common Name": "SIMBAD unavailable",
            "RA (hours)": None, "DEC (degrees)": None, "Project": project_to_use, "Type": "N/A",
            "SIMBAD Names": [], "SIMBAD Name": None,
            "Magnitude": "N/A", "Size": "N/A", "SB": "N/A", "ActiveProject": active_project_to_use,
            "SIMBADUnavailable": True,
        }
    except Exception as ex:
        failed = {
            "Object": object_name, "Constellation": "N/A",
            "Common Name": f"Error: SIMBAD lookup failed ({type(ex).__name__})",
            "RA (hours)": None, "DEC (degrees)": None, "Project": project_to_use, "Type": "N/A",
            "SIMBAD Names": [], "SIMBAD Name": None,
            "Magnitude": "N/A", "Size": "N/A", "SB": "N/A", "ActiveProject": active_project_to_use
        }
        if not_found:
            failed["SIMBADNotFound"] = True
        return failed


# === Object Name Normalization ===

def normalize_object_name(name: str) -> str:
    """
    Converts messy object names into a standard primary key.
    This function is designed to handle user input and convert it
    to the canonical format.
    """
    if not name: return None
    name_str = str(name).strip().upper()
    if not name_str: return None  # Catches whitespace-only input

    # Skip regex rules on overlong input
    if len(name_str) > 100: return " ".join(name_str.split())

    # --- 1. Fix known "corrupt" inputs (add spaces/hyphens) ---
    # This list should mirror the rules from the Python repair script.

    # SH 2-155 -> SH2155 (Fix: SH2 + 1 or more digits)
    match = re.match(r'^(SH2)(\d+)$', name_str)
    if match: return f"SH 2-{match.group(2)}"

    # SH 2-155 -> SH2-155 (Fix: SH2- + 1 or more digits)
    match = re.match(r'^(SH2)-(\d+)$', name_str)
    if match: return f"SH 2-{match.group(2)}"

    # NGC 1976 -> NGC1976 (Fix: NGC + 1 or more digits)
    match = re.match(r'^(NGC)(\d+)$', name_str)
    if match: return f"NGC {match.group(2)}"

    # IC 1805 -> IC1805 (Fix: IC + 1 or more digits)
    match = re.match(r'^(IC)(\d+)$', name_str)
    if match: return f"IC {match.group(2)}"

    # VDB 1 -> VDB1
    match = re.match(r'^(VDB)(\d+)$', name_str)
    if match: return f"VDB {match.group(2)}"

    # GUM 16 -> GUM16
    match = re.match(r'^(GUM)(\d+)$', name_str)
    if match: return f"GUM {match.group(2)}"

    # TGU H1867 -> TGUH1867
    match = re.match(r'^(TGUH)(\d+)$', name_str)
    if match: return f"TGU H{match.group(2)}"

    # LHA 120-N 70 -> LHA120N70
    # The regex now splits 'N' and '70' into separate groups
    match = re.match(r'^(LHA)(\d+)(N)(\d+)$', name_str)
    if match: return f"LHA {match.group(2)}-{match.group(3)} {match.group(4)}"

    # SNR G180.0-01.7 -> SNRG180.001.7
    # Made first decimal match non-greedy with +?
    match = re.match(r'^(SNRG)(\d+\.\d+?)(\d+\.\d+)$', name_str)
    if match: return f"SNR G{match.group(2)}-{match.group(3)}"

    # CTA 1 -> CTA1
    match = re.match(r'^(CTA)(\d+)$', name_str)
    if match: return f"CTA {match.group(2)}"

    # HB 3 -> HB3
    match = re.match(r'^(HB)(\d+)$', name_str)
    if match: return f"HB {match.group(2)}"

    # PN ARO 121 -> PNARO121
    match = re.match(r'^(PNARO)(\d+)$', name_str)
    if match: return f"PN ARO {match.group(2)}"

    # LIESTO 1 -> LIESTO1
    match = re.match(r'^(LIESTO)(\d+)$', name_str)
    if match: return f"LIESTO {match.group(2)}"

    # PK 081-14.1 -> PK08114.1
    match = re.match(r'^(PK)(\d+)(\d{2}\.\d+)$', name_str)
    if match: return f"PK {match.group(2)}-{match.group(3)}"

    # PN G093.3-02.4 -> PNG093.302.4
    # Made first decimal match non-greedy with +?
    match = re.match(r'^(PNG)(\d+\.\d+?)(\d+\.\d+)$', name_str)
    if match: return f"PN G{match.group(2)}-{match.group(3)}"

    # WR 134 -> WR134
    match = re.match(r'^(WR)(\d+)$', name_str)
    if match: return f"WR {match.group(2)}"

    # ABELL 21 -> ABELL21
    match = re.match(r'^(ABELL)(\d+)$', name_str)
    if match: return f"ABELL {match.group(2)}"

    # BARNARD 33 -> BARNARD33
    match = re.match(r'^(BARNARD)(\d+)$', name_str)
    if match: return f"BARNARD {match.group(2)}"

    # --- 2. Fix simple space removal (M, IC, etc.) ---
    # This rule handles user input like "M 42"
    match = re.match(r'^(M)\s+(.*)$', name_str)
    if match:
        prefix = match.group(1)
        number_part = match.group(2).replace(" ", "")
        return prefix + number_part

    # --- 3. Default Fallback ---
    # For names that are already correct (e.g., "M42", "NGC 1976", "SH 2-155")
    # just collapse whitespace.
    return " ".join(name_str.split())


# === Request Parsing Helpers ===

def _parse_float_from_request(value, field_name="field"):
    """Helper to convert request values to float, raising a clear ValueError."""
    if value is None:
        raise ValueError(f"{field_name} is required and cannot be empty.")
    try:
        return float(value)
    except (ValueError, TypeError):
        raise ValueError(f"Invalid non-numeric value '{value}' received for {field_name}.")


# === Rig Sorting Helpers ===

def sort_rigs(rigs, sort_key: str):
    """Sort rigs by various criteria with None-safe handling."""
    # FIX: Add a fallback for None to prevent the AttributeError
    if not sort_key:
        sort_key = 'name-asc'  # A sensible default if no preference is set

    key, _, direction = sort_key.partition('-')
    reverse = (direction == 'desc')

    def to_num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    def getter(r):
        if key == 'name':
            return (r.get('rig_name') or '').lower()
        if key == 'fl':
            return to_num(r.get('effective_focal_length'))
        if key == 'fr':
            return to_num(r.get('f_ratio'))
        if key == 'scale':
            return to_num(r.get('image_scale'))
        if key == 'fovw':
            return to_num(r.get('fov_w_arcmin'))
        if key == 'recent':
            ts = r.get('updated_at') or r.get('created_at') or ''
            try:
                return datetime.fromisoformat(ts.replace('Z','+00:00'))
            except Exception:
                return r.get('rig_id') or ''
        # default to name
        return (r.get('rig_name') or '').lower()

    # sort with None-safe behavior (None values are sorted to the bottom)
    def none_safe(x):
        v = getter(x)
        return (v is None, v)

    return sorted(rigs, key=none_safe, reverse=reverse)


def get_locale():
    """
    Locale selector for Flask-Babel.
    Logged-out visitors: session choice, then nova_lang cookie, then the browser's first Accept-Language entry, then 'en'.
    Logged-in users: saved preference, then session, then browser preference, then 'en'.
    """
    # Logged-out visitors share the guest_user account, so its saved language is ignored
    if getattr(g, 'is_guest', False):
        supported = current_app.config['BABEL_SUPPORTED_LOCALES']
        session_lang = session.get('language')
        if session_lang in supported:
            return session_lang
        cookie_lang = request.cookies.get('nova_lang')
        if cookie_lang in supported:
            return cookie_lang
        # Only the highest-priority browser language counts (not best_match)
        for browser_lang, _quality in request.accept_languages:
            primary = browser_lang.replace('_', '-').split('-')[0].lower()
            return primary if primary in supported else 'en'
        return 'en'
    # Try user preference first (set by load_global_request_context)
    if hasattr(g, 'user_config') and g.user_config:
        user_lang = g.user_config.get('language')
        if user_lang and user_lang in current_app.config['BABEL_SUPPORTED_LOCALES']:
            return user_lang
    # Try session (for guest users)
    session_lang = session.get('language')
    if session_lang and session_lang in current_app.config['BABEL_SUPPORTED_LOCALES']:
        return session_lang
    # Fall back to browser preference
    browser_locale = request.accept_languages.best_match(current_app.config['BABEL_SUPPORTED_LOCALES'])
    if browser_locale:
        return browser_locale
    # Default
    return 'en'


def get_all_mobile_up_now_data(user, location, user_prefs_dict, objects_list, db=None):
    """
    Server-side function to get all data for the mobile 'Up Now' page in one pass.
    """
    # Pre-fetch framing status for the user, by object record_uid
    framed_uids = set()
    if db:
        try:
            framed_uids = framed_object_uids(db, user.id)
        except Exception:
            pass

    # --- 1. Get Location & Time Details ---
    try:
        lat = location.lat
        lon = location.lon
        tz_name = location.timezone
        local_tz = pytz.timezone(tz_name)
    except Exception as e:
        print(f"[Mobile Helper] Error getting location details: {e}")
        return []

    current_datetime_local = datetime.now(local_tz)

    # Determine "Observing Night" Date (Noon-to-Noon Logic)
    # Fixes bug where morning observations were snapping to the wrong day's noon
    if current_datetime_local.hour < 12:
        local_date = (current_datetime_local - timedelta(days=1)).strftime('%Y-%m-%d')
    else:
        local_date = current_datetime_local.strftime('%Y-%m-%d')

    # --- 2. Get Calculation Settings ---
    altitude_threshold = resolve_altitude_threshold(user_prefs_dict, location)

    sampling_interval = resolve_sampling_interval(user_prefs_dict)

    horizon_mask = [[hp.az_deg, hp.alt_min_deg] for hp in sorted(location.horizon_points, key=lambda p: p.az_deg)]
    location_name_key = location.name.lower().replace(' ', '_')

    # --- 3. Pre-calculate Moon Position ---
    try:
        time_obj_now = Time(datetime.now(pytz.utc))
        location_for_moon = EarthLocation(lat=lat * u.deg, lon=lon * u.deg)
        moon_coord = get_body('moon', time_obj_now, location_for_moon)
        frame_now = AltAz(obstime=time_obj_now, location=location_for_moon)
        moon_in_frame = moon_coord.transform_to(frame_now)
    except Exception:
        moon_in_frame = None  # Handle moon calc failure

    # Batch moon separation for all objects (per-object fallback in the loop)
    moon_sep_by_index = {}
    if moon_in_frame:
        try:
            batch_indices, batch_ra, batch_dec = [], [], []
            for obj_idx, obj_record in enumerate(objects_list):
                try:
                    obj_ra = float(obj_record.ra_hours)
                    obj_dec = float(obj_record.dec_deg)
                except (TypeError, ValueError):
                    continue
                batch_indices.append(obj_idx)
                batch_ra.append(obj_ra)
                batch_dec.append(obj_dec)
            if batch_indices:
                batch_coords = SkyCoord(ra=np.array(batch_ra) * u.hourangle, dec=np.array(batch_dec) * u.deg)
                batch_seps = batch_coords.transform_to(frame_now).separation(moon_in_frame).deg
                moon_sep_by_index = dict(zip(batch_indices, batch_seps))
        except Exception:
            moon_sep_by_index = {}

    # --- 4. Loop Through All Objects ---
    all_objects_data = []
    times_local = times_utc = None  # Computed once on the first cache miss

    for obj_idx, obj_record in enumerate(objects_list):
        try:
            object_name = obj_record.object_name
            ra = obj_record.ra_hours
            dec = obj_record.dec_deg

            if ra is None or dec is None:
                continue  # Skip objects with no coordinates

            # --- 5. Get Nightly Cached Data ---
            cache_key = f"{user.username}_{object_name.lower().replace(' ', '_')}_{local_date}_{lat:.4f}_{lon:.4f}_{altitude_threshold}_{sampling_interval}"
            if cache_key not in nightly_curves_cache:
                # Cache miss - calculate it now
                if times_utc is None:
                    times_local, times_utc = get_common_time_arrays(tz_name, local_date, sampling_interval)
                location_ephem = EarthLocation(lat=lat * u.deg, lon=lon * u.deg)
                sky_coord = SkyCoord(ra=ra * u.hourangle, dec=dec * u.deg)
                altaz_frame = AltAz(obstime=times_utc, location=location_ephem)
                altaz_coords = sky_coord.transform_to(altaz_frame)
                altitudes = altaz_coords.alt.deg
                azimuths = altaz_coords.az.deg
                transit_time = calculate_transit_time(ra, dec, lat, lon, tz_name, local_date)
                obs_duration, max_alt, _, _ = calculate_observable_duration_vectorized(
                    ra, dec, lat, lon, local_date, tz_name, altitude_threshold, sampling_interval,
                    horizon_mask=horizon_mask
                )
                fixed_time_utc_str = get_utc_time_for_local_11pm_on(local_date, tz_name)
                alt_11pm, az_11pm = ra_dec_to_alt_az(ra, dec, lat, lon, fixed_time_utc_str)
                is_obstructed_at_11pm = False
                if horizon_mask and len(horizon_mask) > 1:
                    sorted_mask = sorted(horizon_mask, key=lambda p: p[0])
                    required_altitude_11pm = interpolate_horizon(az_11pm, sorted_mask, altitude_threshold)
                    if alt_11pm >= altitude_threshold and alt_11pm < required_altitude_11pm:
                        is_obstructed_at_11pm = True

                nightly_curves_cache[cache_key] = {
                    "times_local": times_local, "altitudes": altitudes, "azimuths": azimuths,
                    "transit_time": transit_time,
                    "obs_duration_minutes": int(obs_duration.total_seconds() / 60) if obs_duration else 0,
                    "max_altitude": round(max_alt, 1) if max_alt is not None else "N/A",
                    "alt_11pm": f"{alt_11pm:.2f}", "az_11pm": f"{az_11pm:.2f}",
                    "is_obstructed_at_11pm": is_obstructed_at_11pm
                }

            cached_night_data = nightly_curves_cache[cache_key]

            # --- 6. Calculate Current Position ---
            now_utc = datetime.now(pytz.utc)
            time_diffs = [abs((t - now_utc).total_seconds()) for t in cached_night_data["times_local"]]
            current_index = np.argmin(time_diffs)
            current_alt = cached_night_data["altitudes"][current_index]
            current_az = cached_night_data["azimuths"][current_index]
            next_index = min(current_index + 1, len(cached_night_data["altitudes"]) - 1)
            next_alt = cached_night_data["altitudes"][next_index]
            trend = '–'
            if abs(next_alt - current_alt) > 0.01: trend = '↑' if next_alt > current_alt else '↓'

            # --- 7. Calculate Moon Separation ---
            angular_sep = "N/A"
            if moon_in_frame:
                try:
                    if obj_idx in moon_sep_by_index:
                        angular_sep = round(float(moon_sep_by_index[obj_idx]))
                    else:
                        obj_coord_sky = SkyCoord(ra=ra * u.hourangle, dec=dec * u.deg)
                        obj_in_frame = obj_coord_sky.transform_to(frame_now)
                        angular_sep = round(obj_in_frame.separation(moon_in_frame).deg)
                except Exception:
                    pass  # Keep N/A

            # --- 8. Assemble Final Dictionary ---
            all_objects_data.append({
                # Static data from the object record
                "Object": obj_record.object_name,
                "Common Name": obj_record.common_name or obj_record.object_name,
                "ActiveProject": obj_record.active_project,
                "has_framing": obj_record.record_uid in framed_uids,

                # Calculated data
                'Altitude Current': f"{current_alt:.2f}",
                'Azimuth Current': f"{current_az:.2f}",
                'Trend': trend,
                'Observable Duration (min)': cached_night_data['obs_duration_minutes'],
                'Max Altitude (°)': cached_night_data['max_altitude'],
                'Angular Separation (°)': angular_sep,
                "Type": obj_record.type or "N/A",
                "Constellation": obj_record.constellation or "",
            })
        except Exception as e:
            print(f"[Mobile Helper] Failed to process object {obj_record.object_name}: {e}")
            continue  # Skip this object

    return all_objects_data


def enable_user(username: str) -> bool:
    """
    Re-enable a previously disabled user.
    Returns True if the user was found and enabled, False otherwise.
    """
    from nova.auth import db as auth_db, User
    with current_app.app_context():
        user = auth_db.session.scalar(auth_db.select(User).where(User.username == username))
        if not user:
            return False
        try:
            user.active = True
            auth_db.session.commit()
            print(f"✅ Enabled user '{username}'.")
            return True
        except Exception as e:
            auth_db.session.rollback()
            print(f"❌ Failed to enable user '{username}': {e}")
            return False


def disable_user(username: str) -> bool:
    """
    Mark a user as inactive/disabled without deleting them.
    Returns True if the user was found and disabled, False otherwise.
    """
    from nova.auth import db as auth_db, User
    with current_app.app_context():
        user = auth_db.session.scalar(auth_db.select(User).where(User.username == username))
        if not user:
            return False
        try:
            user.active = False
            auth_db.session.commit()
            print(f"✅ Disabled user '{username}'.")
            return True
        except Exception as e:
            auth_db.session.rollback()
            print(f"❌ Failed to disable user '{username}': {e}")
            return False


def delete_user(username: str) -> bool:
    """
    Hard-delete a user's login, then purge their app.db data and files.
    Returns True if the login was deleted (even if the purge was incomplete,
    which is logged as a warning), False if not found, the user is in
    ADMIN_USERS, or the delete failed.
    """
    if username in ADMIN_USERS:
        logger.warning("[DELETE] Refused to delete admin account '%s'", username)
        return False
    from nova.auth import db as auth_db, User
    with current_app.app_context():
        user = auth_db.session.scalar(auth_db.select(User).where(User.username == username))
        if not user:
            return False
        try:
            auth_db.session.delete(user)
            auth_db.session.commit()
            print(f"✅ Deleted user '{username}' from DB.")
        except Exception as e:
            auth_db.session.rollback()
            print(f"❌ Failed to delete user '{username}': {e}")
            return False
        try:
            summary = purge_user_app_data(username, dry_run=False)
        except Exception as e:
            logger.warning("[DELETE] Deleted login '%s' but app data purge raised: %s", username, e)
            return True
        if summary["refused"] is not None or summary["file_errors"]:
            logger.warning("[DELETE] Deleted login '%s' but app data purge was incomplete: %s", username, summary)
        return True


def resolve_under_root(root: str, *parts, allow_root: bool = False) -> str:
    """Join `parts` under `root` and return the resolved absolute path, or "".

    The single containment check for every caller that builds a filesystem path
    from an untrusted name: rejects absolute parts and embedded NUL bytes,
    resolves symlinks, and refuses anything that resolves outside `root` (or is
    `root` itself unless `allow_root` is set). Returns "" for any refusal so a
    caller can treat it as "no safe path".
    """
    if any(p is None or os.path.isabs(str(p)) for p in parts):
        return ""
    if any("\x00" in str(p) for p in parts):
        return ""
    root_real = os.path.realpath(root)
    candidate = os.path.realpath(os.path.join(root_real, *(str(p) for p in parts)))
    try:
        within = os.path.commonpath([candidate, root_real])
    except ValueError:
        # Different drives (Windows), e.g. a "C:\\..." part vs a D:\\ root.
        return ""
    if within != root_real:
        return ""
    if not allow_root and candidate == root_real:
        return ""
    return candidate


def _path_within(path: str, base: str) -> bool:
    """True if `path` resolves to `base` itself or a location inside it."""
    if os.path.realpath(path) == os.path.realpath(base):
        return True
    return os.path.realpath(path).startswith(os.path.realpath(base) + os.sep)


def purge_user_app_data(username: str, dry_run: bool = True) -> dict:
    """
    Remove all app.db rows and on-disk files of a user whose login was
    already deleted from users.db.

    dry_run=True changes nothing and reports what would be removed.
    DB work runs in one transaction using explicit bulk statements (SQLite
    FKs are not enforced, so cascades are never relied on). Files are
    deleted only after a successful commit.
    """
    import glob as _glob
    from sqlalchemy import delete, update, select, func, and_, or_
    import nova.auth as _auth
    from nova.record_links import LINKS as _UID_LINKS

    summary = {
        "username": username,
        "user_id": None,
        "dry_run": dry_run,
        "refused": None,
        "deleted_rows": {},
        "nullified_references": {},
        "deleted_files": [],
        "file_errors": [],
        "caches_invalidated": [],
    }

    def _refuse(reason):
        logger.warning(f"[PURGE] Refusing to purge user '{username}': {reason}")
        summary["refused"] = reason
        return summary

    # --- Guards ---
    if not username or not str(username).strip():
        return _refuse("empty username")
    if username in ADMIN_USERS:
        return _refuse("user is in ADMIN_USERS")
    if username in ("default", "guest_user"):
        return _refuse("protected system user")
    if _auth.db is not None:
        try:
            login = _auth.db.session.scalar(
                _auth.db.select(_auth.User).where(_auth.User.username == username))
        except Exception as e:
            return _refuse(f"could not check users.db login table: {e}")
        if login is not None:
            return _refuse("login row still exists in users.db")

    # --- DB: collect ids and build statements ---
    db = SessionLocal.session_factory()  # own session: never commit a caller's pending work
    user_id = None
    session_ids = []
    log_paths = []        # (stored path, log_type) this user's rows reference
    shared_logs = set()   # log paths referenced by more than one distinct user
    foreign_logs = set()  # log paths referenced by at least one other user
    try:
        db_user = db.query(DbUser).filter_by(username=username).one_or_none()
        if db_user is not None:
            user_id = db_user.id
            summary["user_id"] = user_id

            def _ids(model):
                return list(db.scalars(select(model.id).where(model.user_id == user_id)))

            session_ids = _ids(JournalSession)
            _owners = log_path_owners(db)
            shared_logs = {p for p, o in _owners.items() if len(o) > 1}
            foreign_logs = {p for p, o in _owners.items() if o - {user_id}}
            log_paths = []
            for _log_row in db.query(JournalSession).filter(JournalSession.user_id == user_id).all():
                for _col, _type in (("asiair_log_content", "asiair"),
                                    ("phd2_log_content", "phd2"),
                                    ("nina_log_content", "nina")):
                    _val = getattr(_log_row, _col)
                    if _val and is_log_path(_val):
                        log_paths.append((_val, _type))
            project_ids = _ids(Project)
            location_ids = _ids(Location)
            rig_ids = _ids(Rig)
            component_ids = _ids(Component)

            # (summary key, table, where clause) — executed in this order
            deletes = [
                ("session_projects", session_projects,
                 or_(session_projects.c.session_id.in_(session_ids),
                     session_projects.c.project_id.in_(project_ids))),
                ("horizon_points", HorizonPoint.__table__,
                 HorizonPoint.location_id.in_(location_ids)),
            ]
            for model in (JournalSession, Project, SavedFraming, SavedView, Rig,
                          Component, AstroObject, Location, UiPref, UserCustomFilter):
                deletes.append((model.__tablename__, model.__table__, model.user_id == user_id))

            # (summary key, table, where clause, values) on OTHER users' rows.
            # The user_id filter only matters for dry-run counts; in a real run
            # the user's own rows are already gone.
            def _others(model):
                return or_(model.user_id.is_(None), model.user_id != user_id)

            nullifies = []
            for model in (AstroObject, Component, SavedView):
                nullifies.append((
                    f"{model.__tablename__}.original_user_id",
                    model.__table__,
                    and_(model.original_user_id == user_id, _others(model)),
                    {"original_user_id": None, "original_item_id": None},
                ))
            # Clearing an old link clears its record_uid (the sync rule for an empty link)
            rig_uid_cols = {link.old_col: link.uid_col for link in _UID_LINKS if link.table == "rigs"}
            nullifies += [
                ("journal_sessions.project_id", JournalSession.__table__,
                 and_(JournalSession.project_id.in_(project_ids), _others(JournalSession)),
                 {"project_id": None}),
                ("journal_sessions.rig_id_snapshot", JournalSession.__table__,
                 and_(JournalSession.rig_id_snapshot.in_(rig_ids), _others(JournalSession)),
                 {"rig_id_snapshot": None, "rig_record_uid": None}),
                ("saved_framings.rig_id", SavedFraming.__table__,
                 and_(SavedFraming.rig_id.in_(rig_ids), _others(SavedFraming)),
                 {"rig_id": None, "rig_record_uid": None}),
            ]
            for col in ("telescope_id", "camera_id", "reducer_extender_id",
                        "guide_telescope_id", "guide_camera_id"):
                column = getattr(Rig, col)
                nullifies.append((f"rigs.{col}", Rig.__table__,
                                  and_(column.in_(component_ids), _others(Rig)),
                                  {col: None, rig_uid_cols[col]: None}))

            if dry_run:
                for key, table, where in deletes:
                    summary["deleted_rows"][key] = db.scalar(
                        select(func.count()).select_from(table).where(where))
                for key, table, where, _values in nullifies:
                    summary["nullified_references"][key] = db.scalar(
                        select(func.count()).select_from(table).where(where))
                summary["deleted_rows"]["users"] = 1
            else:
                for key, table, where in deletes:
                    summary["deleted_rows"][key] = db.execute(delete(table).where(where)).rowcount
                for key, table, where, values in nullifies:
                    summary["nullified_references"][key] = db.execute(
                        update(table).where(where).values(**values)).rowcount
                summary["deleted_rows"]["users"] = db.execute(
                    delete(DbUser.__table__).where(DbUser.id == user_id)).rowcount
                # Instance sync: a purged user id must leave no sync state behind.
                # SQLite reuses row ids, so a user provisioned later must never
                # inherit this one's counter, tombstones, pairing or tokens.
                # Not reported in summary["deleted_rows"]: that shape is fixed.
                for _table, _column in (
                    (SyncCounter.__table__, SyncCounter.user_id),
                    (SyncTombstone.__table__, SyncTombstone.user_id),
                    (SyncState.__table__, SyncState.user_id),
                    (SyncToken.__table__, SyncToken.user_id),
                ):
                    db.execute(delete(_table).where(_column == user_id))
                db.commit()
        else:
            logger.info(f"[PURGE] No app.db user row for '{username}'; cleaning username-keyed files only.")
    except Exception as e:
        db.rollback()
        logger.error(f"[PURGE] DB purge failed for user '{username}', rolled back: {e}")
        summary["deleted_rows"] = {}
        summary["nullified_references"] = {}
        summary["refused"] = f"database error, rolled back: {e}"
        return summary
    finally:
        db.close()

    # --- Files: collect (path, base) pairs; everything must stay inside its base ---
    candidates = [(os.path.join(UPLOAD_FOLDER, username), UPLOAD_FOLDER)]
    if user_id is not None:
        # Instance sync keeps its own copies of a user's files under instance/:
        # files staged for a transfer that never completed, files moved
        # aside by a Download from server, and the accumulator of a push whose
        # upload never finished. All hold this user's bytes only.
        # The whole per-user directory is removed, not just the files in it: a
        # leftover epoch subdirectory (instance/replaced/<id>/<timestamp>/) must
        # go too.
        # Instance sync keeps its own copies of a user's files (two-phase job,
        # staging, files moved aside by a Download, the upload accumulator, the
        # push session and the pre-push snapshots). The path list lives in
        # nova.sync_job.cleanup_user_sync so it cannot drift from the layout the
        # job runner and engine actually use; the import is lazy to avoid a cycle.
        from nova.sync_job import cleanup_user_sync
        candidates.extend(cleanup_user_sync(user_id, instance_path=INSTANCE_PATH,
                                            backup_dir=BACKUP_DIR, cache_dir=CACHE_DIR))
    for name in (f"config_{username}.yaml", f"journal_{username}.yaml", f"rigs_{username}.yaml"):
        candidates.append((os.path.join(CONFIG_DIR, name), CONFIG_DIR))

    outlook_files = []
    if user_id is not None:
        sid_strs = {str(s) for s in session_ids}
        log_dirs = {"asiair": ASIAIR_LOGS_DIR, "phd2": PHD2_LOGS_DIR, "nina": NINA_LOGS_DIR}
        seen_log_paths = set()
        # Set A: logs referenced only by this user's rows (referential). A
        # stale-prefix path the user's rows still name is removed here.
        for value, log_type in log_paths:
            if value in shared_logs:
                continue
            base = log_dirs[log_type]
            abs_path = os.path.join(base, os.path.basename(value))
            if abs_path in seen_log_paths:
                continue
            seen_log_paths.add(abs_path)
            candidates.append((abs_path, base))
        # Set B: legacy — files whose numeric prefix is one of this user's
        # current session ids, so a superseded log (no row references it) still
        # goes. A path another user's row references is left alone.
        for log_type, log_dir in log_dirs.items():
            try:
                names = os.listdir(log_dir)
            except FileNotFoundError:
                continue
            except OSError as e:
                summary["file_errors"].append(f"{log_dir}: {e}")
                continue
            for name in names:
                head = name.split("_", 1)[0] if "_" in name else ""
                if head not in sid_strs:
                    continue
                value = os.path.join("instance", "logs", log_type, name)
                if value in foreign_logs:
                    continue
                abs_path = os.path.join(log_dir, name)
                if abs_path in seen_log_paths:
                    continue
                seen_log_paths.add(abs_path)
                candidates.append((abs_path, log_dir))
        # Enumerate the versions rather than globbing "heatmap_v*": a wildcard there
        # also matches another user's file (purging user 1 would match
        # heatmap_v7_12_1_...). Each pattern stays anchored to "{user_id}_".
        for pattern in (f"heatmap_v7_{user_id}_*", f"heatmap_v6_{user_id}_*"):
            for path in _glob.glob(os.path.join(CACHE_DIR, pattern)):
                candidates.append((path, CACHE_DIR))
        candidates.append((os.path.join(CACHE_DIR, f"import_conflicts_{user_id}.json"), CACHE_DIR))
        # Same patterns as delete_outlook_files, used only for reporting
        for pattern in (f"outlook_v4_{user_id}_*.json", f"outlook_v4_{user_id}_*_debug.yaml",
                        f"outlook_v3_{user_id}_*.json", f"outlook_v3_{user_id}_*_debug.yaml",
                        f"outlook_v2_{user_id}_*.json", f"outlook_v2_{user_id}_*_debug.yaml",
                        f"outlook_cache_({user_id}_*.json"):
            outlook_files.extend(_glob.glob(os.path.join(CACHE_DIR, pattern)))

    for path, base in candidates:
        if not os.path.lexists(path):
            continue
        if not _path_within(path, base):
            logger.warning(f"[PURGE] Skipping path outside {base}: {path}")
            summary["file_errors"].append(f"{path}: outside base folder")
            continue
        if dry_run:
            summary["deleted_files"].append(path)
            continue
        try:
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            else:
                os.remove(path)
            summary["deleted_files"].append(path)
        except Exception as e:
            logger.warning(f"[PURGE] Could not delete {path}: {e}")
            summary["file_errors"].append(f"{path}: {e}")

    if user_id is not None:
        if dry_run:
            summary["deleted_files"].extend(outlook_files)
        else:
            try:
                delete_outlook_files(user_id)
            except Exception as e:
                logger.warning(f"[PURGE] Could not delete outlook files for user {user_id}: {e}")
                summary["file_errors"].append(f"outlook files: {e}")
            for path in outlook_files:
                if os.path.lexists(path):
                    summary["file_errors"].append(f"{path}: still present after delete_outlook_files")
                else:
                    summary["deleted_files"].append(path)

    # --- In-memory caches ---
    cache_busts = [("nightly_curves_cache", bust_nightly_curves_cache, username),
                   ("observable_objects_cache", bust_observable_objects_cache, username)]
    if user_id is not None:
        cache_busts.insert(0, ("astro_context_cache", bust_astro_context_cache, user_id))
    for name, fn, arg in cache_busts:
        if dry_run:
            summary["caches_invalidated"].append(name)
            continue
        try:
            fn(arg)
            summary["caches_invalidated"].append(name)
        except Exception as e:
            logger.warning(f"[PURGE] Could not invalidate {name} for '{username}': {e}")

    # Other workers drop their in-memory copies on their next request
    if not dry_run:
        append_purge_note(user_id, username)

    logger.info(f"[PURGE] {'Dry run for' if dry_run else 'Purged'} user '{username}' "
                f"(id={user_id}): rows={summary['deleted_rows']}, "
                f"nullified={summary['nullified_references']}, files={len(summary['deleted_files'])}, "
                f"file_errors={len(summary['file_errors'])}")
    return summary


def find_orphaned_usernames() -> list[str]:
    """
    Usernames that still have app data (an app.db user row or a folder
    under UPLOAD_FOLDER) but no login in users.db. ADMIN_USERS, "default"
    and "guest_user" are never returned.

    Raises RuntimeError, and returns nothing, when the login list can't be
    trusted: SINGLE_USER_MODE is on, users.db can't be read, or it has
    zero logins (which would make every user look orphaned).
    """
    import nova.auth as _auth

    if nova.SINGLE_USER_MODE or _auth.db is None:
        raise RuntimeError("SINGLE_USER_MODE is on; there are no logins to compare against.")
    try:
        logins = set(_auth.db.session.scalars(_auth.db.select(_auth.User.username)))
    except Exception as e:
        raise RuntimeError(f"Could not read the users.db login table: {e}") from e
    if not logins:
        raise RuntimeError("users.db contains zero logins; refusing to treat every user as orphaned.")

    db = SessionLocal.session_factory()
    try:
        candidates = {name for (name,) in db.query(DbUser.username)}
    finally:
        db.close()
    try:
        with os.scandir(UPLOAD_FOLDER) as entries:
            candidates |= {e.name for e in entries if e.is_dir(follow_symlinks=False)}
    except FileNotFoundError:
        pass

    protected = set(ADMIN_USERS) | {"default", "guest_user"}
    return sorted(candidates - logins - protected)


def _read_yaml(path: str) -> tuple[dict | None, str | None]:
    """
    Safely reads and parses a YAML file, returning data and any error.

    Returns:
        A tuple of (data, error_message).
        - On success: (dict, None)
        - If file not found: ({}, None) -> Non-fatal, treated as empty.
        - On parsing/other error: (None, str) -> Fatal error with a message.
    """
    try:
        with open(path, 'r', encoding='utf-8') as f:
            # Successfully parse the file. An empty file will correctly result in `None`.
            data = yaml.safe_load(f) or {}
            return (data, None)

    except FileNotFoundError:
        # This is a normal, non-fatal condition. The user just doesn't have this file.
        return ({}, None)

    except yaml.YAMLError as e:
        # This is a FATAL syntax error in the YAML file.
        # We return None for the data to signal a hard failure.
        error_msg = f"Invalid YAML syntax in '{os.path.basename(path)}': {e}"
        print(f"[MIGRATION] {error_msg}")
        return (None, error_msg)

    except Exception as e:
        # Catch any other unexpected errors during file reading.
        error_msg = f"Cannot read file '{os.path.basename(path)}': {e}"
        print(f"[MIGRATION] {error_msg}")
        return (None, error_msg)

CATALOG_MANIFEST_TIMEOUT = 2  # seconds; the manifest list only, not pack downloads


def discover_catalog_packs() -> list[dict]:
    """Scan the central web repository for catalog packs."""
    global CATALOG_MANIFEST_CACHE
    now = time.time()

    # 1. Check if cache is valid
    if CATALOG_MANIFEST_CACHE["data"] is not None and now < CATALOG_MANIFEST_CACHE["expires"]:
        return CATALOG_MANIFEST_CACHE["data"]

    # --- THIS IS THE NEW LOGIC ---
    # Get the URL from the (possibly empty) config
    url_to_use = NOVA_CATALOG_URL
    if not url_to_use:
        # If it's not in the config, use the hardcoded default
        url_to_use = "https://catalogs.nova-tracker.com"
    # --- END NEW LOGIC ---

    # 2. Check if a URL is available (from either source)
    if not url_to_use:
        print("[CATALOG DISCOVER] No Catalog URL is configured. Catalog import is disabled.")
        return []

    manifest_url = f"{url_to_use.rstrip('/')}/manifest.json"

    try:
        # 3. Fetch new manifest
        print(f"[CATALOG DISCOVER] Fetching new manifest from {manifest_url}")
        # Short timeout: /config_form waits on this, so a slow or unreachable
        # catalog server must not hold the page. Pack downloads
        # (migration.load_catalog_pack) keep their own longer timeout.
        r = requests.get(manifest_url, timeout=CATALOG_MANIFEST_TIMEOUT)
        r.raise_for_status()  # Raise error for bad status (404, 500)
        packs = r.json()

        if not isinstance(packs, list):
            print(f"[CATALOG DISCOVER] Error: Manifest is not a valid JSON list.")
            return []

        # 4. Update cache (e.g., for 1 hour)
        CATALOG_MANIFEST_CACHE = {
            "data": packs,
            "expires": now + 3600 # 1 hour cache
        }
        return packs

    except requests.exceptions.RequestException as e:
        print(f"[CATALOG DISCOVER] Failed to fetch manifest: {e}")
        return CATALOG_MANIFEST_CACHE["data"] or []
    except json.JSONDecodeError as e:
        print(f"[CATALOG DISCOVER] Failed to parse manifest JSON: {e}")
        return CATALOG_MANIFEST_CACHE["data"] or []
    except Exception as e:
        print(f"[CATALOG DISCOVER] Error: {e}")
        return []


def is_safe_redirect_target(target: Optional[str]) -> bool:
    """Return True only if target is a safe intra-site relative redirect path.

    Mirrors the security checks in the login route (core.py): relative
    path only, no protocol-relative (//), no backslash, no control
    characters, and no scheme or netloc per urlsplit.
    """
    if not target or not target.startswith('/'):
        return False
    if target.startswith('//'):      # protocol-relative (//evil.com)
        return False
    if target.startswith('/\\'):     # browser path backslash quirk
        return False
    if '\\' in target:               # no backslash anywhere
        return False
    if any(ord(c) < 32 for c in target):  # browsers strip tabs/newlines
        return False
    parsed = urlsplit(target)
    if parsed.scheme or parsed.netloc:  # defense in depth
        return False
    return True


_USERNAME_RE = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.@-]{0,79}')


def is_valid_username(name) -> bool:
    """Return True only if name is a str of 1-80 chars from [A-Za-z0-9_.@-].

    The first character must not be '.', '@' or '-'. The 80-char cap matches
    the String(80) username columns on User and DbUser.
    """
    if not isinstance(name, str):
        return False
    return _USERNAME_RE.fullmatch(name) is not None
