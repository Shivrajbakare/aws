"""Test doubles for the outside world: Open-Meteo, Amazon Location, Amazon Polly and S3.

Nothing here touches the network or AWS, so every scenario is reproducible."""
import datetime as dt
import io
import json
import logging
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from kabniklein import app, routing, voice, weather  # noqa: E402

# Expected warnings (S3 misses, injected failures) would otherwise flood the test output;
# tests that care about logs capture them with assertLogs.
logging.getLogger().addHandler(logging.NullHandler())

# Real city centres (lat, lon), for realistic route geometry and distances.
CITIES = {
    "delhi": (28.6139, 77.2090), "lucknow": (26.8467, 80.9462), "kanpur": (26.4499, 80.3319),
    "chandigarh": (30.7333, 76.7794), "amritsar": (31.6340, 74.8723), "patna": (25.5941, 85.1376),
    "noida": (28.5355, 77.3910), "ghaziabad": (28.6692, 77.4538), "agra": (27.1767, 78.0081),
    "chennai": (13.0827, 80.2707), "guwahati": (26.1445, 91.7362), "kochi": (9.9312, 76.2673),
    "jammu": (32.7266, 74.8570), "kanyakumari": (8.0883, 77.5385),
}


def hours_from(start, n):
    return [(start + dt.timedelta(hours=i)).strftime("%Y-%m-%dT%H:00") for i in range(n)]


def hourly(hours, vis, temp=10.0, dew=10.0, wind=3.0):
    n = len(hours)
    as_list = lambda v: v if isinstance(v, list) else [v] * n  # noqa: E731
    return {"time": hours, "visibility": as_list(vis), "temperature_2m": as_list(temp),
            "dew_point_2m": as_list(dew), "wind_speed_10m": as_list(wind)}


def tiny_corridor(n=4, km=25):
    return {"base_speed_kmh": 80, "total_km": km * n,
            "segments": [{"id": i, "km_start": km * i, "km_end": km * (i + 1), "name": f"S{i}",
                          "lat": 26 + 0.2 * i + 0.1, "lon": 80.0,
                          "path": [[26 + 0.2 * i, 80.0], [26 + 0.2 * (i + 1), 80.0]]} for i in range(n)]}


def clear(hours):
    return hourly(hours, 20000, temp=18, dew=6, wind=12)


def foggy_until(hours, last_foggy_hour, vis=100):
    """Dense fog every day until `last_foggy_hour` (exclusive), clear and dry afterwards."""
    fog = [int(h[11:13]) < last_foggy_hour for h in hours]
    return hourly(hours, [vis if f else 20000 for f in fog], temp=[8 if f else 18 for f in fog], dew=6, wind=12)


def grid_for(corridor, rows):
    from kabniklein import model
    return model.build_grid(corridor, rows)


# ---------------------------------------------------------------- Open-Meteo


class FakeOpenMeteo:
    """Replaces weather._get. `scenario(lat, lon, hour_of_day)` -> (visibility, temp, dew, wind)."""

    def __init__(self, start, scenario=None, hours=72):
        self.start, self.hours, self.calls = start, hours, []
        self.scenario = scenario or (lambda lat, lon, h: (20000, 18, 6, 12))
        self.fail = None  # an exception to raise instead of answering

    def __call__(self, url, params, timeout=None, attempts=2):
        self.calls.append((url, dict(params)))
        if self.fail:
            raise self.fail
        lats = [float(x) for x in params["latitude"].split(",")]
        lons = [float(x) for x in params["longitude"].split(",")]
        stamps = hours_from(self.start, self.hours)
        out = []
        for lat, lon in zip(lats, lons):
            rows = [self.scenario(lat, lon, int(s[11:13])) for s in stamps]
            out.append({"hourly": {"time": stamps, "visibility": [r[0] for r in rows],
                                   "temperature_2m": [r[1] for r in rows], "dew_point_2m": [r[2] for r in rows],
                                   "wind_speed_10m": [r[3] for r in rows]}})
        return out


def morning_fog_east_of(lon_limit):
    """Dense fog east of a longitude until 10:00, clear elsewhere and later."""
    def scenario(lat, lon, h):
        if lon > lon_limit and h < 10:
            return (120, 9, 8.8, 3)
        return (20000, 18, 6, 12)
    return scenario


# ---------------------------------------------------------------- Amazon Location


class ClientError(Exception):
    """Shaped like botocore's ClientError: .response['Error']['Code']."""

    def __init__(self, code, message="error"):
        super().__init__(message)
        self.response = {"Error": {"Code": code, "Message": message}}


def _haversine(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


class FakePlaces:
    def __init__(self):
        self.calls = []
        self.fail = None
        self.nearby = None

    def _check(self, op, kwargs):
        self.calls.append((op, kwargs))
        if self.fail:
            raise self.fail

    def geocode(self, **kwargs):
        self._check("geocode", kwargs)
        key = kwargs["QueryText"].strip().lower()
        if key not in CITIES:
            return {"ResultItems": []}
        lat, lon = CITIES[key]
        return {"ResultItems": [{"Title": f"{key.title()}, India", "Position": [lon, lat],
                                 "Address": {"Locality": key.title()}}]}

    def reverse_geocode(self, **kwargs):
        self._check("reverse_geocode", kwargs)
        lon, lat = kwargs["QueryPosition"]
        return {"ResultItems": [{"Title": f"Town {lat:.1f}", "Address": {"Locality": f"Town {lat:.1f}"}}]}

    def suggest(self, **kwargs):
        self._check("suggest", kwargs)
        return {"ResultItems": [{"Title": "Kanpur Central", "Place": {"Address": {"Label": "Kanpur Central, Kanpur, UP"}}},
                                {"Title": "No label here"}]}

    def search_nearby(self, **kwargs):
        self._check("search_nearby", kwargs)
        if self.nearby is not None:
            return self.nearby
        lon, lat = kwargs["QueryPosition"]
        return {"ResultItems": [
            {"Title": "Far Dhaba", "Distance": 6000, "Position": [lon + 0.05, lat], "Categories": [{"Id": "restaurant"}]},
            {"Title": "Near Petrol", "Distance": 800, "Position": [lon + 0.01, lat], "Categories": [{"Id": "petrol-gasoline_station"}]},
            {"Title": "Broken item without position"},
        ]}


class FakeRoutes:
    def __init__(self, detour=1.25, speed_kmh=70):
        self.calls, self.fail, self.detour, self.speed = [], None, detour, speed_kmh
        self.empty = False

    def calculate_routes(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            raise self.fail
        if self.empty:
            return {"Routes": []}
        (lon1, lat1), (lon2, lat2) = kwargs["Origin"], kwargs["Destination"]
        straight = _haversine((lat1, lon1), (lat2, lon2))
        steps = max(2, int(straight))  # a point about every km
        line = [[lon1 + (lon2 - lon1) * i / steps, lat1 + (lat2 - lat1) * i / steps] for i in range(steps + 1)]
        distance = straight * self.detour
        return {"Routes": [{"Legs": [{"Geometry": {"LineString": line}}],
                            "Summary": {"Distance": distance * 1000, "Duration": distance / self.speed * 3600}}]}


class FakePolly:
    def __init__(self):
        self.calls, self.fail_neural, self.fail_all = [], None, None

    def synthesize_speech(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail_all:
            raise self.fail_all
        if self.fail_neural and kwargs["Engine"] == "neural":
            raise self.fail_neural
        return {"AudioStream": io.BytesIO(b"ID3-fake-mp3-" + kwargs["VoiceId"].encode())}


class FakeS3:
    def __init__(self):
        self.objects, self.puts, self.gets = {}, [], []
        self.fail = None

    def get_object(self, Bucket, Key):  # noqa: N803 - boto3 names
        self.gets.append(Key)
        if self.fail:
            raise self.fail
        if Key not in self.objects:
            raise ClientError("NoSuchKey")
        return {"Body": io.BytesIO(self.objects[Key])}

    def put_object(self, Bucket, Key, Body, ContentType=None):  # noqa: N803
        self.puts.append(Key)
        if self.fail:
            raise self.fail
        self.objects[Key] = Body if isinstance(Body, bytes) else Body.encode()


class World:
    """Install all fakes, with a fixed 'now', and restore everything afterwards."""

    def __init__(self, now=dt.datetime(2025, 12, 23, 3, 10), bucket="test-bucket", scenario=None):
        self.now = now
        self.bucket = bucket
        self.places, self.routes, self.polly, self.s3 = FakePlaces(), FakeRoutes(), FakePolly(), FakeS3()
        self.meteo = FakeOpenMeteo(now.replace(hour=0, minute=0), scenario)

    def __enter__(self):
        self._saved = (weather._get, app.now_ist, app._s3, dict(routing._clients), voice._client,
                       os.environ.get("BUCKET"), dict(app._cache))
        weather._get = self.meteo
        app.now_ist = lambda: self.now
        app._s3 = self.s3
        routing._clients.clear()
        routing._clients.update({"geo-places": self.places, "geo-routes": self.routes})
        voice._client = self.polly
        if self.bucket:
            os.environ["BUCKET"] = self.bucket
        else:
            os.environ.pop("BUCKET", None)
        app._cache.update(at=0, doc=None)
        app._plan_cache.clear()
        app._accuracy_cache.clear()
        self._validation_dir = os.environ.pop("VALIDATION_DIR", None)
        return self

    def __exit__(self, *exc):
        get, now, s3, clients, polly, bucket, cache = self._saved
        weather._get, app.now_ist, app._s3, voice._client = get, now, s3, polly
        routing._clients.clear()
        routing._clients.update(clients)
        if bucket is None:
            os.environ.pop("BUCKET", None)
        else:
            os.environ["BUCKET"] = bucket
        app._cache.clear()
        app._cache.update(cache)
        app._plan_cache.clear()
        app._accuracy_cache.clear()
        if self._validation_dir is not None:
            os.environ["VALIDATION_DIR"] = self._validation_dir
        return False


def call(route, headers=None, **params):
    event = {"routeKey": f"GET {route}", "queryStringParameters": params or None}
    if headers:
        event["headers"] = headers
    return app.api_handler(event, None)


def body(response):
    return json.loads(response["body"])
