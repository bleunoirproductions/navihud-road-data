#!/usr/bin/env python3
"""Makes out/roundabouts.json: the rings of the Dutch
roundabouts, because Apple's text does not name every roundabout.

  scripts/roundabouts.py fetch   download the rings from OpenStreetMap
                               (Overpass) into .build/roundabouts/, a tile at
                               a time; run it again to pick up tiles a busy
                               server refused
  scripts/roundabouts.py build   write roundabouts.json from what was downloaded
  scripts/roundabouts.py test    check the joining of rings

Data (c) OpenStreetMap contributors, ODbL 1.0. Needs only Python 3.9.
"""
import json, os, sys, time, urllib.parse, urllib.request
from collections import defaultdict

from lanes import ROOT, SERVERS, TILES

CACHE = os.path.join(ROOT, ".build", "roundabouts")
OUT = os.path.join(ROOT, "out", "roundabouts.json")
ROADS = "motorway|trunk|primary|secondary|tertiary|unclassified|residential|living_street"


def tile_path(tile):
    return os.path.join(CACHE, f"{tile[0]}_{tile[1]}.json")


def fetch():
    os.makedirs(CACHE, exist_ok=True)
    for la, lo in TILES:
        if os.path.exists(tile_path((la, lo))):
            continue
        q = (f'[out:json][timeout:90];way({la},{lo},{la + .5:.2f},{lo + .7:.2f})'
             f'[junction~"^(roundabout|circular)$"][highway~"^({ROADS})(_link)?$"];out body geom;')
        for server in SERVERS:
            try:
                req = urllib.request.Request(server, urllib.parse.urlencode({"data": q}).encode(),
                                             {"User-Agent": "roundabout-extract/1.0"})
                data = json.load(urllib.request.urlopen(req, timeout=100))
                if "remark" in data:
                    raise RuntimeError(data["remark"])
                with open(tile_path((la, lo)), "w") as file:
                    json.dump(data, file)
                print(la, lo, len(data["elements"]), "ways", flush=True)
                break
            except Exception as error:
                print(la, lo, "refused:", str(error)[:70], flush=True)
        time.sleep(2)
    print("missing tiles:", [t for t in TILES if not os.path.exists(tile_path(t))] or "none")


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
    missing = [t for t in TILES if not os.path.exists(tile_path(t))]
    if missing:
        sys.exit(f"missing tiles, run fetch first: {missing}")
    ways = {}
    for tile in TILES:
        with open(tile_path(tile)) as file:
            for way in json.load(file)["elements"]:
                ways[way["id"]] = way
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
    {"fetch": fetch, "build": build, "test": test}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: sys.exit(__doc__))()
