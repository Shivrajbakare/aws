"""Amazon Location Service: find places, calculate the road route, name the towns along it."""
import concurrent.futures
import re

from .errors import ServiceUnavailable

_clients = {}



def _client(service):
    if service not in _clients:
        try:
            import boto3
            from botocore.config import Config
        except ImportError as error:
            raise ServiceUnavailable("Place search needs Amazon Location Service, which isn't configured here.") from error
        # Fail fast and retry throttling with backoff (botocore "standard" mode), so one slow
        # call cannot use up the API Lambda's 30 s budget.
        config = Config(connect_timeout=3, read_timeout=8, retries={"mode": "standard", "max_attempts": 3})
        _clients[service] = boto3.client(service, config=config)
    return _clients[service]


class PlaceNotFound(ValueError):
    pass


def _error_code(error):
    response = getattr(error, "response", None)
    return response.get("Error", {}).get("Code") if isinstance(response, dict) else None


def _call(service, operation, not_found=None, **kwargs):
    """Call Amazon Location. A request it rejects as invalid is the user's problem (400);
    anything else (no credentials, throttling, timeouts, outages) is ours (503)."""
    try:
        return getattr(_client(service), operation)(**kwargs)
    except ServiceUnavailable:
        raise
    except Exception as error:  # noqa: BLE001 - classified below; botocore may not be installed
        if not_found and _error_code(error) in ("ValidationException", "ResourceNotFoundException"):
            raise PlaceNotFound(not_found) from error
        raise ServiceUnavailable("Amazon Location Service isn't answering right now. Try again in a minute.") from error


POINT = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)\s*$")
INDIA_CENTRE = [78.9, 23.5]
# A box around India. It also covers parts of neighbouring countries, so it is only a first
# check: Amazon Location's road routing decides what is actually reachable.
INDIA_BOX = (6.0, 37.5, 68.0, 98.0)


def is_point(text):
    """True if the text looks like 'lat,lon' (a GPS position), whether or not it is in India."""
    return bool(POINT.match(text or ""))


def parse_point(text):
    """'28.6139,77.2090' (lat,lon from the phone's GPS) -> (lat, lon), or None if it isn't a point."""
    match = POINT.match(text or "")
    if not match:
        return None
    lat, lon = float(match.group(1)), float(match.group(2))
    south, north, west, east = INDIA_BOX
    if not (south <= lat <= north and west <= lon <= east):
        raise PlaceNotFound("That location is outside India.")
    return lat, lon


def suggest(text, near=None):
    """Type-ahead: exact addresses, landmarks and towns, biased towards the user if we know where they are."""
    response = _call(
        "geo-places", "suggest",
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
    response = _call(
        "geo-places", "geocode", not_found=f"Couldn't find '{text}' in India.",
        QueryText=text, Filter={"IncludeCountries": ["IND"]}, MaxResults=1, Language="en",
    )
    items = response.get("ResultItems", [])
    position = items[0].get("Position") if items else None
    if not position or len(position) != 2:
        raise PlaceNotFound(f"Couldn't find '{text}' in India.")
    item = items[0]
    lon, lat = position
    address = item.get("Address") or {}
    title = item.get("Title") or text
    short = address.get("Locality") or address.get("District") or title.split(",")[0]
    return {"name": short, "label": title, "lat": lat, "lon": lon}


def route(origin, destination):
    """Returns ([[lon, lat], ...], distance_km, duration_h)."""
    no_route = f"Couldn't find a road route from {origin['name']} to {destination['name']}."
    response = _call(
        "geo-routes", "calculate_routes", not_found=no_route,
        Origin=[origin["lon"], origin["lat"]],
        Destination=[destination["lon"], destination["lat"]],
        TravelMode="Car",
        LegGeometryFormat="Simple",
    )
    routes = response.get("Routes") or []
    if not routes:
        raise PlaceNotFound(no_route)
    best = routes[0]
    coords = []
    for leg in best.get("Legs", []):
        line = (leg.get("Geometry") or {}).get("LineString") or []
        coords.extend(line if not coords else line[1:])
    if len(coords) < 2:
        raise PlaceNotFound(no_route)
    summary = best.get("Summary", {})
    return coords, summary.get("Distance", 0) / 1000, summary.get("Duration", 0) / 3600


def _place_name(lat_lon, any_type=False):
    lat, lon = lat_lon
    try:
        kwargs = {} if any_type else {"Filter": {"IncludePlaceTypes": ["Locality"]}}
        response = _call("geo-places", "reverse_geocode", QueryPosition=[lon, lat], MaxResults=1, Language="en", **kwargs)
        items = response.get("ResultItems", [])
        if not items:
            return None
        address = items[0].get("Address", {})
        return address.get("Locality") or address.get("District") or items[0]["Title"].split(",")[0]
    except Exception:  # noqa: BLE001 - names are cosmetic
        return None


STOP_CATEGORIES = {"restaurant": "Dhaba / food", "petrol-gasoline_station": "Petrol pump"}
STOP_RADIUS_M = 8000


def nearby_stops(lat, lon):
    """Places to wait out the fog: dhabas and petrol pumps near the suggested break.
    Distances are straight-line from the point on the highway, not driving distance."""
    response = _call(
        "geo-places", "search_nearby",
        QueryPosition=[lon, lat], QueryRadius=STOP_RADIUS_M, MaxResults=8, Language="en",
        Filter={"IncludeCategories": list(STOP_CATEGORIES)},
    )
    results = []
    for item in response.get("ResultItems", []):
        position = item.get("Position")
        if not item.get("Title") or not position or len(position) != 2:
            continue
        category = next((c.get("Id") for c in item.get("Categories", []) if c.get("Id") in STOP_CATEGORIES), None)
        results.append({
            "name": item["Title"],
            "kind": STOP_CATEGORIES.get(category or "", "Stop"),
            "distance_m": item.get("Distance"),
            "lat": position[1],
            "lon": position[0],
        })
    results.sort(key=lambda r: r["distance_m"] if r["distance_m"] is not None else float("inf"))
    return results


def _tidy(name):
    for suffix in (" Sub-District", " Sub-district", " Tehsil", " District"):
        if name and name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def name_points(points):
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        return [_tidy(name) for name in pool.map(_place_name, points)]
