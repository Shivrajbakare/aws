"""Weather stations used as ground truth.

Only airports that publish METAR reports, which IEM archives, are listed. Checked December 2026:
VIDP and VILK return data; VIAG (Agra), VIKA (Kanpur) and VIDX (Hindon) returned none.
Add a station only after confirming it reports reliably."""

STATIONS = {
    "VIDP": {"id": "VIDP", "name": "Delhi IGI Airport", "city": "Delhi", "lat": 28.5667, "lon": 77.1167},
    "VILK": {"id": "VILK", "name": "Lucknow Airport", "city": "Lucknow", "lat": 26.7606, "lon": 80.8893},
}


def get(station_id):
    return STATIONS.get((station_id or "").upper())


def distance_to_corridor_km(station, corridor):
    """Straight-line distance from the airport to the nearest point of the featured route."""
    from .corridor import haversine_km

    return min(haversine_km([station["lon"], station["lat"]], [p[1], p[0]])
               for seg in corridor["segments"] for p in seg["path"])
