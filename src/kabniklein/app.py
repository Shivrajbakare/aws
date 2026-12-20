"""Lambda entry points.

ingest_handler      EventBridge Scheduler, hourly: fetch the forecast for every segment, score it, save to S3
validation_handler  EventBridge Scheduler, hourly: archive a forecast for each airport, collect METAR
                    reports, and pair forecasts with observations once their hour has passed
api_handler         API Gateway HTTP API: the web page, the live advisor, the fog-day replay and the
                    prediction-accuracy dashboard
"""
import base64
import collections
import datetime as dt
import gzip
import hashlib
import json
import logging
import os
import re
import threading
import time
import traceback
from typing import Any, Dict, Optional

from . import model, weather
from .errors import ServiceUnavailable

log = logging.getLogger()
log.setLevel(logging.INFO)

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
LATEST_KEY = "forecast/latest.json"
REPLAY_DATE = "2025-12-23"
WEB_DIR = os.path.join(os.path.dirname(__file__), "web")

MAX_ROUTE_KM = 2500
WINDOW_HOURS = 20
# The scheduler refreshes the featured forecast hourly. Older than this, it has stopped:
# fetch a fresh one rather than advise from yesterday's weather.
STALE_AFTER = dt.timedelta(hours=3)
MEMORY_CACHE_ENTRIES = 64
GZIP_MIN_BYTES = 1400

# Typing "Delhi" -> "Lucknow" (the page's default) uses the featured corridor, whose forecast
# the hourly EventBridge job keeps fresh in S3: no Amazon Location or Open-Meteo call per visit.
FEATURED = {("delhi", "lucknow"): "forward", ("lucknow", "delhi"): "reverse"}
_ALIASES = {"new delhi": "delhi", "delhi ncr": "delhi"}

_cache: dict = {"at": 0, "doc": None}
_s3 = None


class _Memory:
    """A small LRU cache: a warm Lambda serves repeat requests without unbounded memory growth."""

    def __init__(self, size):
        self.size, self.items, self.lock = size, collections.OrderedDict(), threading.Lock()

    def get(self, key, max_age):
        with self.lock:
            hit = self.items.get(key)
            if not hit or time.time() - hit[0] >= max_age:
                return None
            self.items.move_to_end(key)
            return hit[1]

    def put(self, key, value):
        with self.lock:
            self.items[key] = (time.time(), value)
            self.items.move_to_end(key)
            while len(self.items) > self.size:
                self.items.popitem(last=False)

    def clear(self):
        with self.lock:
            self.items.clear()


_plan_cache = _Memory(MEMORY_CACHE_ENTRIES)
_accuracy_cache = _Memory(16)


def s3():
    global _s3
    if _s3 is None:
        import boto3

        _s3 = boto3.client("s3")
    return _s3


def bucket():
    """The cache bucket, or None when running without one (local development, tests).
    Never fall back to a made-up bucket name: someone else could own it."""
    return os.environ.get("BUCKET") or None


def now_ist():
    return dt.datetime.now(IST).replace(tzinfo=None)


def window_start(now):
    """The next half hour, at least one minute away."""
    return (now + dt.timedelta(minutes=30 - now.minute % 30)).replace(second=0, microsecond=0)


# ---------------------------------------------------------------- ingest


def fetch_and_score(corridor):
    grid = model.build_grid(corridor, weather.forecast(corridor, days=3))
    return {"generated_at": now_ist().isoformat(timespec="minutes"), "grid": grid}


def ingest_handler(event, context):
    corridor = model.load_corridor()
    doc = fetch_and_score(corridor)
    body = json.dumps(doc, separators=(",", ":")).encode()
    name = os.environ["BUCKET"]
    s3().put_object(Bucket=name, Key=LATEST_KEY, Body=body, ContentType="application/json")
    s3().put_object(Bucket=name, Key=f"forecast/history/{doc['generated_at'][:13]}.json", Body=body,
                    ContentType="application/json")
    log.info("Stored forecast generated at %s", doc["generated_at"])
    return {"generated_at": doc["generated_at"]}


def validation_store():
    """Where the validation archive lives: the bucket in AWS; a local folder if VALIDATION_DIR is
    set (offline mode); otherwise nowhere, and the live accuracy view says so."""
    from . import archive

    if bucket():
        return archive.S3Store(s3(), bucket())
    if os.environ.get("VALIDATION_DIR"):
        return archive.LocalStore(os.environ["VALIDATION_DIR"])
    return None


def validation_handler(event, context):
    from . import archive

    store = validation_store()
    if store is None:
        raise RuntimeError("Set BUCKET (or VALIDATION_DIR) to run the validation job.")
    result = archive.run(store)
    log.info("Validation run: snapshot %s, %d observation files changed, %d pairs written, errors: %s",
             result["snapshot"], result["observation_files_changed"], result["pairs_written"], result["errors"])
    return result


def accuracy_report(params):
    from . import accuracy

    source, station, start, end = accuracy.parse_query(params)
    key = (source, station, start, end)
    # The backtest and replay never change while the code is deployed; the live archive grows hourly.
    hit = _accuracy_cache.get(key, 300 if source == "live" else 86400)
    if hit is not None:
        return hit
    store = validation_store() if source == "live" else None
    result = accuracy.report(source, station, start, end, store=store, today=now_ist().date())
    _accuracy_cache.put(key, result)
    return result


def _is_stale(doc):
    try:
        return now_ist() - dt.datetime.fromisoformat(doc["generated_at"]) > STALE_AFTER
    except (KeyError, TypeError, ValueError):
        return True


def latest_forecast(corridor):
    if _cache["doc"] and time.time() - _cache["at"] < 600:
        return _cache["doc"]
    doc = None
    if bucket():
        try:
            doc = json.loads(s3().get_object(Bucket=bucket(), Key=LATEST_KEY)["Body"].read())
        except Exception:  # noqa: BLE001 - first run before the scheduler fired, or S3 hiccup
            log.warning("No stored forecast, fetching live", exc_info=True)
    if doc is None or _is_stale(doc):
        try:
            doc = fetch_and_score(corridor)
        except ServiceUnavailable:
            if doc is None:
                raise
            log.warning("Stored forecast is stale and Open-Meteo failed: serving the stored one")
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
    start = window_start(now)
    result = advise(corridor, doc["grid"], start, start + dt.timedelta(hours=WINDOW_HOURS), direction)
    return {
        "mode": "live",
        "title": f"Live forecast: next {WINDOW_HOURS} hours",
        "generated_at": doc["generated_at"],
        "now": now.isoformat(timespec="minutes"),
        "direction": direction,
        "corridor": corridor,
        "grid": doc["grid"],
        "observations": [],
        "route_source": "featured",
        **result,
    }


def _cached(key, build, memory_seconds, persist=True):
    """Memory -> S3 -> build. Caching is best effort: failures just mean rebuilding.
    persist=False keeps the value in this Lambda's memory only (never written to S3)."""
    value = _plan_cache.get(key, memory_seconds)
    if value is not None:
        return value
    name = bucket() if persist else None
    if name:
        try:
            value = json.loads(s3().get_object(Bucket=name, Key=key)["Body"].read())
        except Exception:  # noqa: BLE001 - a miss, or S3 unavailable
            value = None
    if value is None:
        value = build()
        if name:
            try:
                s3().put_object(Bucket=name, Key=key, Body=json.dumps(value, separators=(",", ":")).encode(),
                                ContentType="application/json")
            except Exception:  # noqa: BLE001
                log.warning("Could not cache %s", key, exc_info=True)
    _plan_cache.put(key, value)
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
    if not built["segments"]:
        raise routing.PlaceNotFound("That route is too short to check. Pick two towns at least 20 km apart.")
    built["origin"], built["destination"] = origin, destination
    # The ends of the road are where the user said, whatever the reverse geocoder thinks.
    built["segments"][0]["name"] = origin["name"]
    built["segments"][-1]["name"] = destination["name"]
    return built


def _normalise_place(text):
    name = re.sub(r"\s+", " ", text.strip().lower())
    name = re.sub(r",?\s*india$", "", name).strip(" ,")
    return _ALIASES.get(name, name)


def featured_direction(origin_text, destination_text):
    return FEATURED.get((_normalise_place(origin_text), _normalise_place(destination_text)))


def plan(origin_text, destination_text):
    from . import routing

    origin_text, destination_text = origin_text.strip()[:160], destination_text.strip()[:160]
    if not origin_text or not destination_text:
        raise ValueError("Enter both a starting point and a destination.")
    direction = featured_direction(origin_text, destination_text)
    if direction:
        result = live(direction)
        result["title"] = "Live forecast: " + ("Delhi → Lucknow" if direction == "forward" else "Lucknow → Delhi")
        return result
    key = hashlib.sha1(f"{origin_text.lower()}|{destination_text.lower()}".encode()).hexdigest()[:16]
    uses_gps = bool(routing.parse_point(origin_text) or routing.parse_point(destination_text))
    # Privacy: nothing derived from someone's GPS position (the route, or the forecast for it,
    # keyed by a hash of the coordinates) is ever written to S3. It lives in memory only.
    persist = not uses_gps
    corridor = _cached(f"routes/{key}.json", lambda: build_route(origin_text, destination_text), 86400, persist)
    now = now_ist()
    weather_doc = _cached(f"weather/{key}/{now.strftime('%Y-%m-%dT%H')}.json",
                          lambda: {"generated_at": now.isoformat(timespec="minutes"),
                                   "grid": model.build_grid(corridor, weather.forecast(corridor, days=3))},
                          1800, persist)
    grid = weather_doc["grid"] if "grid" in weather_doc else weather_doc  # older cache entries held the bare grid
    start = window_start(now)
    return {
        "mode": "live",
        "title": f"Live forecast: {corridor['name']}",
        "generated_at": weather_doc.get("generated_at"),
        "now": now.isoformat(timespec="minutes"),
        "direction": "forward",
        "corridor": corridor,
        "grid": grid,
        "observations": [],
        "route_source": "amazon-location",
        **advise(corridor, grid, start, start + dt.timedelta(hours=WINDOW_HOURS), "forward"),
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
        "verification": model.verify(doc["grid"], doc["observations"]),
        **result,
    }


def speak(text):
    """MP3 bytes for the advice. Identical advice (the featured route's, say) is cached in S3
    so it costs one Polly call, not one per listener."""
    from . import voice

    key = f"audio/{hashlib.sha256(text.encode()).hexdigest()[:32]}.mp3"
    name = bucket()
    if name:
        try:
            return s3().get_object(Bucket=name, Key=key)["Body"].read()
        except Exception:  # noqa: BLE001 - a miss
            pass
    audio = voice.synthesize_hindi(text)
    if name:
        try:
            s3().put_object(Bucket=name, Key=key, Body=audio, ContentType="audio/mpeg")
        except Exception:  # noqa: BLE001
            log.warning("Could not cache audio", exc_info=True)
    return audio


# ---------------------------------------------------------------- HTTP


def _response(status, body, content_type="application/json", max_age=300, private=False) -> Dict[str, Any]:
    cache = "private, no-store" if private else f"public, max-age={max_age}" if max_age else "no-store"
    return {
        "statusCode": status,
        "headers": {"Content-Type": content_type, "Cache-Control": cache},
        "body": body if isinstance(body, str) else json.dumps(body, separators=(",", ":")),
    }


def _compress(response: Dict[str, Any], event) -> Dict[str, Any]:
    """API Gateway HTTP APIs don't compress responses. Plans are 100-400 KB of JSON that
    gzip to about 5%, which matters on a phone on a highway."""
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    body = response.get("body")
    if (response.get("isBase64Encoded") or not isinstance(body, str) or len(body) < GZIP_MIN_BYTES
            or "gzip" not in headers.get("accept-encoding", "")):
        return response
    response["body"] = base64.b64encode(gzip.compress(body.encode(), compresslevel=6)).decode()
    response["isBase64Encoded"] = True
    response["headers"] = {**response["headers"], "Content-Encoding": "gzip", "Vary": "Accept-Encoding"}
    return response


def _route(route, params) -> Optional[Dict[str, Any]]:
    direction = "reverse" if params.get("direction") == "reverse" else "forward"
    if route == "GET /":
        with open(os.path.join(WEB_DIR, "index.html"), encoding="utf-8") as f:
            return _response(200, f.read(), "text/html; charset=utf-8", max_age=60)
    if route == "GET /accuracy.js":
        with open(os.path.join(WEB_DIR, "accuracy.js"), encoding="utf-8") as f:
            return _response(200, f.read(), "text/javascript; charset=utf-8", max_age=60)
    if route == "GET /api/accuracy":
        result = accuracy_report(params)
        return _response(200, result, max_age=300 if result["source"] == "live" else 3600)
    if route == "GET /api/forecast":
        return _response(200, live(direction))
    if route == "GET /api/replay":
        return _response(200, replay(direction), max_age=3600)
    if route == "GET /api/plan":
        from . import routing

        origin, destination = params.get("from", ""), params.get("to", "")
        uses_gps = routing.is_point(origin) or routing.is_point(destination)
        # A plan from someone's GPS position must not sit in any shared cache.
        return _response(200, plan(origin, destination), max_age=600, private=uses_gps)
    if route == "GET /api/stops":
        from . import routing

        point = routing.parse_point(f"{params.get('lat', '')},{params.get('lon', '')}")
        if not point:
            return _response(400, {"error": "lat and lon are required."}, max_age=0)
        return _response(200, {"results": routing.nearby_stops(*point), "radius_m": routing.STOP_RADIUS_M},
                         max_age=86400)
    if route == "GET /api/speak":
        from . import voice

        text = params.get("text", "").strip()
        if not 1 <= len(text) <= 400:
            return _response(400, {"error": "text must be 1-400 characters."}, max_age=0)
        if not voice.is_hindi_advice(text):
            return _response(400, {"error": "Only the Hindi trip advice can be read aloud."}, max_age=0)
        return {
            "statusCode": 200,
            "isBase64Encoded": True,
            "headers": {"Content-Type": "audio/mpeg", "Cache-Control": "public, max-age=86400"},
            "body": base64.b64encode(speak(text)).decode(),
        }
    if route == "GET /api/suggest":
        from . import routing

        text = params.get("q", "").strip()[:80]
        if len(text) < 3:
            return _response(200, {"results": []}, max_age=0)
        try:  # a bad or out-of-India bias point is not worth failing the suggestion for
            near = routing.parse_point(params.get("near", ""))
        except ValueError:
            near = None
        return _response(200, {"results": routing.suggest(text, near)}, max_age=3600, private=bool(near))
    return None


def api_handler(event, context) -> Dict[str, Any]:
    route = event.get("routeKey", "")
    params = event.get("queryStringParameters") or {}
    try:
        response = _route(route, params)
        if response is None:
            return _response(404, {"error": "Not found"}, max_age=0)
        return _compress(response, event)
    except ValueError as error:  # includes PlaceNotFound: a problem with what the user typed
        return _response(400, {"error": str(error)}, max_age=0)
    except ServiceUnavailable as error:  # an outside service failed; the message names it, not the input
        log.warning("Service unavailable on %s: %s", route, error)
        return _response(503, {"error": str(error)}, max_age=0)
    except Exception as error:  # noqa: BLE001
        from . import routing

        if any(routing.is_point(str(v)) for v in params.values()):
            # Privacy: an exception message could echo the user's GPS position. Log where it
            # failed (type and stack), never the message.
            log.error("Request failed: %s: %s\n%s", route, type(error).__name__,
                      "".join(traceback.format_tb(error.__traceback__)))
        else:
            log.exception("Request failed: %s", route)
        return _response(502, {"error": "Could not build the forecast right now. Try again in a minute."}, max_age=0)
