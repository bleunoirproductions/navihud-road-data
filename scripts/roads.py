#!/usr/bin/env python3
"""Makes out/roads.bin: the numbers of the Dutch A and N roads, because MapKit
has none.

  scripts/roads.py build   write roads.bin from what osm.py fetched
  scripts/roads.py test    check which number a road gets

The file has the layout of limits.bin (see limits.py), but begins with "NVR1",
and the two bytes before a line's points are its road (UInt16): the number, plus
1000 for an N road. Slip roads are left out.

Data (c) OpenStreetMap contributors, ODbL 1.0. Needs only Python 3.9.
"""
import os, re, struct, sys
from collections import Counter, defaultdict

import osm
from lanes import metres, simplify
from limits import encode, save, tiles
from osm import ROOT

OUT = os.path.join(ROOT, "out", "roads.bin")


def number(ref):
    """The number on the sign, an A before an N ("A 4;N 14"), or None."""
    found = [re.fullmatch(r"([AN]) ?([1-9]\d{0,2})", part.strip()) for part in ref.split(";")]
    codes = sorted(int(m[2]) + (1000 if m[1] == "N" else 0) for m in found if m)
    if not codes:
        return None
    # Two of a kind: the first on the sign.
    kind = codes[0] // 1000
    return next(int(m[2]) + 1000 * kind for m in found if m and (m[1] == "N") == bool(kind))


def build():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    everything, km = defaultdict(bytearray), Counter()
    for way in osm.elements("roads"):
        code = number(way["tags"]["ref"])
        if code is None:
            continue
        line = [(p["lat"], p["lon"]) for p in way["geometry"]]
        km[code // 1000] += sum(metres(a, b) for a, b in zip(line, line[1:])) / 1000
        line = [(round(lat * 1e5), round(lon * 1e5)) for lat, lon in simplify(line, 1.5)]
        line = [p for i, p in enumerate(line) if i == 0 or p != line[i - 1]]
        for tile, run in tiles(line):
            everything[tile] += encode(tile, run, struct.pack("<H", code))
    save(OUT, b"NVR1", everything)
    print(f"A {km[0]:.0f} km, N {km[1]:.0f} km, {len(everything)} tiles, {os.path.getsize(OUT) // 1024} KB")


def test():
    for ref, wanted in {"A4": 4, "A 12": 12, "N470": 1470, "N 14;A 4": 4, "A2;A67": 2, "A67;A2": 67, "N3;N217": 1003,
                        "S100": None, "A": None, "N1234": None, "": None}.items():
        assert number(ref) == wanted, f"{ref}: {number(ref)}, not {wanted}"
    print("ok")


if __name__ == "__main__":
    {"build": build, "test": test}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: sys.exit(__doc__))()
