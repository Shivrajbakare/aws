"""Turn an OSRM route (GeoJSON geometry) into fixed-length corridor segments.

Usage:
  curl "https://router.project-osrm.org/route/v1/driving/77.2773,28.6127;77.5100,28.4650;78.2000,27.2300;80.8800,26.7700?overview=full&geometries=geojson" -o route.json
  python scripts/build_corridor.py route.json src/kabniklein/data/corridor.json

Route data (c) OpenStreetMap contributors, ODbL. Routed with OSRM.
"""
import json
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from kabniklein import corridor  # noqa: E402

SEGMENT_KM = 25

# Towns along the Delhi - Yamuna Expressway - Agra - Agra-Lucknow Expressway corridor,
# used only to give each segment a human-readable name.
TOWNS = [
    ("Delhi", 28.613, 77.230), ("Noida", 28.535, 77.391), ("Greater Noida", 28.474, 77.504),
    ("Jewar", 28.122, 77.556), ("Tappal", 27.987, 77.585), ("Mathura", 27.492, 77.673),
    ("Agra", 27.177, 78.008), ("Etmadpur", 27.236, 78.200), ("Firozabad", 27.151, 78.395),
    ("Shikohabad", 27.108, 78.587), ("Saifai", 26.946, 78.963), ("Etawah", 26.783, 79.021),
    ("Bidhuna", 26.802, 79.509), ("Kannauj", 27.055, 79.919), ("Bangarmau", 26.889, 80.210),
    ("Unnao", 26.547, 80.488), ("Lucknow", 26.847, 80.947),
]


def haversine_km(a, b):
    lon1, lat1, lon2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def nearest_town(lon, lat):
    return min(TOWNS, key=lambda t: haversine_km((lon, lat), (t[2], t[1])))[0]


def main(route_path, out_path):
    coords = json.load(open(route_path))["routes"][0]["geometry"]["coordinates"]
    namer = lambda points: [nearest_town(lon, lat) for lat, lon in points]  # noqa: E731
    built = corridor.build(coords, "Delhi → Lucknow (Yamuna + Agra–Lucknow Expressways)", 80, namer,
                           segment_km=SEGMENT_KM, attribution="Route © OpenStreetMap contributors (ODbL), routed with OSRM")
    built["id"] = "delhi-lucknow"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(built, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{len(built['segments'])} segments, {built['total_km']:.0f} km")


if __name__ == "__main__":
    main(*sys.argv[1:3])
