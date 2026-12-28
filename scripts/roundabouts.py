#!/usr/bin/env python3
"""Makes out/roundabouts.json: the rings of the Dutch
roundabouts, because Apple's text does not name every roundabout.

  scripts/roundabouts.py build   write roundabouts.json from what osm.py fetched
  scripts/roundabouts.py test    check the joining of rings

Data (c) OpenStreetMap contributors, ODbL 1.0. Needs only Python 3.9.
"""
import json, os, sys
from collections import defaultdict

import osm
from osm import ROOT

OUT = os.path.join(ROOT, "out", "roundabouts.json")


def join(ways):
    """Groups the ways that share a node: one roundabout is often cut into
    several ways, and the two rings of a double one touch."""
    parent = {way["id"]: way["id"] for way in ways}

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    owner = {}
    for way in ways:
        for node in way["nodes"]:
            parent[root(way["id"])] = root(owner.setdefault(node, way["id"]))
    groups = defaultdict(list)
    for way in ways:
        groups[root(way["id"])].append(way)
    return [groups[key] for key in sorted(groups)]


def build():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    ways = {way["id"]: way for way in osm.elements("roundabouts")}
    rings = []
    for group in join([ways[i] for i in sorted(ways)]):
        lines = []
        for way in group:
            # The drawing direction is the driving direction; -1 reverses it.
            points = way["geometry"][::-1] if way["tags"].get("oneway") == "-1" else way["geometry"]
            lines.append([round(p[key], 6) for p in points for key in ("lat", "lon")])
        rings.append(lines)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as file:
        json.dump({"source": "© OpenStreetMap contributors, ODbL 1.0", "roundabouts": rings},
                  file, ensure_ascii=False, separators=(",", ":"))
    print(f"{len(rings)} roundabouts from {len(ways)} ways, {os.path.getsize(OUT) // 1024} KB")


def test():
    def way(i, *nodes): return {"id": i, "nodes": list(nodes)}
    groups = join([way(1, 10, 11), way(2, 11, 10), way(3, 20, 21, 20), way(4, 21, 30), way(5, 40, 41)])
    assert sorted(sorted(w["id"] for w in g) for g in groups) == [[1, 2], [3, 4], [5]]
    print("ok")


if __name__ == "__main__":
    {"build": build, "test": test}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: sys.exit(__doc__))()
