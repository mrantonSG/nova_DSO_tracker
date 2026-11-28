"""Mass lookup: fill an object's missing details from SIMBAD, safely.

Used by the "Fetch details" progress window (core.stream_fetch_details) and the
bulk "Fetch Details" button (api.bulk_fetch_details). Not used by the add-object
search, which keeps nova_data_fetcher.get_astronomical_data and its fallbacks.

Rules:
- Only empty fields are filled; existing values are never overwritten.
- A missing constellation is computed locally from the stored RA/Dec. If it
  was the only gap, SIMBAD is not asked; if computing it then fails,
  fill_missing_details raises and the routes count the object as an error.
- A missing SB alone is computed from the stored magnitude and size, without
  asking SIMBAD.
- Newly written magnitude, size and SB are rounded to 2 decimals (strings).
- Otherwise a SIMBAD position query by the stored object ID. Its position
  must lie within tolerance of the stored position, or nothing from SIMBAD is
  saved. Only when the magnitude is missing does a second query ask for V.
- No VizieR, HyperLEDA or Stellarium calls.

fill_missing_details() changes the object in its session and never commits.
"""

import math

import astropy.units as u
from astropy.coordinates import SkyCoord, get_constellation

from modules import nova_data_fetcher, simbad_service

# Values that count as "missing" (the same list the routes used before).
MISSING_VALUES = (None, "", "N/A", "Not Found", "Fetch Error")

# Position query: columns of SIMBAD's basic table only, so every known object
# returns its row. V comes from the allfluxes view, which astroquery adds with
# an inner JOIN: an object without any flux would come back with 0 rows.
POSITION_FIELDS = ("main_id", "ra", "dec", "otype", "morph_type", "dimensions")
FLUX_FIELDS = ("V",)

BASE_TOLERANCE_ARCMIN = 10.0

# no_new_data: SIMBAD matched the position but has none of the missing values.
STATUSES = ("filled", "nothing_missing", "no_new_data", "mismatch", "not_found",
            "no_position", "simbad_unavailable")


def is_missing(value):
    return value is None or (isinstance(value, str) and value.strip() in MISSING_VALUES)


def _to_float(value):
    """float(value), or None when value is missing, unparsable or not finite."""
    if is_missing(value):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _rounded(value):
    """Newly written numbers: 2 decimals, as a string (like /fetch_object_details)."""
    return str(round(float(value), 2))


def _surface_brightness(magnitude, size):
    """SB string from the final magnitude and size (stored or newly filled), or None."""
    sb = nova_data_fetcher.calculate_surface_brightness(_to_float(magnitude), _to_float(size))
    return None if sb is None else _rounded(sb)


def tolerance_arcmin(stored_size, simbad_size):
    """10′ plus half the larger of the two sizes (arcmin); 10′ if neither is known."""
    sizes = [s for s in (stored_size, simbad_size) if s is not None and s > 0]
    return BASE_TOLERANCE_ARCMIN + (0.5 * max(sizes) if sizes else 0.0)


def _stored_coord(obj):
    ra_hours = _to_float(obj.ra_hours)
    dec_deg = _to_float(obj.dec_deg)
    if ra_hours is None or dec_deg is None or not -90.0 <= dec_deg <= 90.0:
        return None
    return SkyCoord(ra=ra_hours * u.hourangle, dec=dec_deg * u.deg)


def _result(status, changes=None, main_id=None, distance=None, tolerance=None,
            simbad_queried=False):
    return {
        "status": status,
        "changes": changes or {},
        "main_id": main_id,
        "distance_arcmin": None if distance is None else round(distance, 1),
        "tolerance_arcmin": None if tolerance is None else round(tolerance, 1),
        "simbad_queried": simbad_queried,
    }


def fill_missing_details(obj):
    """Fill obj's empty type / magnitude / size / sb / constellation.

    Returns {status, changes, main_id, distance_arcmin, tolerance_arcmin,
    simbad_queried}. ``changes`` maps field name -> new value for every field
    that was set on obj. Never commits. Raises only when the constellation
    was the only gap and could not be computed.
    """
    missing = {f for f in ("type", "magnitude", "size", "sb", "constellation")
               if is_missing(getattr(obj, f))}
    if not missing:
        return _result("nothing_missing")

    stored = _stored_coord(obj)
    if stored is None:
        return _result("no_position")

    changes = {}
    if "constellation" in missing:
        missing.discard("constellation")
        try:
            changes["constellation"] = get_constellation(stored, short_name=True)
        except Exception as exc:
            if not missing:
                # The only gap failed: an error, not "no_position" (the position
                # is there). The routes count it under "errors".
                raise
            print(f"[MASS LOOKUP] Constellation failed for {obj.object_name}: {exc}")

    if not missing:
        # Reached only with the constellation computed (a failure raised above).
        for field, value in changes.items():
            setattr(obj, field, value)
        return _result("filled", changes)

    if missing == {"sb"}:
        # SB alone is computed from the stored magnitude and size; no SIMBAD call.
        sb = _surface_brightness(obj.magnitude, obj.size)
        if sb is not None:
            changes["sb"] = sb
        for field, value in changes.items():
            setattr(obj, field, value)
        return _result("filled" if changes else "no_new_data", changes)

    def keep_local(status, **kw):
        # Only the locally computed constellation is kept.
        for field, value in changes.items():
            setattr(obj, field, value)
        return _result(status, changes, simbad_queried=True, **kw)

    try:
        table = simbad_service.query_object(obj.object_name, fields=POSITION_FIELDS)
    except simbad_service.SimbadUnavailableError as exc:
        print(f"[MASS LOOKUP] SIMBAD unavailable for {obj.object_name}: {exc}")
        return keep_local("simbad_unavailable")

    if table is None or len(table) == 0:
        return keep_local("not_found")

    main_id = nova_data_fetcher.simbad_table_text(table, ["main_id"])
    simbad_ra = _to_float(nova_data_fetcher.simbad_table_text(table, ["ra"]))
    simbad_dec = _to_float(nova_data_fetcher.simbad_table_text(table, ["dec"]))
    if simbad_ra is None or simbad_dec is None:
        # SIMBAD gave no position, so the match can't be checked: save nothing.
        return keep_local("mismatch", main_id=main_id)

    size_data = nova_data_fetcher.angular_size_from_simbad_table(table, obj.object_name)
    simbad_size = size_data["value"] if size_data else None
    stored_size = _to_float(obj.size)
    tolerance = tolerance_arcmin(stored_size, simbad_size)
    distance = stored.separation(
        SkyCoord(ra=simbad_ra * u.deg, dec=simbad_dec * u.deg)).arcminute

    if distance > tolerance:
        return keep_local("mismatch", main_id=main_id, distance=distance, tolerance=tolerance)

    magnitude = None
    if "magnitude" in missing:
        # Same ID, so the same object; 0 rows just means SIMBAD has no flux.
        try:
            flux_table = simbad_service.query_object(obj.object_name, fields=FLUX_FIELDS)
        except simbad_service.SimbadUnavailableError as exc:
            print(f"[MASS LOOKUP] SIMBAD unavailable for {obj.object_name}: {exc}")
            return keep_local("simbad_unavailable")
        if flux_table is not None and len(flux_table) > 0:
            magnitude = nova_data_fetcher.magnitude_from_simbad_table(flux_table, obj.object_name)

    if "type" in missing:
        obj_type = nova_data_fetcher.object_type_from_simbad_table(table, obj.object_name)
        if obj_type:
            changes["type"] = obj_type
    if magnitude is not None:
        changes["magnitude"] = _rounded(magnitude)
    if "size" in missing and simbad_size is not None:
        changes["size"] = _rounded(simbad_size)
    if "sb" in missing:
        sb = _surface_brightness(changes.get("magnitude", obj.magnitude),
                                 changes.get("size", obj.size))
        if sb is not None:
            changes["sb"] = sb

    for field, value in changes.items():
        setattr(obj, field, value)
    return _result("filled" if changes else "no_new_data", changes, main_id=main_id,
                   distance=distance, tolerance=tolerance, simbad_queried=True)


def new_summary():
    summary = {status: 0 for status in STATUSES}
    summary["not_checked"] = 0  # left out after SIMBAD became unavailable
    summary["errors"] = 0       # unexpected per-object failures
    return summary


def record(result, obj, summary, mismatches, not_found):
    """Add one result to the route's summary counts and lists."""
    summary[result["status"]] += 1
    if result["status"] == "mismatch":
        mismatches.append({
            "object": obj.object_name,
            "main_id": result["main_id"],
            "distance_arcmin": result["distance_arcmin"],
            "tolerance_arcmin": result["tolerance_arcmin"],
        })
    elif result["status"] == "not_found":
        not_found.append(obj.object_name)
