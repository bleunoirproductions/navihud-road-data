#!/usr/bin/env python3
"""Makes out/lights.bin: the traffic lights on Dutch roads,
because MapKit has none.

  scripts/traffic_lights.py fetch   download the lights and the roads they stand
                                  on from OpenStreetMap (Overpass) into
                                  .build/traffic-lights/, a tile at a time; run
                                  it again to pick up tiles a busy server
                                  refused
  scripts/traffic_lights.py build   write lights.bin from what was downloaded
  scripts/traffic_lights.py test    check which way a light counts for

The file: "NVT1", then 9 bytes a light, south to north: latitude and
longitude (int32, 1e-5 degrees), and the driving direction it is for (degrees
/ 2, 255 for every direction). All numbers little-endian. Lights that stand
only on cycle or foot paths are left out.

Data (c) OpenStreetMap contributors, ODbL 1.0. Needs only Python 3.9.
"""
import json, math, os, struct, sys

import overpass
from lanes import ROOT, TILES
from roundabouts import ROADS

CACHE = os.path.join(ROOT, ".build", "traffic-lights")
OUT = os.path.join(ROOT, "out", "lights.bin")
ANY = 255


def tile_path(tile):
    return os.path.join(CACHE, f"{tile[0]}_{tile[1]}.json")


def query(tile):
    la, lo = tile
    box = f"({la},{lo},{la + .5:.2f},{lo + .7:.2f})"
    return (f'[out:json][timeout:55];node{box}[highway=traffic_signals]->.s;'
            f'.s out body;way(bn.s)[highway~"^({ROADS})(_link)?$"];out body geom;')


def jobs():
    return [(query(tile), tile_path(tile)) for tile in TILES]


def fetch():
    if not overpass.fetch(jobs()):
        sys.exit("run fetch again for the rest")


def bearing(a, b):
    """Degrees clockwise from north."""
    x = (b["lon"] - a["lon"]) * math.cos(math.radians(a["lat"]))
    return math.degrees(math.atan2(x, b["lat"] - a["lat"])) % 360


def heading(node, ways):
    """The driving direction the light is for, or None for every direction:
    a junction's middle, or a two-way road without a direction tag."""
    found = set()
    for way in ways:
        tags, i = way["tags"], way["nodes"].index(node["id"])
        points = way["geometry"]
        along = bearing(points[max(i - 1, 0)], points[min(i + 1, len(points) - 1)])
        side = node.get("tags", {}).get("traffic_signals:direction")
        oneway = tags.get("oneway")
        if oneway == "-1":
            found.add((along + 180) % 360)
        elif oneway == "yes" or tags.get("junction") in ("roundabout", "circular") \
                or tags["highway"] in ("motorway", "motorway_link"):
            found.add(along)
        elif side == "forward" and len(ways) == 1:
            found.add(along)
        elif side == "backward" and len(ways) == 1:
            found.add((along + 180) % 360)
        else:
            return None
    first = min(found)
    # Where a one-way road is cut in two the parts agree; a crossing does not.
    if any(abs((h - first + 180) % 360 - 180) > 30 for h in found):
        return None
    return first


def build():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    missing = [t for t in TILES if not os.path.exists(tile_path(t))]
    if missing:
        sys.exit(f"missing tiles, run fetch first: {missing}")
    nodes, ways = {}, {}
    for tile in TILES:
        with open(tile_path(tile)) as file:
            for e in json.load(file)["elements"]:
                (nodes if e["type"] == "node" else ways)[e["id"]] = e
    on = {}
    for i in sorted(ways):
        for node in set(ways[i]["nodes"]):
            if node in nodes:
                on.setdefault(node, []).append(ways[i])
    lights = []
    for i, roads in on.items():
        h = heading(nodes[i], roads)
        lights.append((round(nodes[i]["lat"] * 1e5), round(nodes[i]["lon"] * 1e5),
                       ANY if h is None else round(h / 2) % 180))
    lights = sorted(set(lights))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "wb") as file:
        file.write(b"NVT1")
        for light in lights:
            file.write(struct.pack("<iiB", *light))
    known = sum(1 for light in lights if light[2] != ANY)
    print(f"{len(lights)} lights on roads of {len(nodes)}, {known} for one direction, {os.path.getsize(OUT) // 1024} KB")


def test():
    def way(nodes, **tags):
        places = {1: (52.0, 5.0), 2: (52.001, 5.0), 3: (52.002, 5.0), 4: (52.001, 4.999), 5: (52.001, 5.001)}
        return {"nodes": nodes, "tags": {"highway": "secondary", **tags},
                "geometry": [{"lat": places[n][0], "lon": places[n][1]} for n in nodes]}
    light = {"id": 2}
    assert heading(light, [way([1, 2, 3], oneway="yes")]) == 0
    assert heading(light, [way([1, 2, 3], oneway="-1")]) == 180
    assert heading(light, [way([1, 2, 3])]) is None
    assert heading({"id": 2, "tags": {"traffic_signals:direction": "backward"}}, [way([1, 2, 3])]) == 180
    assert heading(light, [way([1, 2], oneway="yes"), way([2, 3], oneway="yes")]) == 0
    assert heading(light, [way([1, 2, 3], oneway="yes"), way([4, 2, 5], oneway="yes")]) is None
    print("ok")


if __name__ == "__main__":
    {"fetch": fetch, "build": build, "test": test}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: sys.exit(__doc__))()
