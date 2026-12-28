# Road data

Lane arrows, motorway splits, roundabouts, traffic lights, road numbers and
speed limits for the Netherlands, made from open data on the 5th of every month and published as
a [release](../../releases/latest).

- `scripts/update.py` makes and checks everything; each other script makes one
  file and describes its format.
- `manifest.json` is the last release: version, sizes and checksums. A new file
  under 95 % or over 125 % of the last size is not released; run the workflow by
  hand with "force" when the change is real.
- The job stops when this repository is not public, because only then are
  GitHub's runners free. Keep it free of artifacts and caches.

## Data licences

- `junctions.bin`, `lights.bin`, `roads.bin`, `roundabouts.json`, `splits.json`:
  © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright),
  available under the Open Database License (ODbL) 1.0.
- `limits.bin`: made from Rijkswaterstaat's Wegkenmerkendatabase (CC0 1.0).
