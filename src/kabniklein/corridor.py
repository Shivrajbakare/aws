"""Cut any road route into fixed-length segments, one fog forecast point per segment."""
import math

MAX_SEGMENTS = 40


def haversine_km(a, b):
    """a, b are [lon, lat]."""
    lon1, lat1, lon2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def segment_length_for(total_km):
    """25 km segments, longer on very long routes so there are at most MAX_SEGMENTS."""
    return max(25, math.ceil(total_km / MAX_SEGMENTS / 5) * 5)


def build(coords, name, base_speed_kmh, namer=None, segment_km=None, attribution=""):
    """coords: [[lon, lat], ...] along the road. namer: function([[lat, lon], ...]) -> [names]."""
    cumulative = [0.0]
    for a, b in zip(coords, coords[1:]):
        cumulative.append(cumulative[-1] + haversine_km(a, b))
    total = cumulative[-1]
    segment_km = segment_km or segment_length_for(total)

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
        end = min(start + segment_km, total)
        if total - end < segment_km / 2:  # fold a short tail into the last segment
            end = total
        mid = point_at((start + end) / 2)
        inner = [c for c, k in zip(coords, cumulative) if start < k < end]
        step = max(1, len(inner) // 12)
        path = [point_at(start)] + inner[::step] + [point_at(end)]
        segments.append({
            "id": len(segments),
            "km_start": round(start, 1),
            "km_end": round(end, 1),
            "lat": round(mid[1], 4),
            "lon": round(mid[0], 4),
            "name": f"km {round(start)}",
            "path": [[round(p[1], 4), round(p[0], 4)] for p in path],
        })
        start = end

    if namer:
        try:
            names = namer([[s["lat"], s["lon"]] for s in segments])
            for seg, place in zip(segments, names):
                if place:
                    seg["name"] = place
        except Exception:  # noqa: BLE001 - names are cosmetic, km labels are fine
            pass

    return {
        "name": name,
        "total_km": round(total, 1),
        "segment_km": segment_km,
        "base_speed_kmh": base_speed_kmh,
        "attribution": attribution,
        "segments": segments,
    }
