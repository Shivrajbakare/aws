"""Amazon Location Service: find places, calculate the road route, name the towns along it."""
import concurrent.futures
import re

_clients = {}


def _client(service):
    if service not in _clients:
        import boto3

        _clients[service] = boto3.client(service)
    return _clients[service]


class PlaceNotFound(ValueError):
    pass


POINT = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)\s*$")
INDIA_CENTRE = [78.9, 23.5]


def parse_point(text):
    """'28.6139,77.2090' (lat,lon from the phone's GPS) -> (lat, lon), or None if it isn't a point."""
    match = POINT.match(text or "")
    if not match:
        return None
    lat, lon = float(match.group(1)), float(match.group(2))
    if not (6 <= lat <= 37.5 and 68 <= lon <= 98):
        raise PlaceNotFound("That location is outside India.")
    return lat, lon


def suggest(text, near=None):
    """Type-ahead: exact addresses, landmarks and towns, biased towards the user if we know where they are."""
    response = _client("geo-places").suggest(
        QueryText=text, MaxResults=5, Language="en",
        BiasPosition=[near[1], near[0]] if near else INDIA_CENTRE,
        Filter={"IncludeCountries": ["IND"]},
    )
    results = []
    for item in response.get("ResultItems", []):
        place = item.get("Place") or {}
        label = (place.get("Address") or {}).get("Label") or item.get("Title")
        if label:
            results.append({"title": item.get("Title", label), "label": label})
    return results


def geocode(text):
    point = parse_point(text)
    if point:
        lat, lon = point
        name = _place_name(point, any_type=True) or "Your location"
        return {"name": _tidy(name), "label": "Your location", "lat": lat, "lon": lon}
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


def _place_name(lat_lon, any_type=False):
    lat, lon = lat_lon
    try:
        kwargs = {} if any_type else {"Filter": {"IncludePlaceTypes": ["Locality"]}}
        response = _client("geo-places").reverse_geocode(
            QueryPosition=[lon, lat], MaxResults=1, Language="en", **kwargs
        )
        items = response.get("ResultItems", [])
        if not items:
            return None
        address = items[0].get("Address", {})
        return address.get("Locality") or address.get("District") or items[0]["Title"].split(",")[0]
    except Exception:  # noqa: BLE001
        return None


STOP_CATEGORIES = {"restaurant": "Dhaba / food", "petrol-gasoline_station": "Petrol pump"}


def nearby_stops(lat, lon):
    """Places to wait out the fog: dhabas and petrol pumps near the suggested break."""
    response = _client("geo-places").search_nearby(
        QueryPosition=[lon, lat], QueryRadius=8000, MaxResults=8, Language="en",
        Filter={"IncludeCategories": list(STOP_CATEGORIES)},
    )
    results = []
    for item in response.get("ResultItems", []):
        category = next((c["Id"] for c in item.get("Categories", []) if c["Id"] in STOP_CATEGORIES), None)
        results.append({
            "name": item["Title"],
            "kind": STOP_CATEGORIES.get(category, "Stop"),
            "distance_m": item.get("Distance"),
            "lat": item["Position"][1],
            "lon": item["Position"][0],
        })
    return results


def _tidy(name):
    for suffix in (" Sub-District", " Sub-district", " Tehsil", " District"):
        if name and name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def name_points(points):
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        return [_tidy(name) for name in pool.map(_place_name, points)]
