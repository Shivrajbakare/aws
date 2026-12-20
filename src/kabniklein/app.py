"""Lambda entry points.

ingest_handler  EventBridge Scheduler, hourly: fetch the forecast for every segment, score it, save to S3
api_handler     API Gateway HTTP API: the web page, the live advisor and the fog-day replay
"""
import datetime as dt
import hashlib
import json
import logging
import os
import time

from . import model, weather

log = logging.getLogger()
log.setLevel(logging.INFO)

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
LATEST_KEY = "forecast/latest.json"
REPLAY_DATE = "2025-12-23"
WEB_DIR = os.path.join(os.path.dirname(__file__), "web")

MAX_ROUTE_KM = 2500

_cache: dict = {"at": 0, "doc": None}
_plan_cache: dict = {}
_s3 = None


def s3():
    global _s3
    if _s3 is None:
        import boto3

        _s3 = boto3.client("s3")
    return _s3


def now_ist():
    return dt.datetime.now(IST).replace(tzinfo=None)


# ---------------------------------------------------------------- ingest


def fetch_and_score(corridor):
    grid = model.build_grid(corridor, weather.forecast(corridor, days=3))
    return {"generated_at": now_ist().isoformat(timespec="minutes"), "grid": grid}


def ingest_handler(event, context):
    corridor = model.load_corridor()
    doc = fetch_and_score(corridor)
    body = json.dumps(doc, separators=(",", ":")).encode()
    bucket = os.environ["BUCKET"]
    s3().put_object(Bucket=bucket, Key=LATEST_KEY, Body=body, ContentType="application/json")
    s3().put_object(Bucket=bucket, Key=f"forecast/history/{doc['generated_at'][:13]}.json", Body=body,
                    ContentType="application/json")
    log.info("Stored forecast generated at %s", doc["generated_at"])
    return {"generated_at": doc["generated_at"]}


def latest_forecast(corridor):
    if _cache["doc"] and time.time() - _cache["at"] < 600:
        return _cache["doc"]
    try:
        obj = s3().get_object(Bucket=os.environ["BUCKET"], Key=LATEST_KEY)
        doc = json.loads(obj["Body"].read())
    except Exception:  # noqa: BLE001 - first run before the scheduler fired, or S3 hiccup
        log.warning("No stored forecast, fetching live", exc_info=True)
        doc = fetch_and_score(corridor)
    _cache.update(at=time.time(), doc=doc)
    return doc


# ---------------------------------------------------------------- advisor


def advise(corridor, grid, earliest, latest, direction):
    options = model.departure_options(corridor, grid, earliest, latest, 30, direction)
    best = model.recommend(options)
    for option in options:
        depart = dt.datetime.fromisoformat(option["depart"])
        option["fog_break"] = model.fog_break(corridor, grid, depart, direction, baseline=option)
    return {
        "options": options,
        "recommended": best["depart"] if best else None,
    }


def live(direction):
    corridor = model.load_corridor()
    doc = latest_forecast(corridor)
    now = now_ist()
    start = (now + dt.timedelta(minutes=30 - now.minute % 30)).replace(second=0, microsecond=0)
    result = advise(corridor, doc["grid"], start, start + dt.timedelta(hours=20), direction)
    return {
        "mode": "live",
        "title": "Live forecast: next 20 hours",
        "generated_at": doc["generated_at"],
        "now": now.isoformat(timespec="minutes"),
        "direction": direction,
        "corridor": corridor,
        "grid": doc["grid"],
        "observations": [],
        **result,
    }


def _cached(key, build, memory_seconds):
    """Memory -> S3 -> build. Caching is best effort: failures just mean rebuilding."""
    hit = _plan_cache.get(key)
    if hit and time.time() - hit[0] < memory_seconds:
        return hit[1]
    bucket = os.environ.get("BUCKET")
    value = None
    try:
        value = json.loads(s3().get_object(Bucket=bucket, Key=key)["Body"].read())
    except Exception:  # noqa: BLE001
        value = build()
        try:
            s3().put_object(Bucket=bucket, Key=key, Body=json.dumps(value, separators=(",", ":")).encode(),
                            ContentType="application/json")
        except Exception:  # noqa: BLE001
            log.warning("Could not cache %s", key, exc_info=True)
    _plan_cache[key] = (time.time(), value)
    return value


def build_route(origin_text, destination_text):
    from . import corridor, routing

    origin = routing.geocode(origin_text)
    destination = routing.geocode(destination_text)
    if corridor.haversine_km([origin["lon"], origin["lat"]], [destination["lon"], destination["lat"]]) < 20:
        raise routing.PlaceNotFound("Those two places are too close together. Pick two towns at least 20 km apart.")
    coords, distance_km, duration_h = routing.route(origin, destination)
    if distance_km > MAX_ROUTE_KM:
        raise routing.PlaceNotFound(f"That route is {distance_km:.0f} km. Routes up to {MAX_ROUTE_KM} km are supported.")
    speed = min(90, max(40, distance_km / duration_h)) if duration_h else 70
    built = corridor.build(coords, f"{origin['name']} → {destination['name']}", round(speed),
                           routing.name_points, attribution="Route: Amazon Location Service")
    built["origin"], built["destination"] = origin, destination
    # The ends of the road are where the user said, whatever the reverse geocoder thinks.
    built["segments"][0]["name"] = origin["name"]
    built["segments"][-1]["name"] = destination["name"]
    return built


def plan(origin_text, destination_text):
    from . import routing

    origin_text, destination_text = origin_text.strip()[:160], destination_text.strip()[:160]
    if not origin_text or not destination_text:
        raise ValueError("Enter both a starting point and a destination.")
    key = hashlib.sha1(f"{origin_text.lower()}|{destination_text.lower()}".encode()).hexdigest()[:16]
    uses_gps = bool(routing.parse_point(origin_text) or routing.parse_point(destination_text))
    if uses_gps:
        # Privacy: a route built from someone's GPS position is never written to S3.
        corridor = build_route(origin_text, destination_text)
    else:
        corridor = _cached(f"routes/{key}.json", lambda: build_route(origin_text, destination_text), 86400)
    now = now_ist()
    grid = _cached(f"weather/{key}/{now.strftime('%Y-%m-%dT%H')}.json",
                   lambda: model.build_grid(corridor, weather.forecast(corridor, days=3)), 1800)
    start = (now + dt.timedelta(minutes=30 - now.minute % 30)).replace(second=0, microsecond=0)
    return {
        "mode": "live",
        "title": f"Live forecast: {corridor['name']}",
        "now": now.isoformat(timespec="minutes"),
        "direction": "forward",
        "corridor": corridor,
        "grid": grid,
        "observations": [],
        **advise(corridor, grid, start, start + dt.timedelta(hours=20), "forward"),
    }


def replay(direction):
    corridor = model.load_corridor()
    with open(os.path.join(model.DATA_DIR, f"replay_{REPLAY_DATE}.json"), encoding="utf-8") as f:
        doc = json.load(f)
    day = dt.datetime.fromisoformat(REPLAY_DATE)
    result = advise(corridor, doc["grid"], day.replace(hour=0), day.replace(hour=14), direction)
    return {
        "mode": "replay",
        "title": doc["title"],
        "sources": doc["sources"],
        "direction": direction,
        "corridor": corridor,
        "grid": doc["grid"],
        "observations": doc["observations"],
        **result,
    }


# ---------------------------------------------------------------- HTTP


def _response(status, body, content_type="application/json", max_age=300):
    return {
        "statusCode": status,
        "headers": {"Content-Type": content_type, "Cache-Control": f"public, max-age={max_age}"},
        "body": body if isinstance(body, str) else json.dumps(body, separators=(",", ":")),
    }


def api_handler(event, context):
    route = event.get("routeKey", "")
    params = event.get("queryStringParameters") or {}
    direction = "reverse" if params.get("direction") == "reverse" else "forward"
    try:
        if route == "GET /":
            with open(os.path.join(WEB_DIR, "index.html"), encoding="utf-8") as f:
                return _response(200, f.read(), "text/html; charset=utf-8", max_age=60)
        if route == "GET /api/forecast":
            return _response(200, live(direction))
        if route == "GET /api/replay":
            return _response(200, replay(direction), max_age=3600)
        if route == "GET /api/plan":
            return _response(200, plan(params.get("from", ""), params.get("to", "")), max_age=600)
        if route == "GET /api/stops":
            from . import routing

            point = routing.parse_point(f"{params.get('lat', '')},{params.get('lon', '')}")
            if not point:
                return _response(400, {"error": "lat and lon are required."}, max_age=0)
            return _response(200, {"results": routing.nearby_stops(*point)}, max_age=86400)
        if route == "GET /api/speak":
            from . import voice

            text = params.get("text", "").strip()
            if not 1 <= len(text) <= 400:
                return _response(400, {"error": "text must be 1-400 characters."}, max_age=0)
            return {
                "statusCode": 200,
                "isBase64Encoded": True,
                "headers": {"Content-Type": "audio/mpeg", "Cache-Control": "public, max-age=86400"},
                "body": voice.speak_hindi(text),
            }
        if route == "GET /api/suggest":
            from . import routing

            text = params.get("q", "").strip()[:80]
            if len(text) < 3:
                return _response(200, {"results": []}, max_age=0)
            near = routing.parse_point(params.get("near", "")) if params.get("near") else None
            return _response(200, {"results": routing.suggest(text, near)}, max_age=3600)
    except ValueError as error:  # includes PlaceNotFound: a problem with what the user typed
        return _response(400, {"error": str(error)}, max_age=0)
    except Exception:  # noqa: BLE001
        log.exception("Request failed: %s", route)
        return _response(502, {"error": "Could not build the forecast right now. Try again in a minute."}, max_age=0)
    return _response(404, {"error": "Not found"}, max_age=0)
