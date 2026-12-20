"""Amazon Location Service: find places, calculate the road route, name the towns along it."""
import concurrent.futures

_clients = {}


def _client(service):
    if service not in _clients:
        import boto3

        _clients[service] = boto3.client(service)
    return _clients[service]


class PlaceNotFound(ValueError):
    pass


def geocode(text):
    response = _client("geo-places").geocode(
        QueryText=text, Filter={"IncludeCountries": ["IND"]}, MaxResults=1, Language="en"
    )
    items = response.get("ResultItems", [])
    if not items:
        raise PlaceNotFound(f"Couldn't find '{text}' in India.")
    item = items[0]
    lon, lat = item["Position"]
    address = item.get("Address", {})
    short = address.get("Locality") or address.get("District") or item["Title"].split(",")[0]
    return {"name": short, "label": item["Title"], "lat": lat, "lon": lon}


def route(origin, destination):
    """Returns ([[lon, lat], ...], distance_km, duration_h)."""
    response = _client("geo-routes").calculate_routes(
        Origin=[origin["lon"], origin["lat"]],
        Destination=[destination["lon"], destination["lat"]],
        TravelMode="Car",
        LegGeometryFormat="Simple",
    )
    best = response["Routes"][0]
    coords = []
    for leg in best["Legs"]:
        line = leg.get("Geometry", {}).get("LineString", [])
        coords.extend(line if not coords else line[1:])
    summary = best.get("Summary", {})
    return coords, summary.get("Distance", 0) / 1000, summary.get("Duration", 0) / 3600


def _place_name(lat_lon):
    lat, lon = lat_lon
    try:
        response = _client("geo-places").reverse_geocode(
            QueryPosition=[lon, lat], MaxResults=1, Language="en",
            Filter={"IncludePlaceTypes": ["Locality"]},
        )
        items = response.get("ResultItems", [])
        if not items:
            return None
        address = items[0].get("Address", {})
        return address.get("Locality") or address.get("District") or items[0]["Title"].split(",")[0]
    except Exception:  # noqa: BLE001
        return None


def _tidy(name):
    for suffix in (" Sub-District", " Sub-district", " Tehsil", " District"):
        if name and name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def name_points(points):
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        return [_tidy(name) for name in pool.map(_place_name, points)]
