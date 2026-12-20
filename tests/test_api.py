"""The HTTP API end to end, with Amazon Location, Polly, S3 and Open-Meteo replaced by fakes."""
import base64
import gzip
import io
import json
import logging
import socket
import unittest
import urllib.error
from unittest import mock

from fakes import ClientError, World, body, call, morning_fog_east_of

from kabniklein import app, routing, weather


def has_boto3():
    try:
        import boto3  # noqa: F401
        return True
    except ImportError:
        return False


class JourneyTest(unittest.TestCase):
    """Scenario 1: normal journeys."""

    def plan(self, world, origin, destination):
        response = call("/api/plan", **{"from": origin, "to": destination})
        self.assertEqual(response["statusCode"], 200, response["body"][:300])
        return body(response)

    def check_consistent(self, data):
        options = data["options"]
        self.assertTrue(options)
        self.assertIn(data["recommended"], [o["depart"] for o in options])
        n = len(data["corridor"]["segments"])
        self.assertEqual(len(data["grid"]["risk"]), n)
        for o in options:
            self.assertEqual(len(o["legs"]), n)
            self.assertEqual(o["km_by_band"]["unknown"], 0)
            self.assertLessEqual(abs(sum(o["km_by_band"].values()) - data["corridor"]["total_km"]), n)
            self.assertGreater(o["arrive"], o["depart"])
        departs = [o["depart"] for o in options]
        self.assertEqual(departs, sorted(departs))
        self.assertGreater(departs[0], data["now"])

    def test_delhi_to_lucknow_uses_the_featured_corridor(self):
        with World() as w:
            data = self.plan(w, "Delhi", "Lucknow")
            self.assertEqual(data["route_source"], "featured")
            self.assertEqual(data["direction"], "forward")
            self.assertEqual(w.places.calls, [])            # no Amazon Location call
            self.assertEqual(len(w.meteo.calls), 1)
            self.assertEqual(len(data["options"]), 41)       # every 30 min over 20 h
            self.check_consistent(data)
            self.plan(w, "new delhi", "LUCKNOW")            # aliases and case; served from memory
            self.assertEqual(len(w.meteo.calls), 1)

    def test_lucknow_to_delhi_is_the_featured_corridor_reversed(self):
        with World() as w:
            data = self.plan(w, "Lucknow", "Delhi")
            self.assertEqual(data["direction"], "reverse")
            first_leg = data["options"][0]["legs"][0]["segment"]
            self.assertEqual(first_leg, len(data["corridor"]["segments"]) - 1)
            self.check_consistent(data)

    def test_kanpur_to_delhi(self):
        with World() as w:
            data = self.plan(w, "Kanpur", "Delhi")
            self.assertEqual(data["route_source"], "amazon-location")
            self.assertEqual(data["corridor"]["segments"][0]["name"], "Kanpur")
            self.assertEqual(data["corridor"]["segments"][-1]["name"], "Delhi")
            self.check_consistent(data)
            self.assertTrue(any(k.startswith("routes/") for k in w.s3.puts))
            self.assertTrue(any(k.startswith("weather/") for k in w.s3.puts))

    def test_reverse_of_the_same_route(self):
        with World() as w:
            there = self.plan(w, "Delhi", "Kanpur")
            back = self.plan(w, "Kanpur", "Delhi")
            self.assertAlmostEqual(there["corridor"]["total_km"], back["corridor"]["total_km"], delta=1)
            self.assertAlmostEqual(there["corridor"]["segments"][0]["lat"], back["corridor"]["segments"][-1]["lat"], delta=0.2)

    def test_chandigarh_to_delhi(self):
        with World() as w:
            self.check_consistent(self.plan(w, "Chandigarh", "Delhi"))

    def test_amritsar_to_patna_long_route(self):
        with World() as w:
            data = self.plan(w, "Amritsar", "Patna")
            self.assertGreater(data["corridor"]["total_km"], 1000)
            self.assertGreater(data["corridor"]["segment_km"], 25)
            self.assertLessEqual(len(data["corridor"]["segments"]), 41)
            self.check_consistent(data)
            self.assertLess(len(json.dumps(data)), 1_000_000)

    def test_short_local_journey(self):
        with World() as w:
            data = self.plan(w, "Delhi", "Ghaziabad")
            self.assertEqual(len(data["corridor"]["segments"]), 1)
            self.assertTrue(all(o["fog_break"] is None for o in data["options"]))
            self.check_consistent(data)

    def test_very_long_journey_near_the_limit(self):
        with World() as w:
            w.routes.detour = 1.2
            data = self.plan(w, "Chennai", "Guwahati")  # ~1,950 km of road
            self.assertLess(data["corridor"]["total_km"], app.MAX_ROUTE_KM)
            self.check_consistent(data)

    def test_route_over_the_limit_is_rejected(self):
        with World():
            response = call("/api/plan", **{"from": "Jammu", "to": "Kanyakumari"})
            self.assertEqual(response["statusCode"], 400)
            self.assertIn("2500 km", body(response)["error"])

    def test_recommends_waiting_for_morning_fog_to_lift(self):
        with World(scenario=morning_fog_east_of(78.5)) as w:
            data = self.plan(w, "Delhi", "Kanpur")
            first = data["options"][0]
            best = next(o for o in data["options"] if o["depart"] == data["recommended"])
            self.assertGreater(first["km_by_band"]["dense"], 0)
            self.assertEqual(best["km_by_band"]["dense"], 0)
            self.assertGreater(best["depart"], first["depart"])


class InputTest(unittest.TestCase):
    """Scenario 3: what users type."""

    def status(self, origin, destination):
        with World():
            response = call("/api/plan", **{"from": origin, "to": destination})
            return response["statusCode"], body(response).get("error", "")

    def test_empty_and_missing(self):
        for origin, destination in (("", "Agra"), ("Agra", ""), ("   ", "Agra"), ("", "")):
            self.assertEqual(self.status(origin, destination)[0], 400)
        with World():
            self.assertEqual(call("/api/plan")["statusCode"], 400)

    def test_same_place(self):
        code, error = self.status("Kanpur", "kanpur")
        self.assertEqual(code, 400)
        self.assertIn("too close", error)

    def test_invalid_and_foreign_coordinates(self):
        for text in ("91.0,200.0", "51.5,-0.12", "0,0"):
            code, error = self.status(text, "Delhi")
            self.assertEqual(code, 400, text)
            self.assertIn("outside India", error)

    def test_unknown_place_and_odd_characters(self):
        for text in ("Atlantis", "<script>alert(1)</script>", "लखनऊ", "Delhi%ZZ", "'; DROP TABLE x;--"):
            code, error = self.status(text, "Delhi")
            self.assertEqual(code, 400, text)
            self.assertIn("Couldn't find", error)

    def test_very_long_address_is_truncated(self):
        with World() as w:
            call("/api/plan", **{"from": "x" * 10000, "to": "Delhi"})
            self.assertTrue(all(len(c[1]["QueryText"]) <= 160 for c in w.places.calls if c[0] == "geocode"))

    def test_gps_start(self):
        with World() as w:
            response = call("/api/plan", **{"from": "26.4499,80.3319", "to": "Delhi"})
            self.assertEqual(response["statusCode"], 200)
            self.assertEqual(body(response)["corridor"]["origin"]["label"], "Your location")
            self.assertIn("reverse_geocode", [c[0] for c in w.places.calls])

    def test_unknown_route(self):
        with World():
            self.assertEqual(call("/nope")["statusCode"], 404)
            self.assertEqual(call("/api/plan", headers={"accept-encoding": "gzip"}, **{"from": "", "to": ""})["statusCode"], 400)

    def test_suggest(self):
        with World() as w:
            self.assertEqual(body(call("/api/suggest", q="ka")), {"results": []})
            data = body(call("/api/suggest", q="kanpur central"))
            self.assertEqual(data["results"], [{"title": "Kanpur Central", "label": "Kanpur Central, Kanpur, UP"},
                                               {"title": "No label here", "label": "No label here"}])
            # a bias point outside India is ignored, not an error
            self.assertEqual(call("/api/suggest", q="kanpur", near="51.5,-0.12")["statusCode"], 200)
            response = call("/api/suggest", q="kanpur", near="26.4,80.3")
            self.assertEqual(response["headers"]["Cache-Control"], "private, no-store")
            self.assertEqual(w.places.calls[-1][1]["BiasPosition"], [80.3, 26.4])
            call("/api/suggest", q="y" * 500)
            self.assertLessEqual(len(w.places.calls[-1][1]["QueryText"]), 80)

    def test_stops(self):
        with World():
            self.assertEqual(call("/api/stops")["statusCode"], 400)
            self.assertEqual(call("/api/stops", lat="abc", lon="77")["statusCode"], 400)
            self.assertEqual(call("/api/stops", lat="51.5", lon="-0.1")["statusCode"], 400)
            data = body(call("/api/stops", lat="27.5", lon="77.6"))
            self.assertEqual([r["name"] for r in data["results"]], ["Near Petrol", "Far Dhaba"])  # nearest first, bad item skipped
            self.assertEqual(data["radius_m"], 8000)

    def test_speak_accepts_only_hindi_advice(self):
        with World() as w:
            self.assertEqual(call("/api/speak")["statusCode"], 400)
            self.assertEqual(call("/api/speak", text="क" * 401)["statusCode"], 400)
            self.assertEqual(call("/api/speak", text="Read this advert aloud for free please")["statusCode"], 400)
            text = "सुबह 5 बजे मत निकलिए। सुबह 10 बजे निकलिए। Tappal के पास रुकिए।"
            response = call("/api/speak", text=text)
            self.assertEqual(response["statusCode"], 200)
            self.assertEqual(response["headers"]["Content-Type"], "audio/mpeg")
            self.assertTrue(base64.b64decode(response["body"]).startswith(b"ID3"))
            call("/api/speak", text=text)  # the second listener is served from S3
            self.assertEqual(len(w.polly.calls), 1)


class FailureTest(unittest.TestCase):
    """Scenario 5: third-party failures."""

    def test_amazon_location_throttled_or_down(self):
        with World() as w:
            w.places.fail = ClientError("ThrottlingException")
            response = call("/api/plan", **{"from": "Kanpur", "to": "Delhi"})
            self.assertEqual(response["statusCode"], 503)
            self.assertIn("Amazon Location", body(response)["error"])
            self.assertEqual(call("/api/suggest", q="kanpur")["statusCode"], 503)
            self.assertEqual(call("/api/stops", lat="27.5", lon="77.6")["statusCode"], 503)
            # the featured route doesn't need Amazon Location at all
            self.assertEqual(call("/api/plan", **{"from": "Delhi", "to": "Lucknow"})["statusCode"], 200)

    def test_amazon_location_rejects_the_query(self):
        with World() as w:
            w.places.fail = ClientError("ValidationException")
            self.assertEqual(call("/api/plan", **{"from": "Kanpur", "to": "Delhi"})["statusCode"], 400)

    def test_no_road_route(self):
        with World() as w:
            w.routes.empty = True
            response = call("/api/plan", **{"from": "Kanpur", "to": "Delhi"})
            self.assertEqual(response["statusCode"], 400)
            self.assertIn("road route", body(response)["error"])

    def test_route_without_geometry(self):
        with World() as w:
            w.routes.calculate_routes = lambda **kw: {"Routes": [{"Legs": [{"Geometry": {}}], "Summary": {}}]}
            self.assertEqual(call("/api/plan", **{"from": "Kanpur", "to": "Delhi"})["statusCode"], 400)

    def test_town_names_failing_does_not_fail_the_plan(self):
        with World() as w:
            def broken(**kwargs):
                raise ClientError("InternalServerException")
            w.places.reverse_geocode = broken
            data = body(call("/api/plan", **{"from": "Kanpur", "to": "Delhi"}))
            names = [s["name"] for s in data["corridor"]["segments"]]
            self.assertEqual(names[0], "Kanpur")
            self.assertTrue(names[1].startswith("km "))

    @unittest.skipIf(has_boto3(), "boto3 is installed here, so this would call real AWS")
    def test_without_aws_the_featured_route_and_replay_still_work(self):
        with World():
            routing._clients.clear()
            self.assertEqual(call("/api/plan", **{"from": "Kanpur", "to": "Delhi"})["statusCode"], 503)
            self.assertEqual(call("/api/plan", **{"from": "Delhi", "to": "Lucknow"})["statusCode"], 200)
            self.assertEqual(call("/api/replay")["statusCode"], 200)

    def test_polly_down_is_not_retried_with_another_voice(self):
        with World() as w:
            w.polly.fail_all = ClientError("ThrottlingException")
            self.assertEqual(call("/api/speak", text="सुबह 10 बजे निकलिए")["statusCode"], 503)
            self.assertEqual(len(w.polly.calls), 1)

    def test_polly_neural_voice_unavailable_falls_back(self):
        with World() as w:
            w.polly.fail_neural = ClientError("EngineNotSupportedException")
            self.assertEqual(call("/api/speak", text="सुबह 10 बजे निकलिए")["statusCode"], 200)
            self.assertEqual([c["VoiceId"] for c in w.polly.calls], ["Kajal", "Aditi"])

    def test_s3_down_does_not_fail_plans(self):
        with World() as w:
            w.s3.fail = ClientError("ServiceUnavailable")
            self.assertEqual(call("/api/plan", **{"from": "Kanpur", "to": "Delhi"})["statusCode"], 200)
            self.assertEqual(call("/api/plan", **{"from": "Delhi", "to": "Lucknow"})["statusCode"], 200)
            self.assertEqual(call("/api/speak", text="सुबह 10 बजे निकलिए")["statusCode"], 200)

    def test_open_meteo_failure_is_a_clear_503(self):
        with World() as w:
            w.meteo.fail = weather.ForecastUnavailable("The weather service did not answer. Try again in a minute.")
            response = call("/api/plan", **{"from": "Kanpur", "to": "Delhi"})
            self.assertEqual(response["statusCode"], 503)
            self.assertIn("weather service", body(response)["error"])
            self.assertEqual(response["headers"]["Cache-Control"], "no-store")


class OpenMeteoClientTest(unittest.TestCase):
    """weather._get and weather.validate against broken answers (no network: urlopen is mocked)."""

    def setUp(self):
        self.pause = weather.RETRY_PAUSE_S
        weather.RETRY_PAUSE_S = 0
        self.corridor = {"segments": [{"lat": 26.0, "lon": 80.0}, {"lat": 26.5, "lon": 80.5}]}

    def tearDown(self):
        weather.RETRY_PAUSE_S = self.pause

    def answer(self, payload):
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        response = mock.MagicMock()
        response.__enter__.return_value = io.BytesIO(raw)
        return response

    def good(self, n=2, hours=3):
        h = {"time": [f"2025-12-23T0{i}:00" for i in range(hours)], "visibility": [100] * hours,
             "temperature_2m": [8] * hours, "dew_point_2m": [8] * hours, "wind_speed_10m": [3] * hours}
        return [{"hourly": dict(h)} for _ in range(n)]

    def test_good_answer(self):
        with mock.patch("urllib.request.urlopen", return_value=self.answer(self.good())) as urlopen:
            self.assertEqual(len(weather.forecast(self.corridor)), 2)
            self.assertLessEqual(urlopen.call_args.kwargs["timeout"], 10)

    def test_timeout_is_retried_once_then_fails(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError(socket.timeout("timed out"))) as urlopen:
            with self.assertRaises(weather.ForecastUnavailable):
                weather.forecast(self.corridor)
            self.assertEqual(urlopen.call_count, 2)

    def test_transient_error_then_success(self):
        error = urllib.error.HTTPError("u", 502, "Bad Gateway", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=[error, self.answer(self.good())]):
            self.assertEqual(len(weather.forecast(self.corridor)), 2)

    def test_rate_limited(self):
        error = urllib.error.HTTPError("u", 429, "Too Many Requests", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaisesRegex(weather.ForecastUnavailable, "rate limit"):
                weather.forecast(self.corridor)

    def test_bad_request_is_not_retried(self):
        error = urllib.error.HTTPError("u", 400, "Bad Request", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=error) as urlopen:
            with self.assertRaises(weather.ForecastUnavailable):
                weather.forecast(self.corridor)
            self.assertEqual(urlopen.call_count, 1)

    def test_network_down(self):
        with mock.patch("urllib.request.urlopen", side_effect=ConnectionResetError()):
            with self.assertRaises(weather.ForecastUnavailable):
                weather.forecast(self.corridor)

    def test_unusable_answers(self):
        bad_answers = {
            "invalid json": b"<html>502</html>",
            "empty list": [],
            "empty object": {},
            "partial: one location for two points": self.good(n=1),
            "missing field": [{"hourly": {k: v for k, v in loc["hourly"].items() if k != "visibility"}} for loc in self.good()],
            "uneven hours": [self.good(hours=3)[0], self.good(hours=2)[0]],
            "no hours": self.good(hours=0),
            "error object": {"error": True, "reason": "Latitude must be in range"},
        }
        for name, payload in bad_answers.items():
            with self.subTest(name), mock.patch("urllib.request.urlopen", return_value=self.answer(payload)):
                with self.assertRaises(weather.ForecastUnavailable):
                    weather.forecast(self.corridor)


class PrivacyTest(unittest.TestCase):
    GPS = "26.44991,80.33187"

    def test_gps_plans_never_touch_s3(self):
        with World() as w:
            response = call("/api/plan", **{"from": self.GPS, "to": "Delhi"})
            self.assertEqual(response["statusCode"], 200)
            self.assertEqual(w.s3.puts, [])
            self.assertEqual(w.s3.gets, [])
            self.assertEqual(response["headers"]["Cache-Control"], "private, no-store")
            response = call("/api/plan", **{"from": "Delhi", "to": self.GPS})
            self.assertEqual(w.s3.puts, [])
            self.assertEqual(response["headers"]["Cache-Control"], "private, no-store")

    def test_named_places_are_cached_and_publicly_cacheable(self):
        with World() as w:
            response = call("/api/plan", **{"from": "Kanpur", "to": "Delhi"})
            self.assertTrue(w.s3.puts)
            self.assertIn("public", response["headers"]["Cache-Control"])

    def test_gps_position_is_not_logged_on_failure(self):
        with World() as w, self.assertLogs(level=logging.DEBUG) as logs:
            logging.getLogger().warning("start")  # assertLogs needs at least one record
            w.meteo.fail = RuntimeError(f"boom near {self.GPS}")  # even if an exception carried it...
            call("/api/plan", **{"from": self.GPS, "to": "Delhi"})
            w.meteo.fail = weather.ForecastUnavailable("The weather service did not answer.")
            call("/api/plan", **{"from": self.GPS, "to": "Delhi"})
        text = "\n".join(logs.output)
        self.assertIn("RuntimeError", text)       # the failure is still logged, with its stack...
        self.assertNotIn("26.44991", text)        # ...but never the position
        self.assertNotIn("80.33187", text)

    def test_gps_never_in_the_share_link_logic(self):
        with open(app.os.path.join(app.WEB_DIR, "index.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertIn('history.replaceState(null, "", gps ? "?"', html)
        self.assertIn("gps ? location.origin + location.pathname", html)


class CacheTest(unittest.TestCase):
    def test_memory_cache_is_bounded(self):
        memory = app._Memory(5)
        for i in range(50):
            memory.put(i, i)
        self.assertEqual(len(memory.items), 5)
        self.assertIsNone(memory.get(0, 60))
        self.assertEqual(memory.get(49, 60), 49)
        self.assertIsNone(memory.get(49, 0))  # too old

    def test_repeat_plans_do_not_call_outside_services_again(self):
        with World() as w:
            call("/api/plan", **{"from": "Kanpur", "to": "Delhi"})
            location_calls, meteo_calls = len(w.places.calls) + len(w.routes.calls), len(w.meteo.calls)
            call("/api/plan", **{"from": "  kanpur", "to": "DELHI "})
            self.assertEqual(len(w.places.calls) + len(w.routes.calls), location_calls)
            self.assertEqual(len(w.meteo.calls), meteo_calls)
            app._plan_cache.clear()  # a new Lambda: served from S3, still no outside calls
            call("/api/plan", **{"from": "Kanpur", "to": "Delhi"})
            self.assertEqual(len(w.meteo.calls), meteo_calls)

    def test_old_weather_cache_entries_still_work(self):
        with World() as w:
            call("/api/plan", **{"from": "Kanpur", "to": "Delhi"})
            key = next(k for k in w.s3.objects if k.startswith("weather/"))
            w.s3.objects[key] = json.dumps(json.loads(w.s3.objects[key])["grid"]).encode()  # the old shape
            app._plan_cache.clear()
            self.assertEqual(call("/api/plan", **{"from": "Kanpur", "to": "Delhi"})["statusCode"], 200)

    def test_no_bucket_means_no_s3(self):
        with World(bucket=None) as w:
            self.assertEqual(call("/api/plan", **{"from": "Kanpur", "to": "Delhi"})["statusCode"], 200)
            self.assertEqual(w.s3.puts + w.s3.gets, [])


class FeaturedForecastTest(unittest.TestCase):
    def stored(self, w, generated_at):
        doc = {"generated_at": generated_at, "grid": app.fetch_and_score(app.model.load_corridor())["grid"]}
        w.s3.objects[app.LATEST_KEY] = json.dumps(doc).encode()
        w.meteo.calls.clear()

    def test_fresh_stored_forecast_is_used(self):
        with World() as w:
            self.stored(w, "2025-12-23T02:30")
            data = body(call("/api/forecast"))
            self.assertEqual(data["generated_at"], "2025-12-23T02:30")
            self.assertEqual(w.meteo.calls, [])

    def test_stale_stored_forecast_is_refreshed(self):
        with World() as w:
            self.stored(w, "2025-12-22T20:00")
            data = body(call("/api/forecast"))
            self.assertEqual(data["generated_at"], "2025-12-23T03:10")
            self.assertEqual(len(w.meteo.calls), 1)

    def test_stale_forecast_is_better_than_none(self):
        with World() as w:
            self.stored(w, "2025-12-22T20:00")
            w.meteo.fail = weather.ForecastUnavailable("down")
            self.assertEqual(body(call("/api/forecast"))["generated_at"], "2025-12-22T20:00")

    def test_no_forecast_at_all(self):
        with World() as w:
            w.meteo.fail = weather.ForecastUnavailable("The weather service did not answer.")
            self.assertEqual(call("/api/forecast")["statusCode"], 503)

    def test_ingest_stores_latest_and_history(self):
        with World() as w:
            result = app.ingest_handler({}, None)
            self.assertEqual(result["generated_at"], "2025-12-23T03:10")
            self.assertIn(app.LATEST_KEY, w.s3.objects)
            self.assertIn("forecast/history/2025-12-23T03.json", w.s3.objects)


class ResponseTest(unittest.TestCase):
    def test_gzip_when_the_client_accepts_it(self):
        with World():
            plain = call("/api/replay")
            zipped = call("/api/replay", headers={"Accept-Encoding": "gzip, deflate, br"})
            self.assertTrue(zipped["isBase64Encoded"])
            self.assertEqual(zipped["headers"]["Content-Encoding"], "gzip")
            raw = gzip.decompress(base64.b64decode(zipped["body"])).decode()
            self.assertEqual(json.loads(raw), json.loads(plain["body"]))
            self.assertLess(len(zipped["body"]), len(plain["body"]) / 5)
            small = call("/api/stops", headers={"accept-encoding": "gzip"})
            self.assertNotIn("Content-Encoding", small["headers"])

    def test_page_is_served(self):
        with World():
            response = call("/")
            self.assertEqual(response["statusCode"], 200)
            self.assertIn("text/html", response["headers"]["Content-Type"])
            self.assertIn("Kab Niklein", response["body"])

    def test_plan_contract_matches_what_the_page_reads(self):
        with World(scenario=morning_fog_east_of(79)):
            data = body(call("/api/plan", **{"from": "Delhi", "to": "Kanpur"}))
        for key in ("mode", "title", "now", "direction", "corridor", "grid", "observations", "options", "recommended", "generated_at"):
            self.assertIn(key, data)
        self.assertTrue({"name", "total_km", "segments"} <= set(data["corridor"]))
        self.assertTrue({"id", "name", "path", "km_start", "km_end", "lat", "lon"} <= set(data["corridor"]["segments"][0]))
        self.assertTrue({"hours", "risk", "visibility_m", "uncertain"} <= set(data["grid"]))
        option = data["options"][0]
        self.assertTrue({"depart", "arrive", "duration_h", "km_by_band", "legs", "fog_break", "exposure"} <= set(option))
        self.assertTrue({"dense", "fog", "patchy", "lower", "unknown"} <= set(option["km_by_band"]))
        self.assertTrue({"segment", "enter", "band", "risk", "uncertain"} <= set(option["legs"][0]))
        breaks = [o["fog_break"] for o in data["options"] if o["fog_break"]]
        self.assertTrue(breaks, "this scenario should produce at least one fog break")
        self.assertTrue({"position", "near", "lat", "lon", "km_from_start", "arrive", "resume", "wait_min", "saves_dense_km"}
                        <= set(breaks[0]["stop"]))
        self.assertTrue({"arrive", "km_by_band", "legs"} <= set(breaks[0]))

    def test_replay_includes_verification(self):
        data = body(call("/api/replay"))
        v = data["verification"]
        self.assertEqual(len(v["stations"]), 2)
        for event in ("dense", "fog"):
            pooled = v["pooled"][event]
            self.assertEqual(pooled["hits"] + pooled["misses"] + pooled["false_alarms"] + pooled["correct_negatives"], pooled["n"])
            self.assertEqual(pooled["n"], sum(s[event]["n"] for s in v["stations"]))
        self.assertEqual(data["recommended"], "2025-12-23T09:30")
        five = next(o for o in data["options"] if o["depart"].endswith("05:00"))
        best = next(o for o in data["options"] if o["depart"] == data["recommended"])
        self.assertGreater(five["km_by_band"]["dense"], 200)
        self.assertEqual(best["km_by_band"]["dense"], 0)


if __name__ == "__main__":
    unittest.main()
