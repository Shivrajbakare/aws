"""Block bootstrap, station-night clustering, event counting and autocorrelation.

TEST FIXTURES ONLY: synthetic pairs labelled source='test-fixture'."""
import datetime as dt
import unittest

import fakes  # noqa: F401 - puts src/ on the path

from kabniklein import resampling as rs

BASE = dt.datetime(2026, 1, 1, 12, 30)  # 18:00 IST


def pair(hour_offset, obs, a, b, station="VIDP"):
    t = BASE + dt.timedelta(hours=hour_offset)
    return {"source": "test-fixture", "station": station, "valid_utc": t.strftime("%Y-%m-%dT%H:%MZ"),
            "obs_status": "ok", "obs_vis_m": obs, "vis_risk": a, "risk": b}


def nights(n, per_night, make):
    return [make(night * 24 + h, night) for night in range(n) for h in range(per_night)]


SPECS = [("vis_risk", 45, 1000), ("risk", 45, 1000)]


class NightTest(unittest.TestCase):
    def test_noon_to_noon_ist(self):
        # 06:29 UTC = 11:59 IST on 1 Jan, which belongs to the night that began on the evening of 31 Dec
        self.assertEqual(rs.night_of("2026-01-01T06:29Z"), "2025-12-31")
        self.assertEqual(rs.night_of("2026-01-01T06:31Z"), "2026-01-01")
        self.assertEqual(rs.night_of("2026-01-01T06:29Z"), rs.night_of("2025-12-31T20:00Z"))
        self.assertNotEqual(rs.night_of("2026-01-01T06:29Z"), rs.night_of("2026-01-01T06:31Z"))  # 12:01 IST starts a new night

    def test_a_fog_night_stays_in_one_cluster(self):
        # 22:00 IST to 09:00 IST next morning
        hours = [(dt.datetime(2026, 1, 1, 16, 30) + dt.timedelta(hours=h)).strftime("%Y-%m-%dT%H:%MZ") for h in range(12)]
        self.assertEqual(len({rs.night_of(h) for h in hours}), 1)


class TallyTest(unittest.TestCase):
    def test_counts_per_spec(self):
        ps = [pair(0, 500, 50, 50), pair(1, 500, 10, 50), pair(2, 5000, 10, 60), pair(3, 5000, 10, 10)]
        self.assertEqual(rs.tally(ps, SPECS), [1, 0, 1, 2, 2, 1, 0, 1])

    def test_rates_by_hand(self):
        r = rs.rates([3, 1, 2, 4])
        self.assertEqual((r["recall"], r["precision"], r["fpr"]), (0.6, 0.75, 0.2))
        self.assertAlmostEqual(r["f1"], 6 / 9)
        self.assertIsNone(rs.rates([0, 0, 0, 5])["recall"])


class BootstrapTest(unittest.TestCase):
    def setUp(self):
        # 40 nights; B catches the fog A misses on even nights only
        def make(h, night):
            return pair(h, 300 if h % 24 < 6 else 5000, 60 if night % 2 else 10, 60 if h % 24 < 6 else 10)
        self.pairs = nights(40, 8, make)

    def test_reproducible_with_the_same_seed(self):
        a = rs.block_bootstrap(self.pairs, SPECS, rs.paired_statistic, replicates=200, seed=5)
        b = rs.block_bootstrap(self.pairs, SPECS, rs.paired_statistic, replicates=200, seed=5)
        self.assertEqual(a, b)
        c = rs.block_bootstrap(self.pairs, SPECS, rs.paired_statistic, replicates=200, seed=6)
        self.assertNotEqual(a["diff_recall"]["ci95"], c["diff_recall"]["ci95"])

    def test_estimate_is_the_real_value_and_inside_the_interval(self):
        r = rs.block_bootstrap(self.pairs, SPECS, rs.paired_statistic, replicates=300)
        self.assertEqual(r["B_recall"]["estimate"], 1.0)
        self.assertEqual(r["A_recall"]["estimate"], 0.5)
        lo, hi = r["diff_recall"]["ci95"]
        self.assertLessEqual(lo, 0.5)
        self.assertGreaterEqual(hi, 0.5)

    def test_perfectly_consistent_difference_has_zero_width(self):
        ps = nights(20, 6, lambda h, n: pair(h, 300, 10, 60))
        r = rs.block_bootstrap(ps, SPECS, rs.paired_statistic, replicates=100)
        self.assertEqual(r["diff_recall"]["ci95"], [1.0, 1.0])

    def test_clustering_widens_intervals_for_correlated_hours(self):
        # whole nights are all-hit or all-miss: hours carry no independent information within a night
        ps = nights(30, 10, lambda h, n: pair(h, 300, 10, 60 if n % 3 else 10))
        clustered = rs.block_bootstrap(ps, SPECS, rs.paired_statistic, replicates=400)["B_recall"]["se"]
        p = 20 / 30
        iid = (p * (1 - p) / 300) ** 0.5
        self.assertGreater(clustered, 2 * iid)
        self.assertGreater(rs.design_effect(clustered, p, 300), 4)

    def test_stratified_by_station(self):
        ps = nights(10, 4, lambda h, n: pair(h, 300, 10, 60, "VIDP")) + nights(10, 4, lambda h, n: pair(h, 300, 10, 10, "VILK"))
        r = rs.block_bootstrap(ps, SPECS, rs.paired_statistic, replicates=200)
        # each replicate keeps 10 nights per station, so B's recall is always exactly 0.5
        self.assertEqual(r["B_recall"]["ci95"], [0.5, 0.5])

    def test_blocks_of_nights(self):
        r = rs.block_bootstrap(self.pairs, SPECS, rs.paired_statistic, replicates=100, block_nights=7)
        self.assertEqual(r["B_recall"]["replicates"], 100)

    def test_undefined_values_are_skipped(self):
        ps = nights(5, 4, lambda h, n: pair(h, 5000, 10, 10))   # no fog at all: recall undefined
        r = rs.block_bootstrap(ps, SPECS, rs.paired_statistic, replicates=50)
        self.assertIsNone(r["B_recall"]["estimate"])
        self.assertIsNone(r["B_recall"]["ci95"])


class EventTest(unittest.TestCase):
    def test_runs_and_gaps(self):
        obs = [300, 300, 5000, 300, 5000, 5000, 5000, 5000, 300, 150]
        ps = [pair(i, v, 0, 0) for i, v in enumerate(obs)]
        ev = rs.events(ps, 1000, max_gap_h=2)
        self.assertEqual([e["hours"] for e in ev], [3, 2])      # a 1 h lift is merged; a 4 h one is not
        self.assertEqual(len(rs.events(ps, 1000, max_gap_h=0)), 3)
        self.assertEqual(len(rs.events(ps, 200)), 1)

    def test_stations_are_separate(self):
        ps = [pair(0, 300, 0, 0, "VIDP"), pair(0, 300, 0, 0, "VILK")]
        self.assertEqual(len(rs.events(ps, 1000)), 2)


class AutocorrelationTest(unittest.TestCase):
    def test_persistent_vs_alternating(self):
        persistent = [pair(i, 300 if (i // 10) % 2 else 5000, 0, 0) for i in range(100)]
        alternating = [pair(i, 300 if i % 2 else 5000, 0, 0) for i in range(100)]
        fog = lambda p: p["obs_vis_m"] < 1000  # noqa: E731
        self.assertGreater(rs.lag1_autocorrelation(persistent, fog), 0.7)
        self.assertLess(rs.lag1_autocorrelation(alternating, fog), -0.9)

    def test_gaps_are_not_treated_as_consecutive(self):
        ps = [pair(0, 300, 0, 0), pair(5, 5000, 0, 0), pair(10, 300, 0, 0)]
        self.assertIsNone(rs.lag1_autocorrelation(ps, lambda p: p["obs_vis_m"] < 1000))


if __name__ == "__main__":
    unittest.main()
