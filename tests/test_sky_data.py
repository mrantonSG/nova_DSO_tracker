"""static/data/sky_data.json, the Sky tab's star map (built by tools/build_sky_data.py).

The committed file itself is checked: the whole sky is covered, the Milky Way is the
right way round, and the licence text it needs ships beside it.
"""

import json
import math
from pathlib import Path

import pytest

DATA_DIR = Path(__file__).resolve().parent.parent / "static" / "data"
MW_GRID_POINTS = 10000   # tools/build_sky_data.py: MW_POINTS, dark points are left out


@pytest.fixture(scope="module")
def sky():
    return json.loads((DATA_DIR / "sky_data.json").read_text(encoding="utf-8"))


def _unit(ra, dec):
    ra, dec = math.radians(ra), math.radians(dec)
    return (math.cos(dec) * math.cos(ra), math.cos(dec) * math.sin(ra), math.sin(dec))


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _milky_way(sky):
    mw = sky["mw"]
    return [(_unit(mw[i] / 10, mw[i + 1] / 10), mw[i + 2]) for i in range(0, len(mw), 3)]


def _brightness(points, centre, radius):
    """Mean level within `radius` degrees; missing points count as 0."""
    limit = math.cos(math.radians(radius))
    expected = MW_GRID_POINTS * (1 - limit) / 2
    return sum(level for v, level in points if _dot(v, centre) > limit) / expected


def test_stars_cover_the_whole_sky(sky):
    stars = sky["stars"]
    assert len(stars) % 4 == 0 and len(stars) // 4 > 20000
    ras, decs, mags = stars[0::4], stars[1::4], stars[2::4]
    assert all(0 <= ra < 36000 for ra in ras)
    assert min(decs) < -8900 and max(decs) > 8900
    # A sphere has as many stars per area south as north: no declination band is missing
    for south in range(-90, 90, 10):
        area = math.sin(math.radians(south + 10)) - math.sin(math.radians(south))
        found = sum(south * 100 <= d < (south + 10) * 100 for d in decs)
        assert found > 0.5 * area / 2 * len(decs), f"few stars from {south} degrees"
    assert mags == sorted(mags), "the view stops at the first star that is too faint"
    assert mags[-1] == 74
    assert mags[0] == -14   # Sirius


def test_names_and_constellations(sky):
    names = {n[0]: n for n in sky["named"]}
    for name, ra, dec in (("Sirius", 101.29, -16.72), ("Vega", 279.23, 38.78), ("Canopus", 95.99, -52.70)):
        assert names[name][1] == pytest.approx(ra, abs=0.05)
        assert names[name][2] == pytest.approx(dec, abs=0.05)
    by_id = {c["id"]: c["n"] for c in sky["con"]}
    assert len(by_id) == 88
    assert (by_id["Cyg"], by_id["Ser"], by_id["Oct"]) == ("Cygnus", "Serpens", "Octans")
    assert all(line and len(line) % 2 == 0 for c in sky["con"] for line in c["l"])


def test_milky_way_is_the_right_way_round(sky):
    points = _milky_way(sky)
    assert points, "built without a Milky Way"
    assert all(1 <= level <= 9 for _, level in points)

    brightest = max((v for v, _ in points), key=lambda v: _brightness(points, v, 10))
    centre = _unit(17.75 * 15, -29)
    off = math.degrees(math.acos(min(1, _dot(brightest, centre))))
    assert off < 8, f"brightest region is {off:.0f} degrees from the Galactic centre"

    cygnus = _brightness(points, _unit(20.5 * 15, 40), 5)
    coma = _brightness(points, _unit((12 + 50 / 60) * 15, 27), 5)
    assert cygnus > 3
    assert coma < 0.5
    # Mirrored in RA, the Large Magellanic Cloud would not be here
    assert _brightness(points, _unit(80, -69), 3) > 2 * _brightness(points, _unit(280, -69), 3)


def test_licence_ships_beside_the_data():
    text = (DATA_DIR / "sky_data.LICENSE").read_text(encoding="utf-8")
    for part in ("Copyright (c) 2015, Olaf Frohn", "Redistributions in binary form must reproduce",
                 "Anderson E., Francis C. (2012)", "V/137D", "CC BY 4.0", "modified by Olaf Frohn",
                 "NASA/Goddard Space Flight Center Scientific Visualization Studio", "ESA/Gaia/DPAC"):
        assert part in text
