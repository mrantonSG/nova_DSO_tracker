#!/usr/bin/env python3
"""Build static/data/sky_data.json, the star map behind the dashboard's Sky tab.

Nothing here runs in the app: the result is committed. The script needs numpy, and
OpenEXR for the Milky Way; neither belongs in requirements.txt, so use a scratch venv:

    python3 -m venv /tmp/skyvenv && /tmp/skyvenv/bin/pip install numpy OpenEXR
    /tmp/skyvenv/bin/python tools/build_sky_data.py \
        --d3-celestial DIR --milky-way milkyway_2020_4k.exr --out static/data/sky_data.json

Inputs
    --d3-celestial  a folder with stars.8.json, starnames.json, constellations.json and
                    constellations.lines.json from https://github.com/ofrohn/d3-celestial
                    (data/). Its mw.json is NOT used: the outlines in it have no licence.
    --milky-way     milkyway_2020_4k.exr, the star-free layer of NASA's Deep Star Maps
                    2020 (https://svs.gsfc.nasa.gov/4851), in celestial coordinates.
                    Left out, the file is built without a Milky Way and the tab draws none.

Output, J2000 throughout, the whole sky from -90 to +90 degrees
    stars  flat [RA*100, Dec*100, mag*10, B-V*10, ...] in degrees, brightest first
    named  [name, RA, Dec, mag] of the bright stars that get a label
    con    [{id, n: Latin name, r: rank, c: [RA, Dec] of the name, l: [[RA, Dec, ...]]}]
    mw     flat [RA*10, Dec*10, level, ...] in degrees; level 1 (faint) to MW_LEVELS,
           on an even grid of about 2 degrees. Points darker than level 1 are left out.

Licences and credits: static/data/sky_data.LICENSE.
"""

import argparse
import json
import math
from pathlib import Path

import numpy as np

STAR_LIMIT = 7.4        # faintest star kept
NAME_LIMIT = 3.1        # faintest star with a label
MW_POINTS = 10000       # over the whole sphere: about 2 degrees apart
MW_LEVELS = 9
MW_FLOOR = 0.014        # linear brightness of level 1 (about the sky's median)
MW_CEIL = 0.30          # linear brightness of the top level


def load(folder, name):
    with open(Path(folder) / name, encoding="utf-8") as f:
        return json.load(f)


def build_stars(folder):
    names = load(folder, "starnames.json")
    stars, named = [], []
    for feature in load(folder, "stars.8.json")["features"]:
        mag = feature["properties"]["mag"]
        if mag > STAR_LIMIT:
            continue
        ra, dec = feature["geometry"]["coordinates"]
        try:
            bv = float(feature["properties"]["bv"])
        except (TypeError, ValueError):
            bv = 0.5
        stars.append((mag, round((ra % 360) * 100) % 36000, round(dec * 100), round(mag * 10), round(bv * 10)))
        name = names.get(str(feature["id"]), {}).get("name", "")
        if name and mag < NAME_LIMIT:
            named.append([name, round(ra % 360, 3), round(dec, 3), mag])
    stars.sort()
    named.sort(key=lambda s: s[3])
    return [value for star in stars for value in star[1:]], named


def build_constellations(folder):
    # Serpens is in both files twice (Caput, then Cauda) under one id: pair them in order
    info = {}
    for feature in load(folder, "constellations.json")["features"]:
        info.setdefault(feature["id"], []).append(feature)
    out = []
    for feature in load(folder, "constellations.lines.json")["features"]:
        about = info[feature["id"]].pop(0)
        ra, dec = about["geometry"]["coordinates"]
        out.append({
            "id": feature["id"],
            "n": "Serpens" if feature["id"] == "Ser" else about["properties"]["name"],
            "r": int(about["properties"]["rank"]),
            "c": [round(ra % 360, 1), round(dec, 1)],
            "l": [[round(v, 2) for ra, dec in line for v in (ra % 360, dec)]
                  for line in feature["geometry"]["coordinates"]],
        })
    return out


def read_exr(path):
    """Linear brightness, rows from Dec +90 to -90. RA 0h is the centre column and RA
    grows to the left (the page's own description of the map)."""
    import OpenEXR
    channels = OpenEXR.File(str(path)).channels()
    if "RGB" in channels:
        rgb = channels["RGB"].pixels[..., :3]
    else:
        rgb = np.dstack([channels[c].pixels for c in "RGB"])
    return rgb.astype(np.float64).mean(axis=2)


def build_milky_way(path):
    sky = read_exr(path)
    height, width = sky.shape
    if width != 2 * height:
        raise SystemExit(f"{path}: expected a 2:1 full-sky map, got {width} x {height}")

    # An even grid on the sphere (Fibonacci lattice)
    i = np.arange(MW_POINTS)
    dec = np.degrees(np.arcsin(1 - 2 * (i + 0.5) / MW_POINTS))
    ra = (i * (math.sqrt(5) - 1) / 2 * 360) % 360

    # Mean brightness of the 2 degree cell around each point
    half = height / 180.0
    out = []
    for r, d in zip(ra, dec):
        y = (90 - d) / 180 * height
        rows = np.arange(max(0, int(y - half)), min(height, int(y + half) + 1))
        half_x = min(width / 2 - 1, half / max(math.cos(math.radians(d)), 1e-3))
        x = (0.5 - r / 360) % 1 * width
        cols = np.arange(int(x - half_x), int(x + half_x) + 1) % width
        value = sky[np.ix_(rows, cols)].mean()
        if value < MW_FLOOR:
            continue
        scaled = math.log(value / MW_FLOOR) / math.log(MW_CEIL / MW_FLOOR)
        level = 1 + min(MW_LEVELS - 1, int(scaled * MW_LEVELS))
        out += [round(r * 10) % 3600, round(d * 10), level]
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--d3-celestial", required=True, help="folder with the four d3-celestial JSON files")
    parser.add_argument("--milky-way", help="milkyway_2020_4k.exr; without it the file has no Milky Way")
    parser.add_argument("--out", required=True, help="the JSON file to write")
    args = parser.parse_args()

    stars, named = build_stars(args.d3_celestial)
    data = {"stars": stars, "named": named, "con": build_constellations(args.d3_celestial),
            "mw": build_milky_way(args.milky_way) if args.milky_way else []}
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"), ensure_ascii=False)
    levels = np.bincount(data["mw"][2::3]).tolist() if data["mw"] else []
    print(f"{len(stars) // 4} stars, {len(named)} names, {len(data['con'])} constellations, "
          f"{len(data['mw']) // 3} Milky Way points {levels}, {Path(args.out).stat().st_size} bytes")


if __name__ == "__main__":
    main()
