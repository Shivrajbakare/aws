import datetime as dt
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from kabniklein import app, model  # noqa: E402


def hourly(hours, vis, temp=10.0, dew=10.0, wind=3.0):
    n = len(hours)
    as_list = lambda v: v if isinstance(v, list) else [v] * n  # noqa: E731
    return {"time": hours, "visibility": as_list(vis), "temperature_2m": as_list(temp),
            "dew_point_2m": as_list(dew), "wind_speed_10m": as_list(wind)}


def hours_from(start, n):
    return [(start + dt.timedelta(hours=i)).strftime("%Y-%m-%dT%H:00") for i in range(n)]


def tiny_corridor(n=4):
    return {"base_speed_kmh": 80, "total_km": 25 * n,
            "segments": [{"id": i, "km_start": 25 * i, "km_end": 25 * (i + 1), "name": f"S{i}",
                          "path": [[26 + 0.2 * i, 80.0], [26 + 0.2 * (i + 1), 80.0]]} for i in range(n)]}


class RiskTest(unittest.TestCase):
    def test_visibility_drives_risk(self):
        self.assertEqual(model.visibility_risk(100), 100)
        self.assertEqual(model.visibility_risk(500), 75)
        self.assertEqual(model.visibility_risk(10000), 0)
        self.assertIsNone(model.visibility_risk(None))

    def test_physics_needs_saturation_and_calm(self):
        self.assertGreater(model.physics_risk(8, 7.8, 3, 5), 90)
        self.assertLess(model.physics_risk(15, 8, 3, 5), 5)       # dry air
        self.assertLess(model.physics_risk(8, 7.8, 25, 5), 15)    # windy
        self.assertLess(model.physics_risk(8, 7.8, 3, 13), 35)    # afternoon

    def test_bands(self):
        self.assertEqual([model.band(r) for r in (90, 50, 30, 5, None)], ["dense", "fog", "patchy", "lower", "unknown"])

    def test_fog_lingers_after_forecast_clears(self):
        hours = hours_from(dt.datetime(2025, 12, 23, 6), 4)
        # forecast: dense fog at 06-07, then suddenly 10 km and dry at 08-09
        grid = model.build_grid(tiny_corridor(1), [hourly(hours, [100, 100, 10000, 10000], temp=[8, 8, 15, 16], dew=[8, 8, 8, 8])])
        self.assertEqual(grid["risk"][0][:2], [100, 100])
        self.assertEqual(grid["risk"][0][2], 80)   # not 0: persistence buffer
        self.assertEqual(grid["risk"][0][3], 64)

    def test_disagreement_is_flagged(self):
        hours = hours_from(dt.datetime(2025, 12, 23, 2), 1)
        grid = model.build_grid(tiny_corridor(1), [hourly(hours, 10000, temp=8, dew=8, wind=2)])
        self.assertTrue(grid["uncertain"][0][0])
        self.assertGreaterEqual(grid["risk"][0][0], 70)  # treated as risky, never as clear


class AdvisorTest(unittest.TestCase):
    def setUp(self):
        start = dt.datetime(2025, 12, 23, 0)
        hours = hours_from(start, 30)
        # dense fog everywhere until 09:00, clear afterwards (dry, breezy)
        vis = [100 if i < 9 else 15000 for i in range(30)]
        temp = [8 if i < 9 else 18 for i in range(30)]
        self.corridor = tiny_corridor(4)
        self.grid = model.build_grid(self.corridor, [hourly(hours, vis, temp=temp, dew=6, wind=12) for _ in range(4)])
        self.start = start

    def test_fog_slows_the_car(self):
        foggy = model.simulate_trip(self.corridor, self.grid, self.start.replace(hour=2))
        self.assertGreater(foggy["duration_h"], 100 / 80)
        self.assertEqual(foggy["km_by_band"]["dense"], 100)

    def test_recommends_waiting_for_fog_to_lift(self):
        options = model.departure_options(self.corridor, self.grid, self.start.replace(hour=4), self.start.replace(hour=16))
        best = model.recommend(options)
        self.assertEqual(best["km_by_band"]["dense"], 0)
        # fog lingers (persistence buffer, 26 at 14:00, 0 at 15:00): pick the first slot whose every
        # stretch is lower risk at the moment the car reaches it, not the last option in the window.
        # Risk is read at each stretch's midpoint time, interpolated between hours, so leaving at
        # 14:00 meets risks of about 21, 13, 3 and 0 (it was 15:00 when the whole first hour used 26).
        self.assertEqual(best["depart"], "2025-12-23T14:00")
        self.assertTrue(all(leg["band"] == "lower" for leg in best["legs"]))
        earlier = next(o for o in options if o["depart"] == "2025-12-23T13:30")
        self.assertTrue(any(leg["band"] != "lower" for leg in earlier["legs"]))
        self.assertNotEqual(best["depart"], options[-1]["depart"])

    def test_fog_break_drives_the_clear_part_then_waits(self):
        # 8 segments (200 km). First half clear all morning, second half dense until 09:00.
        start = dt.datetime(2025, 12, 23, 0)
        hours = hours_from(start, 30)
        clear = hourly(hours, 15000, temp=18, dew=6, wind=12)
        foggy = hourly(hours, [100 if i < 9 else 15000 for i in range(30)],
                       temp=[8 if i < 9 else 18 for i in range(30)], dew=6, wind=12)
        corridor = tiny_corridor(8)
        grid = model.build_grid(corridor, [clear] * 4 + [foggy] * 4)
        trip = model.fog_break(corridor, grid, start.replace(hour=5))
        self.assertIsNotNone(trip)
        self.assertEqual(trip["stop"]["position"], 4)           # stop where the fog begins
        self.assertLess(trip["km_by_band"]["dense"], 100)
        self.assertGreaterEqual(trip["stop"]["saves_dense_km"], 25)

    def test_no_fog_break_when_route_is_clear(self):
        trip = model.simulate_trip(self.corridor, self.grid, self.start.replace(hour=15))
        self.assertIsNone(model.fog_break(self.corridor, self.grid, self.start.replace(hour=15), baseline=trip))

    def test_reverse_direction_visits_segments_backwards(self):
        trip = model.simulate_trip(self.corridor, self.grid, self.start.replace(hour=12), "reverse")
        self.assertEqual([leg["segment"] for leg in trip["legs"]], [3, 2, 1, 0])

    def test_skips_trips_beyond_forecast(self):
        options = model.departure_options(self.corridor, self.grid, self.start.replace(hour=20),
                                          self.start + dt.timedelta(hours=29))
        self.assertTrue(all(o["km_by_band"]["unknown"] == 0 for o in options))


class CorridorTest(unittest.TestCase):
    def test_any_route_is_cut_into_named_segments(self):
        from kabniklein import corridor
        # a straight line north along a meridian, ~1 degree latitude = ~111 km
        coords = [[77.0, 26.0 + i * 0.01] for i in range(301)]  # ~334 km
        built = corridor.build(coords, "A → B", 70, namer=lambda pts: [f"town{i}" for i in range(len(pts))])
        self.assertAlmostEqual(built["total_km"], 333.6, delta=1)
        self.assertEqual(built["segment_km"], 25)
        self.assertEqual(len(built["segments"]), 13)
        self.assertEqual(built["segments"][-1]["km_end"], built["total_km"])
        self.assertEqual(built["segments"][3]["name"], "town3")

    def test_long_routes_use_longer_segments(self):
        from kabniklein import corridor
        self.assertEqual(corridor.segment_length_for(500), 25)
        self.assertEqual(corridor.segment_length_for(2000), 50)

    def test_gps_points_are_recognised(self):
        from kabniklein import routing
        self.assertEqual(routing.parse_point("28.6139,77.2090"), (28.6139, 77.209))
        self.assertEqual(routing.parse_point(" 26.85 , 80.95 "), (26.85, 80.95))
        self.assertIsNone(routing.parse_point("Connaught Place, New Delhi"))
        self.assertIsNone(routing.parse_point("Sector 18"))
        with self.assertRaises(routing.PlaceNotFound):
            routing.parse_point("51.5,-0.12")  # London

    def test_namer_failure_falls_back_to_km_labels(self):
        from kabniklein import corridor

        def broken(points):
            raise RuntimeError("no network")
        built = corridor.build([[77.0, 26.0], [77.0, 26.5]], "A → B", 70, namer=broken)
        self.assertEqual(built["segments"][0]["name"], "km 0")


class ReplayApiTest(unittest.TestCase):
    def test_plan_rejects_empty_input(self):
        response = app.api_handler({"routeKey": "GET /api/plan", "queryStringParameters": {"from": "", "to": "Agra"}}, None)
        self.assertEqual(response["statusCode"], 400)

    def test_replay_endpoint_recommends_later_departure(self):
        response = app.api_handler({"routeKey": "GET /api/replay", "queryStringParameters": {}}, None)
        self.assertEqual(response["statusCode"], 200)
        body = json.loads(response["body"])
        five = next(o for o in body["options"] if o["depart"].endswith("05:00"))
        best = next(o for o in body["options"] if o["depart"] == body["recommended"])
        self.assertGreater(five["km_by_band"]["dense"], 100)
        self.assertLess(best["km_by_band"]["dense"], five["km_by_band"]["dense"])
        self.assertEqual(len(body["observations"]), 2)

    def test_page_is_served(self):
        response = app.api_handler({"routeKey": "GET /"}, None)
        self.assertIn("Kab Niklein", response["body"])


if __name__ == "__main__":
    unittest.main()
