"""Ablation re-scoring, threshold sweeps, chronological split and calibration helpers.

The first test runs on the real bundled backtest: it checks that the experimental re-scoring
reproduces production Model B exactly, which is what makes the ablation results trustworthy.
All other data here is TEST FIXTURE data."""
import datetime as dt
import gzip
import json
import unittest

import fakes  # noqa: F401 - puts src/ on the path

from kabniklein import accuracy, experiments as ex, model


def row(hour, vis=20000, temp=18.0, dew=6.0, wind=12.0, station="VIDP", obs=5000, retrieved=None):
    t = dt.datetime(2026, 1, 1, 18, 30) + dt.timedelta(hours=hour)   # hour 0 = 00:00 IST
    return {"source": "test-fixture", "station": station, "valid_utc": t.strftime("%Y-%m-%dT%H:%MZ"), "retrieved_at": retrieved,
            "fc_vis_m": vis, "temp_c": temp, "dew_c": dew, "wind_kmh": wind, "obs_status": "ok", "obs_vis_m": obs}


class ReproductionTest(unittest.TestCase):
    def test_full_variant_reproduces_production_scores_on_the_real_backtest(self):
        with gzip.open(accuracy.BACKTEST_FILE, "rt", encoding="utf-8") as f:
            pairs = json.load(f)["pairs"]
        self.assertEqual(ex.score_variant(pairs, "B"), [p["risk"] for p in pairs])
        a = ex.score_variant(pairs, "A")
        self.assertTrue(all(abs(x - p["vis_risk"]) < 0.05 for x, p in zip(a, pairs)))

    def test_full_variant_matches_build_grid_on_a_fixture_series(self):
        rows = [row(h, vis=[150, 300, 800, 3000, 12000, 20000][h % 6], temp=10 + h % 5, dew=9.5, wind=h % 12) for h in range(30)]
        hourly = {"time": [(dt.datetime(2026, 1, 2) + dt.timedelta(hours=h)).strftime("%Y-%m-%dT%H:00") for h in range(30)],
                  "visibility": [r["fc_vis_m"] for r in rows], "temperature_2m": [r["temp_c"] for r in rows],
                  "dew_point_2m": [r["dew_c"] for r in rows], "wind_speed_10m": [r["wind_kmh"] for r in rows]}
        grid = model.build_grid({"segments": [{}]}, [hourly])
        self.assertEqual(ex.score_variant(rows, "B"), grid["risk"][0])


class VariantTest(unittest.TestCase):
    def test_saturated_calm_night_raises_only_physics_variants(self):
        r = [row(3, vis=20000, temp=8.0, dew=7.8, wind=2.0)]   # 03:00 IST
        self.assertEqual(ex.score_variant(r, "A"), [0])
        self.assertEqual(ex.score_variant(r, "A+dewpoint"), [85.0])
        self.assertEqual(ex.score_variant(r, "B"), [85])

    def test_wind_and_time_factors(self):
        windy_noon = [row(12, vis=20000, temp=8.0, dew=7.8, wind=15.0)]   # calm factor 0.4, time factor 0.3
        self.assertEqual(ex.score_variant(windy_noon, "A+dewpoint"), [85.0])
        self.assertEqual(ex.score_variant(windy_noon, "A+dewpoint+wind"), [34.0])
        self.assertEqual(ex.score_variant(windy_noon, "A+dewpoint+time"), [25.5])
        self.assertEqual(ex.score_variant(windy_noon, "A+physics"), [10.2])

    def test_persistence_only_within_one_forecast_and_consecutive_hours(self):
        series = [row(6, vis=150), row(7, vis=20000), row(8, vis=20000)]
        self.assertEqual(ex.score_variant(series, "A+persistence"), [100.0, 80.0, 64.0])
        self.assertEqual(ex.score_variant(series, "A"), [100.0, 0, 0])
        split = [row(6, vis=150, retrieved="r1"), row(7, vis=20000, retrieved="r2")]
        self.assertEqual(ex.score_variant(split, "A+persistence"), [100.0, 0])
        gap = [row(6, vis=150), row(8, vis=20000)]
        self.assertEqual(ex.score_variant(gap, "A+persistence"), [100.0, 0])

    def test_order_of_input_does_not_matter(self):
        series = [row(6, vis=150), row(7, vis=20000), row(8, vis=20000)]
        self.assertEqual(ex.score_variant(list(reversed(series)), "A+persistence"), [64.0, 80.0, 100.0])

    def test_missing_inputs(self):
        r = [row(3, vis=None, temp=None)]
        self.assertEqual(ex.score_variant(r, "A"), [None])
        self.assertEqual(ex.score_variant(r, "physics-only"), [None])


class SweepTest(unittest.TestCase):
    def test_sweep_and_threshold_choice(self):
        scores = [90, 80, 60, 50, 40, 30, 20, 10]
        observed = [True, True, False, True, False, False, False, False]
        rows = {r["threshold"]: r for r in ex.sweep(scores, observed, thresholds=(25, 45, 70, 85))}
        self.assertEqual((rows[45]["tp"], rows[45]["fp"], rows[45]["fn"]), (3, 1, 0))
        self.assertEqual(rows[85]["recall"], 1 / 3)
        self.assertEqual(ex.choose_threshold(scores, observed, "f1", thresholds=range(5, 100, 5))["threshold"], 45)
        pick = ex.choose_threshold(scores, observed, "precision_at_recall", thresholds=range(5, 100, 5), min_recall=0.6)
        self.assertEqual((pick["threshold"], pick["precision"]), (65, 1.0))

    def test_average_precision(self):
        self.assertEqual(ex.average_precision([3, 2, 1], [True, True, False]), 1.0)
        self.assertAlmostEqual(ex.average_precision([3, 2, 1], [False, True, True]), 0.5 * 0.5 + 0.5 * (2 / 3))
        self.assertIsNone(ex.average_precision([1, 2], [False, False]))
        # ties are grouped, not ordered favourably
        self.assertEqual(ex.average_precision([1, 1], [True, False]), 0.5)


class SplitTest(unittest.TestCase):
    def test_chronological_split_keeps_nights_whole(self):
        rows = [row(h) for h in range(-30, 60)]
        parts = ex.split_by_night(rows, {"dev": ("2025-12-31", "2026-01-01"), "test": ("2026-01-02", "2026-01-05")})
        self.assertEqual(len(parts["dev"]) + len(parts["test"]), len(rows))
        self.assertLess(max(p["valid_utc"] for p in parts["dev"]), min(p["valid_utc"] for p in parts["test"]))

    def test_overlapping_periods_are_refused(self):
        with self.assertRaises(ValueError):
            ex.split_by_night([], {"a": ("2026-01-01", "2026-01-10"), "b": ("2026-01-10", "2026-01-20")})


class CalibrationTest(unittest.TestCase):
    def test_reliability_bins(self):
        rel = ex.reliability([5, 5, 95, 95], [False, True, True, True])
        self.assertEqual(rel[0]["observed_frequency"], 0.5)
        self.assertEqual(rel[-1]["observed_frequency"], 1.0)
        self.assertEqual(rel[1]["n"], 0)

    def test_binned_probability_and_scores(self):
        scores = [5] * 10 + [95] * 10
        observed = [False] * 9 + [True] + [True] * 8 + [False] * 2
        table = ex.fit_binned_probability(scores, observed, prior=0)
        self.assertAlmostEqual(ex.apply_probability(table, 5), 0.1)
        self.assertAlmostEqual(ex.apply_probability(table, 95), 0.8)
        self.assertAlmostEqual(ex.brier([0.1, 0.9], [False, True]), 0.01)
        self.assertAlmostEqual(ex.expected_calibration_error([0.1] * 10, [False] * 9 + [True]), 0.0)


if __name__ == "__main__":
    unittest.main()
