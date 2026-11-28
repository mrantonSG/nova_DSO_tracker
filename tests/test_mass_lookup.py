"""Safe mass lookup (nova.mass_lookup) and the two routes that use it.

SIMBAD answers come from raw responses captured from the Harvard mirror
(tests/fixtures/simbad/query_object_harvard_*.xml). Expected values are read
from those tables, never typed in; mismatch positions are computed offsets.
"""

import json
import os
from types import SimpleNamespace

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import SkyCoord, get_constellation
from astropy.io.votable import parse_single_table

from modules import nova_data_fetcher, simbad_service
from nova import mass_lookup
from nova.models import AstroObject, DbUser

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "simbad")
FIXTURE_FILES = {
    "PN A66 21": "query_object_harvard_pn_a66_21.xml",
    "M 31": "query_object_harvard_m_31.xml",
    "NGC 5985": "query_object_harvard_ngc_5985.xml",
    "Abell 21": "query_object_harvard_abell_21.xml",      # 0 rows
    "XYZQ 987654": "query_object_harvard_xyzq_987654.xml",  # 0 rows
    # Objects without any flux: the position query (no V) finds them.
    "NGC 6188": "query_object_harvard_position_ngc_6188.xml",
    "LDN 1251": "query_object_harvard_position_ldn_1251.xml",
}
# Answers to the V-only query. Names not listed here answer with their table
# above (the older captures carry V as well).
FLUX_FILES = {
    "NGC 6188": "query_object_harvard_flux_ngc_6188.xml",  # 0 rows: no flux
    "LDN 1251": "query_object_harvard_flux_ldn_1251.xml",  # 0 rows: no flux
}


def fixture_table(filename):
    return parse_single_table(os.path.join(FIXTURES, filename)).to_table()


def simbad_table(name):
    return fixture_table(FIXTURE_FILES[name])


def simbad_position(name):
    """(ra_hours, dec_deg) of the fixture's SIMBAD answer."""
    table = simbad_table(name)
    return float(table["ra"][0]) / 15.0, float(table["dec"][0])


def simbad_size(name):
    return nova_data_fetcher.angular_size_from_simbad_table(simbad_table(name), name)["value"]


def simbad_magnitude(name):
    return nova_data_fetcher.magnitude_from_simbad_table(simbad_table(name), name)


def two_dp(value):
    """Newly written numbers are stored rounded to 2 decimals, as strings."""
    return str(round(float(value), 2))


def expected_sb(magnitude, size):
    """SB from the final (already rounded) magnitude and size, rounded the same way."""
    return two_dp(nova_data_fetcher.calculate_surface_brightness(
        round(float(magnitude), 2), round(float(size), 2)))


def local_constellation(ra_hours, dec_deg):
    return get_constellation(SkyCoord(ra=ra_hours * u.hourangle, dec=dec_deg * u.deg),
                             short_name=True)


class FakeSimbad:
    """Stands in for simbad_service.query_object; records every call.

    ``calls`` lists position queries, ``flux_calls`` the V-only queries.
    """

    def __init__(self, tables=None, unavailable=(), flux_unavailable=()):
        self.calls = []
        self.flux_calls = []
        self.tables = tables or {}
        self.unavailable = set(unavailable)
        self.flux_unavailable = set(flux_unavailable)

    def __call__(self, object_name, fields=("main_id",), row_limit=1):
        if tuple(fields) == mass_lookup.FLUX_FIELDS:
            self.flux_calls.append(object_name)
            if object_name in self.flux_unavailable:
                raise simbad_service.SimbadUnavailableError("all hosts down (test)")
            if object_name in FLUX_FILES:
                return fixture_table(FLUX_FILES[object_name])
        else:
            assert tuple(fields) == mass_lookup.POSITION_FIELDS
            self.calls.append(object_name)
        if object_name in self.unavailable:
            raise simbad_service.SimbadUnavailableError("all hosts down (test)")
        if object_name in self.tables:
            return self.tables[object_name]
        if object_name in FIXTURE_FILES:
            return simbad_table(object_name)
        return simbad_table("XYZQ 987654")


@pytest.fixture
def fake_simbad(monkeypatch):
    fake = FakeSimbad()
    monkeypatch.setattr(simbad_service, "query_object", fake)
    return fake


def make_obj(name, ra_hours, dec_deg, **fields):
    values = {"type": None, "magnitude": None, "size": None, "sb": None, "constellation": None}
    values.update(fields)
    return SimpleNamespace(object_name=name, ra_hours=ra_hours, dec_deg=dec_deg, **values)


# ---------------------------------------------------------------------------
# Core: fill_missing_details
# ---------------------------------------------------------------------------

def test_fills_every_missing_field_when_position_matches(fake_simbad):
    ra, dec = simbad_position("M 31")
    obj = make_obj("M 31", ra, dec)

    result = mass_lookup.fill_missing_details(obj)

    table = simbad_table("M 31")
    assert result["status"] == "filled"
    assert result["main_id"] == nova_data_fetcher.simbad_table_text(table, ["main_id"])
    assert obj.type == nova_data_fetcher.object_type_from_simbad_table(table, "M 31")
    assert obj.magnitude == two_dp(simbad_magnitude("M 31"))
    assert obj.size == two_dp(simbad_size("M 31"))
    assert obj.sb == expected_sb(simbad_magnitude("M 31"), simbad_size("M 31"))
    assert obj.constellation == local_constellation(ra, dec)
    assert result["distance_arcmin"] == 0.0
    assert result["tolerance_arcmin"] == round(10 + 0.5 * simbad_size("M 31"), 1)
    assert set(result["changes"]) == {"type", "magnitude", "size", "sb", "constellation"}
    assert fake_simbad.calls == ["M 31"]
    assert fake_simbad.flux_calls == ["M 31"]


def test_fills_only_empty_fields_and_keeps_existing_values(fake_simbad):
    ra, dec = simbad_position("NGC 5985")
    obj = make_obj("NGC 5985", ra, dec, type="My own type", magnitude="N/A",
                   size="", sb="Fetch Error", constellation="XYZ")

    result = mass_lookup.fill_missing_details(obj)

    assert result["status"] == "filled"
    assert obj.type == "My own type"
    assert obj.constellation == "XYZ"
    assert obj.magnitude == two_dp(simbad_magnitude("NGC 5985"))
    assert obj.size == two_dp(simbad_size("NGC 5985"))
    assert set(result["changes"]) == {"magnitude", "size", "sb"}


def test_mismatch_saves_nothing_from_simbad(fake_simbad):
    ra, dec = simbad_position("PN A66 21")
    obj = make_obj("PN A66 21", ra, dec + 1.0, constellation="Keep")

    result = mass_lookup.fill_missing_details(obj)

    assert result["status"] == "mismatch"
    assert result["changes"] == {}
    assert (obj.type, obj.magnitude, obj.size, obj.sb) == (None, None, None, None)
    assert obj.constellation == "Keep"
    assert result["main_id"] == nova_data_fetcher.simbad_table_text(
        simbad_table("PN A66 21"), ["main_id"])
    assert result["distance_arcmin"] == pytest.approx(60.0, abs=0.1)
    assert result["tolerance_arcmin"] == round(10 + 0.5 * simbad_size("PN A66 21"), 1)


def test_mismatch_keeps_only_the_local_constellation(fake_simbad):
    ra, dec = simbad_position("PN A66 21")
    obj = make_obj("PN A66 21", ra, dec + 1.0)

    result = mass_lookup.fill_missing_details(obj)

    assert result["status"] == "mismatch"
    assert result["changes"] == {"constellation": local_constellation(ra, dec + 1.0)}
    assert obj.type is None and obj.size is None


def test_stored_size_widens_the_tolerance(fake_simbad):
    ra, dec = simbad_position("PN A66 21")
    obj = make_obj("PN A66 21", ra, dec + 1.0, size="200")  # 10′ + 100′ > 60′

    result = mass_lookup.fill_missing_details(obj)

    assert result["status"] == "filled"
    assert result["tolerance_arcmin"] == 110.0
    assert obj.size == "200"


def test_tolerance_is_ten_arcmin_without_sizes():
    assert mass_lookup.tolerance_arcmin(None, None) == 10.0
    assert mass_lookup.tolerance_arcmin(4.0, 20.0) == 20.0


def test_not_found_changes_nothing(fake_simbad):
    obj = make_obj("Abell 21", *simbad_position("PN A66 21"), constellation="Gem")

    result = mass_lookup.fill_missing_details(obj)

    assert result["status"] == "not_found"
    assert result["changes"] == {}
    assert obj.type is None
    assert fake_simbad.calls == ["Abell 21"]


def test_constellation_only_makes_no_simbad_call(fake_simbad):
    obj = make_obj("NGC 5985", *simbad_position("NGC 5985"),
                   type="SBbc", magnitude="11.0", size="5.5", sb="13.4")

    result = mass_lookup.fill_missing_details(obj)

    assert result["status"] == "filled"
    assert result["simbad_queried"] is False
    assert obj.constellation == local_constellation(*simbad_position("NGC 5985"))
    assert fake_simbad.calls == []


@pytest.fixture
def constellation_fails(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("constellation boundaries unavailable (test)")
    monkeypatch.setattr(mass_lookup, "get_constellation", boom)


def test_constellation_only_failure_raises(fake_simbad, constellation_fails):
    # The position is stored, so this is an error, not "no_position".
    obj = make_obj("NGC 5985", *simbad_position("NGC 5985"),
                   type="SBbc", magnitude="11.0", size="5.5", sb="13.4")

    with pytest.raises(RuntimeError):
        mass_lookup.fill_missing_details(obj)

    assert obj.constellation is None
    assert fake_simbad.calls == []


def test_constellation_failure_with_other_gaps_still_asks_simbad(fake_simbad,
                                                                 constellation_fails):
    obj = make_obj("NGC 5985", *simbad_position("NGC 5985"))

    result = mass_lookup.fill_missing_details(obj)

    assert result["status"] == "filled"
    assert "constellation" not in result["changes"]
    assert obj.constellation is None
    assert obj.size == two_dp(simbad_size("NGC 5985"))
    assert fake_simbad.calls == ["NGC 5985"]


def test_nothing_missing_makes_no_simbad_call(fake_simbad):
    obj = make_obj("M 31", 0.7, 41.0, type="G", magnitude="3", size="1", sb="1",
                   constellation="And")
    assert mass_lookup.fill_missing_details(obj)["status"] == "nothing_missing"
    assert fake_simbad.calls == []


def test_stored_magnitude_zero_is_kept_and_used_for_sb(fake_simbad):
    obj = make_obj("M 31", *simbad_position("M 31"), magnitude="0.0", constellation="And")

    mass_lookup.fill_missing_details(obj)

    assert obj.magnitude == "0.0"
    assert obj.sb == expected_sb(0.0, simbad_size("M 31"))


def test_simbad_magnitude_zero_is_written(fake_simbad):
    table = simbad_table("M 31")
    table["V"][0] = 0.0
    fake_simbad.tables["M 31"] = table
    obj = make_obj("M 31", *simbad_position("M 31"), constellation="And")

    mass_lookup.fill_missing_details(obj)

    assert obj.magnitude == "0.0"


def test_sb_is_left_alone_when_present(fake_simbad):
    obj = make_obj("M 31", *simbad_position("M 31"), sb="99.9", constellation="And")
    mass_lookup.fill_missing_details(obj)
    assert obj.sb == "99.9"


def test_sb_alone_missing_is_computed_locally_without_simbad(fake_simbad):
    obj = make_obj("M 31", *simbad_position("M 31"), type="G", magnitude="4.0", size="100",
                   constellation="And")

    result = mass_lookup.fill_missing_details(obj)

    assert result["status"] == "filled"
    assert result["simbad_queried"] is False
    assert result["changes"] == {"sb": expected_sb(4.0, 100.0)}
    assert (obj.magnitude, obj.size) == ("4.0", "100")
    assert fake_simbad.calls == []


def test_sb_alone_missing_without_usable_magnitude_is_no_new_data(fake_simbad):
    obj = make_obj("M 31", *simbad_position("M 31"), type="G", magnitude="8.4 (B)",
                   size="100", constellation="And")

    result = mass_lookup.fill_missing_details(obj)

    assert result["status"] == "no_new_data"
    assert result["simbad_queried"] is False
    assert result["changes"] == {}
    assert obj.sb is None
    assert fake_simbad.calls == []


def test_written_values_are_rounded_to_two_decimals(fake_simbad):
    obj = make_obj("NGC 5985", *simbad_position("NGC 5985"), constellation="Dra")

    mass_lookup.fill_missing_details(obj)

    for value in (obj.magnitude, obj.size, obj.sb):
        assert len(value.split(".")[1]) <= 2, value
    assert float(obj.size) == round(simbad_size("NGC 5985"), 2)


def test_position_query_leaves_out_fluxes():
    # SIMBAD adds V through an inner JOIN on allfluxes: with V in the same
    # query, an object without any flux comes back with 0 rows.
    assert "V" not in mass_lookup.POSITION_FIELDS
    for name in FLUX_FILES:
        combined = fixture_table(f"query_object_harvard_{name.lower().replace(' ', '_')}.xml")
        assert len(combined) == 0          # the old combined query
        assert len(simbad_table(name)) == 1  # the position query


@pytest.mark.parametrize("name", ["NGC 6188", "LDN 1251"])
def test_object_without_flux_is_found_and_filled(fake_simbad, name):
    ra, dec = simbad_position(name)
    obj = make_obj(name, ra, dec, constellation="XYZ")

    result = mass_lookup.fill_missing_details(obj)

    table = simbad_table(name)
    size = nova_data_fetcher.angular_size_from_simbad_table(table, name)
    assert result["status"] == "filled"
    assert result["main_id"] == nova_data_fetcher.simbad_table_text(table, ["main_id"])
    assert obj.type == nova_data_fetcher.object_type_from_simbad_table(table, name)
    assert obj.magnitude is None   # SIMBAD has no flux for it
    assert obj.sb is None          # no magnitude, so no SB
    assert obj.size == (two_dp(size["value"]) if size else None)
    assert fake_simbad.calls == [name]
    assert fake_simbad.flux_calls == [name]


def test_no_flux_with_only_magnitude_missing_is_no_new_data(fake_simbad):
    ra, dec = simbad_position("NGC 6188")
    obj = make_obj("NGC 6188", ra, dec, type="ISM", size="20", sb="22",
                   constellation="Ara")

    result = mass_lookup.fill_missing_details(obj)

    assert result["status"] == "no_new_data"
    assert result["simbad_queried"] is True
    assert obj.magnitude is None
    assert fake_simbad.flux_calls == ["NGC 6188"]


def test_flux_query_only_when_magnitude_is_missing(fake_simbad):
    ra, dec = simbad_position("M 31")
    obj = make_obj("M 31", ra, dec, magnitude="3.4", constellation="And")

    result = mass_lookup.fill_missing_details(obj)

    assert result["status"] == "filled"
    assert obj.magnitude == "3.4"
    assert fake_simbad.calls == ["M 31"]
    assert fake_simbad.flux_calls == []


def test_flux_query_skipped_on_mismatch(fake_simbad):
    ra, dec = simbad_position("M 31")
    obj = make_obj("M 31", ra, dec + 5.0)

    result = mass_lookup.fill_missing_details(obj)

    assert result["status"] == "mismatch"
    assert fake_simbad.flux_calls == []


def test_simbad_unavailable_on_flux_query_keeps_only_the_constellation(monkeypatch):
    fake = FakeSimbad(flux_unavailable={"M 31"})
    monkeypatch.setattr(simbad_service, "query_object", fake)
    ra, dec = simbad_position("M 31")
    obj = make_obj("M 31", ra, dec)

    result = mass_lookup.fill_missing_details(obj)

    assert result["status"] == "simbad_unavailable"
    assert set(result["changes"]) == {"constellation"}
    assert obj.type is None and obj.size is None and obj.magnitude is None


def test_unparsable_position_is_no_position(fake_simbad):
    obj = make_obj("M 31", 0.7, 95.0)
    result = mass_lookup.fill_missing_details(obj)
    assert result["status"] == "no_position"
    assert result["changes"] == {}
    assert obj.constellation is None
    assert fake_simbad.calls == []


def test_simbad_unavailable_keeps_the_local_constellation(fake_simbad):
    fake_simbad.unavailable.add("M 31")
    ra, dec = simbad_position("M 31")
    obj = make_obj("M 31", ra, dec)

    result = mass_lookup.fill_missing_details(obj)

    assert result["status"] == "simbad_unavailable"
    assert result["changes"] == {"constellation": local_constellation(ra, dec)}
    assert obj.type is None


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@pytest.fixture
def no_sleep(monkeypatch):
    pauses = []
    monkeypatch.setattr("nova.blueprints.core.time.sleep", pauses.append)
    return pauses


def _user(db_session):
    return db_session.query(DbUser).filter_by(username="default").one()


def _reset_objects(db_session, *specs):
    """Replace the fixture's objects with (name, ra_hours, dec_deg, fields) specs."""
    user = _user(db_session)
    db_session.query(AstroObject).filter_by(user_id=user.id).delete()
    for name, ra, dec, fields in specs:
        db_session.add(AstroObject(user_id=user.id, object_name=name, ra_hours=ra,
                                   dec_deg=dec, **fields))
    db_session.commit()


def _stored(db_session, name):
    db_session.expire_all()
    return db_session.query(AstroObject).filter_by(
        user_id=_user(db_session).id, object_name=name).one()


def _sse_events(response):
    lines = response.get_data(as_text=True).split("\n")
    return [json.loads(line[len("data: "):]) for line in lines if line.startswith("data: ")]


@pytest.fixture
def stream_db(db_session, monkeypatch):
    # The stream opens its own session via core.SessionLocal; give it the test one.
    monkeypatch.setattr("nova.blueprints.core.SessionLocal", lambda: db_session)
    return db_session


def _mixed_library():
    ngc_ra, ngc_dec = simbad_position("NGC 5985")
    pn_ra, pn_dec = simbad_position("PN A66 21")
    return [
        ("NGC 5985", ngc_ra, ngc_dec, {"type": "Galaxy"}),
        ("PN A66 21", pn_ra, pn_dec + 1.0, {}),
        ("Abell 21", pn_ra, pn_dec, {"constellation": "Gem"}),
        ("Complete", 1.0, 10.0, {"type": "G", "magnitude": "1", "size": "1", "sb": "1",
                                 "constellation": "Psc"}),
    ]


def test_stream_reports_summary_and_lists(client, stream_db, fake_simbad, no_sleep):
    _reset_objects(stream_db, *_mixed_library())

    events = _sse_events(client.get("/stream_fetch_details"))

    final = events[-1]
    assert final["done"] is True and final["progress"] == 100
    assert final["summary"]["filled"] == 1
    assert final["summary"]["mismatch"] == 1
    assert final["summary"]["not_found"] == 1
    assert final["summary"]["nothing_missing"] == 1
    assert final["not_found"] == ["Abell 21"]
    [mismatch] = final["mismatches"]
    assert mismatch["object"] == "PN A66 21"
    assert mismatch["main_id"] == nova_data_fetcher.simbad_table_text(
        simbad_table("PN A66 21"), ["main_id"])
    assert mismatch["distance_arcmin"] == pytest.approx(60.0, abs=0.1)
    assert mismatch["tolerance_arcmin"] == round(10 + 0.5 * simbad_size("PN A66 21"), 1)
    assert final["simbad_unavailable"] is False
    # NGC 5985 filled + PN A66 21's local constellation
    assert final["modified"] == 2
    # One pause after each SIMBAD call
    assert len(no_sleep) == len(fake_simbad.calls) == 3

    ngc = _stored(stream_db, "NGC 5985")
    assert ngc.type == "Galaxy"
    assert ngc.size == two_dp(simbad_size("NGC 5985"))
    pn = _stored(stream_db, "PN A66 21")
    assert (pn.type, pn.magnitude, pn.size, pn.sb) == (None, None, None, None)


def test_stream_stops_on_simbad_unavailable_and_keeps_earlier_fills(
        client, stream_db, fake_simbad, no_sleep):
    ngc_ra, ngc_dec = simbad_position("NGC 5985")
    m31_ra, m31_dec = simbad_position("M 31")
    pn_ra, pn_dec = simbad_position("PN A66 21")
    _reset_objects(stream_db,
                   ("NGC 5985", ngc_ra, ngc_dec, {}),
                   ("M 31", m31_ra, m31_dec, {"constellation": "And"}),
                   ("PN A66 21", pn_ra, pn_dec, {}))
    fake_simbad.unavailable.add("M 31")

    final = _sse_events(client.get("/stream_fetch_details"))[-1]

    assert fake_simbad.calls == ["NGC 5985", "M 31"]
    assert final["simbad_unavailable"] is True
    assert final["summary"]["filled"] == 1
    assert final["summary"]["simbad_unavailable"] == 1
    assert final["summary"]["not_checked"] == 1
    # Committed: the stream's session was closed, the fill is still there.
    assert _stored(stream_db, "NGC 5985").size == two_dp(simbad_size("NGC 5985"))
    assert _stored(stream_db, "M 31").type is None
    assert _stored(stream_db, "PN A66 21").type is None


def test_stream_with_zero_objects(client, stream_db, fake_simbad, no_sleep):
    _reset_objects(stream_db)

    events = _sse_events(client.get("/stream_fetch_details"))

    assert not any("error" in e for e in events)
    final = events[-1]
    assert final["done"] is True
    assert final["modified"] == 0
    assert all(n == 0 for n in final["summary"].values())
    assert final["mismatches"] == [] and final["not_found"] == []
    assert fake_simbad.calls == []


def test_bulk_route_uses_the_same_rules(client, db_session, fake_simbad, no_sleep):
    _reset_objects(db_session, *_mixed_library())

    response = client.post("/api/bulk_fetch_details", json={
        "object_ids": ["NGC 5985", "PN A66 21", "Abell 21", "Complete"]})

    data = response.get_json()
    assert response.status_code == 200
    assert data["status"] == "success"
    assert {"status", "message", "updated", "errors"} <= set(data)
    # NGC 5985 filled + PN A66 21's local constellation; not the others.
    assert data["updated"] == 2
    assert data["errors"] == 0
    assert data["summary"]["mismatch"] == 1
    assert data["not_found"] == ["Abell 21"]
    assert [m["object"] for m in data["mismatches"]] == ["PN A66 21"]
    assert _stored(db_session, "NGC 5985").type == "Galaxy"
    assert _stored(db_session, "PN A66 21").size is None


def test_bulk_route_counts_unchanged_objects_as_not_updated(client, db_session, fake_simbad,
                                                            no_sleep):
    _reset_objects(db_session, ("Complete", 1.0, 10.0, {
        "type": "G", "magnitude": "1", "size": "1", "sb": "1", "constellation": "Psc"}))

    data = client.post("/api/bulk_fetch_details", json={"object_ids": ["Complete"]}).get_json()

    assert data["updated"] == 0
    assert data["summary"]["nothing_missing"] == 1
    assert data["message"].startswith("No missing data found")
    assert fake_simbad.calls == []


def test_bulk_route_stops_on_simbad_unavailable(client, db_session, fake_simbad, no_sleep):
    ngc_ra, ngc_dec = simbad_position("NGC 5985")
    m31_ra, m31_dec = simbad_position("M 31")
    pn_ra, pn_dec = simbad_position("PN A66 21")
    # The route's IN (...) query has no ORDER BY: the outage object and the
    # one after it come last both by insertion and alphabetically.
    _reset_objects(db_session,
                   ("M 31", m31_ra, m31_dec, {}),
                   ("NGC 5985", ngc_ra, ngc_dec, {}),
                   ("PN A66 21", pn_ra, pn_dec, {"constellation": "Cnc"}),
                   ("ZZ never asked", pn_ra, pn_dec, {}))
    fake_simbad.unavailable.add("PN A66 21")

    data = client.post("/api/bulk_fetch_details", json={
        "object_ids": ["M 31", "NGC 5985", "PN A66 21", "ZZ never asked"]}).get_json()

    assert data["simbad_unavailable"] is True
    assert data["updated"] == 2
    assert data["summary"]["simbad_unavailable"] == 1
    assert data["summary"]["not_checked"] == 1
    assert "ZZ never asked" not in fake_simbad.calls
    assert _stored(db_session, "NGC 5985").size == two_dp(simbad_size("NGC 5985"))
    assert _stored(db_session, "M 31").size == two_dp(simbad_size("M 31"))
    assert _stored(db_session, "ZZ never asked").constellation is None


def test_config_page_carries_the_summary_strings(client):
    html = client.get("/config_form").get_data(as_text=True)
    assert 'id="fetch-progress-results"' in html
    assert 'id="fetch-results-close"' in html
    assert "window.novaI18n.fetch_sum_filled = \"Filled: {count}\"" in html
    assert "window.novaI18n.fetch_mismatch_row = " in html
    assert "{distance}" in html and "{tolerance}" in html


def _constellation_only_gap():
    ngc_ra, ngc_dec = simbad_position("NGC 5985")
    return ("NGC 5985", ngc_ra, ngc_dec,
            {"type": "SBbc", "magnitude": "11.0", "size": "5.5", "sb": "13.4"})


def test_bulk_route_counts_constellation_failure_as_error(client, db_session, fake_simbad,
                                                         no_sleep, constellation_fails):
    _reset_objects(db_session, _constellation_only_gap())

    data = client.post("/api/bulk_fetch_details", json={"object_ids": ["NGC 5985"]}).get_json()

    assert data["status"] == "success"
    assert data["errors"] == 1
    assert data["summary"]["errors"] == 1
    assert data["summary"]["no_position"] == 0
    assert data["updated"] == 0
    assert _stored(db_session, "NGC 5985").constellation is None
    assert fake_simbad.calls == []


def test_stream_counts_constellation_failure_as_error(client, stream_db, fake_simbad,
                                                      no_sleep, constellation_fails):
    _reset_objects(stream_db, _constellation_only_gap())

    final = _sse_events(client.get("/stream_fetch_details"))[-1]

    assert final["done"] is True
    assert final["summary"]["errors"] == 1
    assert final["summary"]["no_position"] == 0
    assert final["modified"] == 0
    assert fake_simbad.calls == []
