"""The fog risk index: visibility mapping, physics, persistence, disagreement, bands, bad data."""
import datetime as dt
import unittest

from fakes import hourly, hours_from, tiny_corridor

from kabniklein import model


def one_cell(vis, temp, dew, wind, hour=2):
    hours = hours_from(dt.datetime(2025, 12, 23, hour), 1)
    grid = model.build_grid(tiny_corridor(1), [hourly(hours, vis, temp=temp, dew=dew, wind=wind)])
    return grid["risk"][0][0], grid["uncertain"][0][0]


class VisibilityRiskTest(unittest.TestCase):
    def test_documented_anchor_points(self):
        # README: <=200 m = 100, 500 m = 75, 1 km = 50, 2 km = 25, >=8 km = 0
        for metres, expected in ((0, 100), (50, 100), (200, 100), (500, 75), (1000, 50), (2000, 25), (8000, 0), (50000, 0)):
            self.assertAlmostEqual(model.visibility_risk(metres), expected, msg=metres)

    def test_interpolates_between_anchors(self):
        self.assertAlmostEqual(model.visibility_risk(350), 87.5)
        self.assertAlmostEqual(model.visibility_risk(750), 62.5)
        self.assertAlmostEqual(model.visibility_risk(3500), 15)

    def test_monotonic_never_increases_with_visibility(self):
        values = [model.visibility_risk(v) for v in range(0, 12001, 10)]
        self.assertTrue(all(a >= b for a, b in zip(values, values[1:])))
        self.assertTrue(all(0 <= v <= 100 for v in values))

    def test_band_thresholds_match_visibility(self):
        # where each band starts on the forecast-visibility scale (documented in the README)
        self.assertEqual(model.band(model.visibility_risk(600)), "dense")   # 70
        self.assertEqual(model.band(model.visibility_risk(601)), "fog")
        self.assertEqual(model.band(model.visibility_risk(1200)), "fog")    # 45
        self.assertEqual(model.band(model.visibility_risk(1201)), "patchy")
        self.assertEqual(model.band(model.visibility_risk(2000)), "patchy")  # 25
        self.assertEqual(model.band(model.visibility_risk(2001)), "lower")


class BandTest(unittest.TestCase):
    def test_boundaries_are_exclusive_and_exhaustive(self):
        cases = {0: "lower", 24: "lower", 24.99: "lower", 25: "patchy", 44.99: "patchy", 45: "fog",
                 69.99: "fog", 70: "dense", 100: "dense", None: "unknown"}
        for risk, expected in cases.items():
            self.assertEqual(model.band(risk), expected, msg=risk)

    def test_every_integer_score_has_exactly_one_band(self):
        for risk in range(0, 101):
            self.assertIn(model.band(risk), {"dense", "fog", "patchy", "lower"})


class PhysicsRiskTest(unittest.TestCase):
    def test_bounded_for_any_inputs(self):
        for temp in (-5, 0, 8, 15, 30):
            for spread in (-2, 0, 0.5, 3, 10):
                for wind in (0, 5, 12, 40, 120):
                    for hour in range(24):
                        r = model.physics_risk(temp, temp - spread, wind, hour)
                        self.assertTrue(0 <= r <= 100, (temp, spread, wind, hour, r))

    def test_supersaturated_reading_is_treated_as_saturated(self):
        # model output can have dew point above temperature by a rounding error
        self.assertEqual(model.physics_risk(8, 8.4, 3, 5), model.physics_risk(8, 8, 3, 5))

    def test_more_wind_never_raises_risk(self):
        values = [model.physics_risk(8, 7.8, w, 4) for w in range(0, 60)]
        self.assertTrue(all(a >= b - 1e-9 for a, b in zip(values, values[1:])))  # float noise at clamps

    def test_drier_air_never_raises_risk(self):
        values = [model.physics_risk(10, 10 - s / 10, 3, 4) for s in range(0, 100)]
        self.assertTrue(all(a >= b - 1e-9 for a, b in zip(values, values[1:])))

    def test_unusually_high_wind_kills_physics_risk(self):
        self.assertLess(model.physics_risk(8, 8, 60, 4), 11)

    def test_night_and_early_morning_are_the_fog_hours(self):
        night = model.physics_risk(8, 8, 3, 4)
        afternoon = model.physics_risk(8, 8, 3, 14)
        evening = model.physics_risk(8, 8, 3, 21)
        self.assertGreater(night, evening)
        self.assertGreater(evening, afternoon)

    def test_missing_inputs(self):
        self.assertIsNone(model.physics_risk(None, 5, 3, 4))
        self.assertIsNone(model.physics_risk(8, None, 3, 4))
        self.assertIsNone(model.physics_risk(8, 5, None, 4))


class GridTest(unittest.TestCase):
    def test_dense_fog_everywhere(self):
        risk, unsure = one_cell(80, 8, 8, 2)
        self.assertEqual(risk, 100)
        self.assertFalse(unsure)

    def test_extremely_low_visibility_is_capped_at_100(self):
        self.assertEqual(one_cell(0, 8, 8, 0)[0], 100)

    def test_no_fog_anywhere(self):
        risk, unsure = one_cell(25000, 20, 5, 15, hour=14)
        self.assertEqual(risk, 0)
        self.assertFalse(unsure)

    def test_physics_counts_at_85_percent(self):
        # visibility clear (0) and physics saturated calm night (100): risk 85, flagged as disagreement
        risk, unsure = one_cell(20000, 8, 8, 2)
        self.assertEqual(risk, 85)
        self.assertTrue(unsure)

    def test_disagreement_is_never_shown_as_lower_risk(self):
        # the smallest risk a disagreeing cell can get: physics 45 above a clear forecast
        for vis in (8000, 9000, 20000):
            for temp, dew, wind, hour in ((8, 6.5, 6, 3), (8, 7, 9, 3), (10, 8, 5, 4), (8, 8, 3, 2)):
                risk, unsure = one_cell(vis, temp, dew, wind, hour)
                if unsure:
                    self.assertGreaterEqual(risk, 25, (vis, temp, dew, wind, hour))

    def test_missing_visibility_is_never_shown_as_lower_risk(self):
        # dry, windy afternoon: physics says ~0, but with no visibility forecast we can't call it clear
        risk, unsure = one_cell(None, 20, 5, 20, hour=14)
        self.assertTrue(unsure)
        self.assertEqual(model.band(risk), "patchy")

    def test_missing_dew_point_uses_visibility_and_is_flagged(self):
        risk, unsure = one_cell(150, 8, None, 3)
        self.assertEqual(risk, 100)
        self.assertTrue(unsure)

    def test_all_missing_is_unknown(self):
        risk, unsure = one_cell(None, None, None, None)
        self.assertIsNone(risk)
        self.assertTrue(unsure)

    def test_inconsistent_data_takes_the_worse_signal(self):
        # visibility says thick fog, physics says dry and windy afternoon: believe the fog
        risk, unsure = one_cell(150, 25, 5, 30, hour=14)
        self.assertEqual(risk, 100)
        self.assertTrue(unsure)

    def test_scores_are_bounded_integers(self):
        hours = hours_from(dt.datetime(2025, 12, 23), 48)
        import random
        rnd = random.Random(7)
        rows = [hourly(hours, [rnd.choice([None, rnd.uniform(0, 30000)]) for _ in hours],
                       temp=[rnd.uniform(-2, 30) for _ in hours], dew=[rnd.uniform(-5, 30) for _ in hours],
                       wind=[rnd.uniform(0, 80) for _ in hours]) for _ in range(5)]
        grid = model.build_grid(tiny_corridor(5), rows)
        for row in grid["risk"]:
            for r in row:
                self.assertTrue(r is None or (isinstance(r, int) and 0 <= r <= 100), r)

    def test_rejects_forecast_count_that_does_not_match_segments(self):
        hours = hours_from(dt.datetime(2025, 12, 23), 3)
        with self.assertRaises(ValueError):
            model.build_grid(tiny_corridor(3), [hourly(hours, 100)] * 2)
        with self.assertRaises(ValueError):
            model.build_grid(tiny_corridor(1), [])


class PersistenceTest(unittest.TestCase):
    def grid(self, start_hour, vis, temp, dew=8):
        hours = hours_from(dt.datetime(2025, 12, 23, start_hour), len(vis))
        return model.build_grid(tiny_corridor(1), [hourly(hours, vis, temp=temp, dew=dew, wind=12)])["risk"][0]

    def test_morning_burn_off_falls_20_percent_per_hour(self):
        risk = self.grid(7, [100, 20000, 20000, 20000, 20000], [8, 20, 20, 20, 20])
        self.assertEqual(risk, [100, 80, 64, 51, 41])

    def test_never_raises_risk(self):
        risk = self.grid(7, [20000, 20000, 150], [20, 20, 8])
        self.assertEqual(risk[:2], [0, 0])
        self.assertEqual(risk[2], 100)

    def test_does_not_apply_at_night(self):
        # forecast clears at 03:00: physics decides, no persistence buffer outside 06-14
        risk = self.grid(2, [100, 20000], [8, 20])
        self.assertEqual(risk, [100, 0])

    def test_ends_after_the_burn_off_window(self):
        risk = self.grid(13, [100, 20000, 20000], [8, 20, 20])
        self.assertEqual(risk, [100, 80, 0])  # 14:00 buffered, 15:00 is outside the window


if __name__ == "__main__":
    unittest.main()
