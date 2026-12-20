"""Turn an OSRM route (GeoJSON geometry) into fixed-length corridor segments.

Usage:
  curl "https://router.project-osrm.org/route/v1/driving/77.2773,28.6127;77.5100,28.4650;78.2000,27.2300;80.8800,26.7700?overview=full&geometries=geojson" -o route.json
  python scripts/build_corridor.py route.json src/kabniklein/data/corridor.json

Route data (c) OpenStreetMap contributors, ODbL. Routed with OSRM.
"""
import json
import math
import sys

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
    cumulative = [0.0]
    for a, b in zip(coords, coords[1:]):
        cumulative.append(cumulative[-1] + haversine_km(a, b))
    total = cumulative[-1]

    def point_at(km):
        for i in range(1, len(cumulative)):
            if cumulative[i] >= km:
                span = cumulative[i] - cumulative[i - 1] or 1
                f = (km - cumulative[i - 1]) / span
                a, b = coords[i - 1], coords[i]
                return [a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1])]
        return coords[-1]

    segments = []
    start = 0.0
    while start < total - 1:
        end = min(start + SEGMENT_KM, total)
        if total - end < SEGMENT_KM / 2:  # fold a short tail into the last segment
            end = total
        mid = point_at((start + end) / 2)
        path = [point_at(start)] + [c for c, k in zip(coords, cumulative) if start < k < end][::8] + [point_at(end)]
        segments.append({
            "id": len(segments),
            "km_start": round(start, 1),
            "km_end": round(end, 1),
            "lat": round(mid[1], 4),
            "lon": round(mid[0], 4),
            "name": nearest_town(*mid),
            "path": [[round(p[1], 4), round(p[0], 4)] for p in path],
        })
        start = end

    corridor = {
        "id": "delhi-lucknow",
        "name": "Delhi → Lucknow (Yamuna + Agra–Lucknow Expressways)",
        "total_km": round(total, 1),
        "base_speed_kmh": 80,
        "attribution": "Route © OpenStreetMap contributors (ODbL), routed with OSRM",
        "segments": segments,
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(corridor, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{len(segments)} segments, {total:.0f} km")
    for s in segments:
        print(f"  {s['id']:2d}  km {s['km_start']:5.0f}-{s['km_end']:5.0f}  {s['name']}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
