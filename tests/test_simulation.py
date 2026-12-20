"""Trip simulation, departure recommendation and the fog-break planner."""
import datetime as dt
import random
import unittest

from fakes import clear, foggy_until, hourly, hours_from, tiny_corridor

from kabniklein import model

DAY = dt.datetime(2025, 12, 23)


def grid_of(corridor, rows):
    return model.build_grid(corridor, rows)


class TimingTest(unittest.TestCase):
    def setUp(self):
        self.hours = hours_from(DAY, 48)

    def test_clear_road_takes_distance_over_base_speed(self):
        c = tiny_corridor(4)
        trip = model.simulate_trip(c, grid_of(c, [clear(self.hours)] * 4), DAY.replace(hour=12))
        self.assertAlmostEqual(trip["duration_h"], 100 / 80, places=2)
        self.assertEqual(trip["km_by_band"]["lower"], 100)
        self.assertEqual(trip["exposure"], 0)

    def test_thick_fog_halves_speed(self):
        c = tiny_corridor(4)
        trip = model.simulate_trip(c, grid_of(c, [hourly(self.hours, 50, temp=8, dew=8, wind=2)] * 4), DAY.replace(hour=2))
        self.assertAlmostEqual(trip["duration_h"], 100 / 40, places=2)
        self.assertEqual(trip["km_by_band"]["dense"], 100)
        self.assertEqual(trip["exposure"], 100)
        self.assertEqual(trip["max_risk"], 100)

    def test_departure_at_midnight_and_crossing_into_next_day(self):
        c = tiny_corridor(8)
        grid = grid_of(c, [clear(self.hours)] * 8)
        trip = model.simulate_trip(c, grid, DAY.replace(hour=23, minute=30))
        self.assertEqual(trip["arrive"], "2025-12-24T02:00")  # 200 km at 80 km/h
        enters = [leg["enter"] for leg in trip["legs"]]
        self.assertEqual(enters, sorted(enters))
        self.assertTrue(any(e.startswith("2025-12-24") for e in enters))
        midnight = model.simulate_trip(c, grid, DAY.replace(hour=0))
        self.assertEqual(midnight["legs"][0]["hour_index"], 0)

    def test_enter_times_follow_the_speed_of_each_leg(self):
        c = tiny_corridor(3)
        trip = model.simulate_trip(c, grid_of(c, [clear(self.hours)] * 3), DAY.replace(hour=12))
        self.assertEqual([leg["enter"][11:] for leg in trip["legs"]], ["12:00", "12:18", "12:37"])

    def test_risk_is_interpolated_between_forecast_hours(self):
        # 100 at 02:00, 0 at 03:00 (night: no persistence buffer). Halfway is 50.
        c = tiny_corridor(1)
        vis = [100 if h == 2 else 20000 for h in range(48)]
        temp = [8 if h == 2 else 20 for h in range(48)]
        grid = grid_of(c, [hourly(self.hours, vis, temp=temp, dew=5, wind=12)])
        self.assertEqual(model.sample(grid, 0, DAY.replace(hour=2))[0], 100)
        self.assertAlmostEqual(model.sample(grid, 0, DAY.replace(hour=2, minute=30))[0], 50)
        self.assertEqual(model.sample(grid, 0, DAY.replace(hour=3))[0], 0)

    def test_half_hour_departures_see_different_weather(self):
        c = tiny_corridor(4)
        grid = grid_of(c, [foggy_until(self.hours, 9)] * 4)
        a = model.simulate_trip(c, grid, DAY.replace(hour=9))
        b = model.simulate_trip(c, grid, DAY.replace(hour=9, minute=30))
        self.assertNotEqual(a["legs"][0]["risk"], b["legs"][0]["risk"])

    def test_risk_is_read_when_the_car_reaches_the_middle_of_the_stretch(self):
        # one long 80 km stretch: entered at 02:30, middle reached at ~03:00 (clear by then)
        c = tiny_corridor(1, km=80)
        vis = [100 if h == 2 else 20000 for h in range(48)]
        temp = [8 if h == 2 else 20 for h in range(48)]
        grid = grid_of(c, [hourly(self.hours, vis, temp=temp, dew=5, wind=12)])
        trip = model.simulate_trip(c, grid, DAY.replace(hour=2, minute=30))
        self.assertLess(trip["legs"][0]["risk"], 50)

    def test_trip_past_the_forecast_horizon_is_unknown_and_not_offered(self):
        c = tiny_corridor(4)
        grid = grid_of(c, [clear(self.hours)] * 4)
        late = model.simulate_trip(c, grid, DAY.replace(day=24, hour=22, minute=30))
        self.assertGreater(late["km_by_band"]["unknown"], 0)
        options = model.departure_options(c, grid, DAY.replace(day=24, hour=18), DAY.replace(day=24, hour=23))
        self.assertTrue(options)
        self.assertTrue(all(o["km_by_band"]["unknown"] == 0 for o in options))
        self.assertLess(options[-1]["depart"], "2025-12-24T22:30")

    def test_departure_before_the_forecast_starts_is_unknown(self):
        c = tiny_corridor(2)
        grid = grid_of(c, [clear(self.hours)] * 2)
        trip = model.simulate_trip(c, grid, DAY - dt.timedelta(hours=2))
        self.assertGreater(trip["km_by_band"]["unknown"], 0)

    def test_missing_forecast_hours_make_those_trips_unknown(self):
        c = tiny_corridor(2)
        rows = [clear(self.hours) for _ in range(2)]
        for row in rows:  # a hole in the forecast at 10:00
            for key in ("visibility", "temperature_2m", "dew_point_2m", "wind_speed_10m"):
                row[key] = list(row[key])
                row[key][10] = None
        grid = grid_of(c, rows)
        self.assertIsNone(grid["risk"][0][10])
        options = model.departure_options(c, grid, DAY.replace(hour=7), DAY.replace(hour=13))
        departs = [o["depart"][11:] for o in options]
        self.assertIn("07:00", departs)
        self.assertNotIn("10:00", departs)
        self.assertIn("12:00", departs)

    def test_slow_road_takes_longer(self):
        c = tiny_corridor(4)
        grid = grid_of(c, [clear(self.hours)] * 4)
        c_slow = dict(c, base_speed_kmh=40)
        self.assertAlmostEqual(model.simulate_trip(c_slow, grid, DAY.replace(hour=12))["duration_h"], 2.5, places=2)

    def test_uneven_segments_use_their_real_lengths(self):
        c = {"base_speed_kmh": 80, "total_km": 50, "segments": [
            {"id": 0, "km_start": 0, "km_end": 10, "name": "A", "path": [[26, 80], [26.1, 80]]},
            {"id": 1, "km_start": 10, "km_end": 50, "name": "B", "path": [[26.1, 80], [26.4, 80]]}]}
        grid = grid_of(c, [clear(self.hours), hourly(self.hours, 50, temp=8, dew=8, wind=2)])
        trip = model.simulate_trip(c, grid, DAY.replace(hour=3))
        self.assertEqual(trip["km_by_band"], {"dense": 40, "fog": 0, "patchy": 0, "lower": 10, "unknown": 0})
        self.assertEqual(trip["exposure"], 40.0)

    def test_band_totals_add_up_to_the_route(self):
        c = tiny_corridor(10, km=23.7)
        rnd = random.Random(3)
        rows = [hourly(self.hours, [rnd.choice([100, 700, 1500, 20000]) for _ in self.hours], temp=12, dew=5, wind=12)
                for _ in range(10)]
        grid = grid_of(c, rows)
        for hour in range(0, 20):
            trip = model.simulate_trip(c, grid, DAY.replace(hour=hour))
            self.assertLessEqual(abs(sum(trip["km_by_band"].values()) - 237), 3)

    def test_reverse_meets_the_same_fog_from_the_other_end(self):
        c = tiny_corridor(4)
        grid = grid_of(c, [clear(self.hours)] * 3 + [hourly(self.hours, 50, temp=8, dew=8, wind=2)])
        fwd = model.simulate_trip(c, grid, DAY.replace(hour=12))
        rev = model.simulate_trip(c, grid, DAY.replace(hour=12), "reverse")
        self.assertEqual(fwd["legs"][-1]["band"], "dense")
        self.assertEqual(rev["legs"][0]["band"], "dense")
        self.assertEqual(fwd["km_by_band"], rev["km_by_band"])


class RecommendTest(unittest.TestCase):
    def opt(self, depart, dense, exposure):
        return {"depart": depart, "km_by_band": {"dense": dense}, "exposure": exposure}

    def test_no_options(self):
        self.assertIsNone(model.recommend([]))

    def test_least_thick_fog_wins_over_earlier(self):
        best = model.recommend([self.opt("2025-12-23T05:00", 50, 60), self.opt("2025-12-23T09:00", 0, 90)])
        self.assertEqual(best["depart"], "2025-12-23T09:00")

    def test_ties_go_to_the_earliest(self):
        best = model.recommend([self.opt("2025-12-23T11:00", 0, 20), self.opt("2025-12-23T10:00", 0, 20)])
        self.assertEqual(best["depart"], "2025-12-23T10:00")

    def test_does_not_wait_hours_for_a_little_less_exposure(self):
        best = model.recommend([self.opt("2025-12-23T10:00", 0, 30), self.opt("2025-12-23T20:00", 0, 25)])
        self.assertEqual(best["depart"], "2025-12-23T10:00")

    def test_but_does_wait_for_much_less_exposure(self):
        best = model.recommend([self.opt("2025-12-23T10:00", 0, 120), self.opt("2025-12-23T13:00", 0, 40)])
        self.assertEqual(best["depart"], "2025-12-23T13:00")

    def test_recommendation_is_one_of_the_options_and_has_least_thick_fog(self):
        c = tiny_corridor(6)
        hours = hours_from(DAY, 48)
        grid = grid_of(c, [foggy_until(hours, 7 + i) for i in range(6)])
        options = model.departure_options(c, grid, DAY.replace(hour=3), DAY.replace(hour=23))
        best = model.recommend(options)
        self.assertIn(best, options)
        self.assertEqual(best["km_by_band"]["dense"], min(o["km_by_band"]["dense"] for o in options))


def brute_force_break(corridor, grid, depart, direction):
    """The original, unoptimised search: simulate every stop and wait in full."""
    segments = model.ordered_segments(corridor, direction)
    min_km = max(model.BREAK_MIN_KM, model.BREAK_MIN_FRACTION * corridor["total_km"])
    candidates = []
    km_done = 0.0
    for position in range(1, len(segments)):
        km_done += segments[position - 1]["km_end"] - segments[position - 1]["km_start"]
        if km_done < min_km:
            continue
        for wait in model.BREAK_WAITS:
            trip = model.simulate_trip(corridor, grid, depart, direction, stop=(position, wait))
            if trip["km_by_band"]["unknown"]:
                continue
            candidates.append((trip["km_by_band"]["dense"], trip["exposure"], position, wait))
    return model.choose_break(candidates)


class FogBreakTest(unittest.TestCase):
    def setUp(self):
        self.hours = hours_from(DAY, 36)

    def test_optimised_search_matches_brute_force(self):
        rnd = random.Random(11)
        checked = 0
        for trial in range(25):
            n = rnd.randint(4, 14)
            c = tiny_corridor(n, km=rnd.choice([20, 25, 33]))
            rows = [foggy_until(self.hours, rnd.randint(5, 12), vis=rnd.choice([80, 300, 700])) if rnd.random() < 0.6
                    else clear(self.hours) for _ in range(n)]
            grid = grid_of(c, rows)
            for direction in ("forward", "reverse"):
                depart = DAY.replace(hour=rnd.randint(2, 8), minute=rnd.choice([0, 30]))
                expected = brute_force_break(c, grid, depart, direction)
                got = model.fog_break(c, grid, depart, direction)
                baseline = model.simulate_trip(c, grid, depart, direction)
                if got:
                    self.assertEqual((got["stop"]["position"], got["stop"]["wait_min"]), expected, (trial, direction))
                    checked += 1
                elif expected and baseline["km_by_band"]["dense"]:
                    trip = model.simulate_trip(c, grid, depart, direction, stop=expected)
                    self.assertLess(baseline["km_by_band"]["dense"] - trip["km_by_band"]["dense"], model.BREAK_MIN_SAVING_KM)
        self.assertGreater(checked, 5)

    def test_drives_the_clear_part_then_waits(self):
        c = tiny_corridor(8)
        grid = grid_of(c, [clear(self.hours)] * 4 + [foggy_until(self.hours, 9)] * 4)
        base = model.simulate_trip(c, grid, DAY.replace(hour=5))
        trip = model.fog_break(c, grid, DAY.replace(hour=5))
        s = trip["stop"]
        self.assertEqual(s["position"], 4)
        self.assertEqual(s["km_from_start"], 100)
        # the persistence buffer keeps the far half dense until ~09:37, so even the 3 h
        # maximum wait leaves one stretch of thick fog: 100 km -> 25 km
        self.assertEqual(base["km_by_band"]["dense"], 100)
        self.assertEqual(trip["km_by_band"]["dense"], 25)
        self.assertEqual(s["saves_dense_km"], 75)
        resume = dt.datetime.fromisoformat(s["resume"]) - dt.datetime.fromisoformat(s["arrive"])
        self.assertEqual(resume, dt.timedelta(minutes=s["wait_min"]))
        self.assertIn(s["wait_min"], model.BREAK_WAITS)
        # the car is back on the road exactly when it resumes
        self.assertEqual(trip["legs"][4]["enter"], s["resume"])

    def test_stop_point_is_the_end_of_the_last_stretch_driven(self):
        c = tiny_corridor(8)
        grid = grid_of(c, [foggy_until(self.hours, 9)] * 4 + [clear(self.hours)] * 4)
        trip = model.fog_break(c, grid, DAY.replace(hour=5), "reverse")
        s = trip["stop"]
        before = model.ordered_segments(c, "reverse")[s["position"] - 1]
        self.assertEqual([s["lat"], s["lon"]], before["path"][0])  # reverse drives each path backwards
        self.assertEqual(s["near"], before["name"])

    def test_never_stops_in_the_first_stretch_of_the_trip(self):
        c = tiny_corridor(20)  # 500 km: no stop before 75 km (15%)
        grid = grid_of(c, [foggy_until(self.hours, 9)] * 20)
        trip = model.fog_break(c, grid, DAY.replace(hour=4))
        if trip:
            self.assertGreaterEqual(trip["stop"]["km_from_start"], 75)

    def test_no_break_when_fog_is_everywhere_all_day(self):
        c = tiny_corridor(6)
        grid = grid_of(c, [hourly(self.hours, 50, temp=8, dew=8, wind=2)] * 6)
        self.assertIsNone(model.fog_break(c, grid, DAY.replace(hour=5)))

    def test_no_break_when_the_route_is_clear(self):
        c = tiny_corridor(6)
        grid = grid_of(c, [clear(self.hours)] * 6)
        self.assertIsNone(model.fog_break(c, grid, DAY.replace(hour=5)))

    def test_no_break_when_fog_outlasts_the_longest_wait(self):
        # fog on the far half lasts until 17:00; even a 3 h wait can't avoid it
        c = tiny_corridor(8)
        grid = grid_of(c, [clear(self.hours)] * 4 + [foggy_until(self.hours, 17)] * 4)
        self.assertIsNone(model.fog_break(c, grid, DAY.replace(hour=5)))

    def test_small_savings_are_not_suggested(self):
        c = tiny_corridor(8, km=10)  # 80 km, fog on the last 10 km only: at most 10 km saved
        grid = grid_of(c, [clear(self.hours)] * 7 + [foggy_until(self.hours, 9)])
        self.assertIsNone(model.fog_break(c, grid, DAY.replace(hour=7)))

    def test_shortest_useful_wait_is_chosen(self):
        # fog on the far half lifts at 08:00 (persistence keeps it dense until ~08:37); arriving
        # ~07:15, a 90 min wait skips all thick fog. Waiting the 3 h maximum only trims moderate fog.
        c = tiny_corridor(8)
        grid = grid_of(c, [clear(self.hours)] * 4 + [hourly(self.hours, [50 if int(h[11:13]) < 8 else 20000 for h in self.hours],
                                                             temp=[8 if int(h[11:13]) < 8 else 20 for h in self.hours],
                                                             dew=5, wind=12)] * 4)
        trip = model.fog_break(c, grid, DAY.replace(hour=6))
        self.assertIsNotNone(trip)
        self.assertEqual(trip["km_by_band"]["dense"], 0)
        self.assertEqual(trip["stop"]["wait_min"], 90)
        self.assertEqual(trip["stop"]["position"], 4)

    def test_choose_break_rule(self):
        # less thick fog always wins, whatever the wait
        self.assertEqual(model.choose_break([(25, 10, 4, 30), (0, 90, 4, 180)]), (4, 180))
        # same thick fog: shortest wait within tolerance of the least exposure (40 * 1.3 + 10 = 62)
        self.assertEqual(model.choose_break([(0, 60, 4, 60), (0, 40, 4, 180)]), (4, 60))
        self.assertEqual(model.choose_break([(0, 70, 4, 60), (0, 40, 4, 180)]), (4, 180))
        # same wait and exposure: the stop further along
        self.assertEqual(model.choose_break([(0, 40, 3, 60), (0, 40, 5, 60)]), (5, 60))
        self.assertIsNone(model.choose_break([]))

    def test_break_adds_at_most_the_wait(self):
        c = tiny_corridor(8)
        grid = grid_of(c, [clear(self.hours)] * 4 + [foggy_until(self.hours, 9)] * 4)
        base = model.simulate_trip(c, grid, DAY.replace(hour=5))
        trip = model.fog_break(c, grid, DAY.replace(hour=5))
        self.assertLessEqual(trip["duration_h"], base["duration_h"] + trip["stop"]["wait_min"] / 60 + 0.01)

    def test_break_never_runs_past_the_forecast(self):
        hours = hours_from(DAY, 10)  # forecast ends at 09:00
        c = tiny_corridor(8)
        grid = grid_of(c, [clear(hours)] * 4 + [foggy_until(hours, 9)] * 4)
        trip = model.fog_break(c, grid, DAY.replace(hour=5))
        if trip:
            self.assertEqual(trip["km_by_band"]["unknown"], 0)


if __name__ == "__main__":
    unittest.main()
