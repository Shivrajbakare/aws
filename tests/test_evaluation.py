"""Verification metrics, checked against hand-calculated values.

TEST FIXTURES ONLY: every pair here is synthetic, labelled source='test-fixture', and never
used for any reported metric."""
import math
import unittest

import fakes  # noqa: F401 - puts src/ on the path

from kabniklein import evaluation as ev
from kabniklein import model


def pair(obs_m, risk, vis_risk=None, fc_m=None, hour=0, station="VIDP", lead=None, retrieved="R", day=1, ist_hour=None, status="ok", wx=None):
    p = {"source": "test-fixture", "station": station, "valid_utc": f"2026-01-{day:02d}T{hour:02d}:30Z",
         "ist_hour": ist_hour if ist_hour is not None else (hour + 6) % 24, "retrieved_at": retrieved, "lead_h": lead,
         "model_version": "test", "fc_vis_m": fc_m, "risk": risk, "vis_risk": risk if vis_risk is None else vis_risk,
         "physics_risk": None, "uncertain": False, "obs_status": status}
    if status == "ok":
        p.update(obs_vis_m=obs_m, obs_vis_ge=obs_m >= 10000, obs_wx=wx or [], obs_raw="TEST", obs_qc=[])
    return p


def many(spec):
    """spec: list of (obs_m, risk) -> pairs on distinct hours."""
    return [pair(o, r, hour=i % 24, day=1 + i // 24) for i, (o, r) in enumerate(spec)]


class ConfusionTest(unittest.TestCase):
    def test_hand_calculated_table(self):
        c = ev.confusion(tp=3, fp=1, fn=2, tn=4)
        self.assertEqual(c["precision"]["value"], 0.75)
        self.assertEqual(c["recall"]["value"], 0.6)
        self.assertEqual(c["f1"], round(2 * 3 / (2 * 3 + 1 + 2), 3))      # 0.667
        self.assertEqual(c["accuracy"]["value"], 0.7)
        self.assertEqual(c["specificity"]["value"], 0.8)
        self.assertEqual(c["false_alarm_rate"]["value"], 0.2)
        self.assertEqual(c["miss_rate"]["value"], 0.4)
        self.assertEqual(c["false_alarm_ratio"]["value"], 0.25)
        self.assertEqual(c["csi"]["value"], 0.5)
        self.assertEqual(c["recall"]["ci95"], [0.231, 0.882])            # Wilson, 3 of 5
        self.assertTrue(c["small_sample"])

    def test_wilson_edges(self):
        self.assertIsNone(ev.wilson(0, 0))
        lo, hi = ev.wilson(0, 10)
        self.assertEqual(lo, 0.0)
        self.assertAlmostEqual(hi, 0.278, places=3)
        self.assertEqual(ev.wilson(10, 10)[1], 1.0)

    def test_perfect(self):
        t = ev.table(many([(100, 90)] * 5 + [(9000, 0)] * 5), "B", "fog")
        self.assertEqual((t["tp"], t["fp"], t["fn"], t["tn"]), (5, 0, 0, 5))
        self.assertEqual((t["recall"]["value"], t["precision"]["value"], t["f1"]), (1.0, 1.0, 1.0))

    def test_all_wrong(self):
        t = ev.table(many([(100, 0)] * 5 + [(9000, 90)] * 5), "B", "fog")
        self.assertEqual((t["tp"], t["fp"], t["fn"], t["tn"]), (0, 5, 5, 0))
        self.assertEqual((t["recall"]["value"], t["precision"]["value"], t["f1"]), (0.0, 0.0, 0.0))

    def test_false_positive_and_false_negative(self):
        self.assertEqual(ev.table(many([(5000, 50)]), "B", "fog")["fp"], 1)
        self.assertEqual(ev.table(many([(500, 20)]), "B", "fog")["fn"], 1)

    def test_all_clear_has_no_recall(self):
        t = ev.table(many([(9000, 0)] * 30), "B", "fog")
        self.assertEqual(t["events"], 0)
        self.assertIsNone(t["recall"]["value"])
        self.assertIsNone(t["precision"]["value"])
        self.assertTrue(t["small_sample"])

    def test_dense_is_scored_separately(self):
        ps = many([(150, 75), (150, 50), (500, 75), (500, 50)])
        dense, fog = ev.table(ps, "B", "dense"), ev.table(ps, "B", "fog")
        self.assertEqual((dense["tp"], dense["fn"], dense["fp"], dense["tn"]), (1, 1, 1, 1))
        self.assertEqual((fog["tp"], fog["fn"]), (4, 0))

    def test_thresholds_match_the_app_bands(self):
        self.assertEqual(ev.EVENTS["dense"]["risk_at_least"], model.BANDS[0][0])
        self.assertEqual(ev.EVENTS["fog"]["risk_at_least"], model.BANDS[1][0])
        self.assertEqual(ev.obs_class(199), "dense")
        self.assertEqual(ev.obs_class(200), "fog")
        self.assertEqual(ev.obs_class(1000), "poor")
        self.assertEqual(ev.obs_class(2000), "clear")


class VisibilityErrorTest(unittest.TestCase):
    def test_hand_calculated_errors_with_10km_cap(self):
        ps = [pair(500, 10, fc_m=1000), pair(10000, 0, fc_m=20000, hour=1)]
        v = ev.visibility_errors(ps)
        self.assertEqual(v["mae_m"], 250)                        # |500| and |0| (20 km capped to 10)
        self.assertEqual(v["rmse_m"], round(math.sqrt((500 ** 2 + 0) / 2)))
        self.assertEqual(v["bias_m"], 250)
        self.assertEqual(v["within_factor_2"]["value"], 1.0)     # 1000/500 is exactly 2

    def test_never_derived_from_the_risk_score(self):
        v = ev.visibility_errors([pair(500, 90, fc_m=None)])
        self.assertEqual(v, {"n": 0})


class CompareTest(unittest.TestCase):
    def test_discordant_counts_and_exact_mcnemar(self):
        # 10 fog hours B caught and A missed; 3 clear hours B flagged and A did not
        ps = [pair(500, 60, vis_risk=10, hour=i) for i in range(10)] + [pair(9000, 60, vis_risk=10, hour=i, day=2) for i in range(3)]
        c = ev.compare(ps, "fog")
        self.assertEqual((c["detection"]["b_only"], c["detection"]["a_only"]), (10, 0))
        self.assertAlmostEqual(c["detection"]["mcnemar_p"], round(2 / 2 ** 10, 4))   # 0.002
        self.assertEqual(c["detection"]["verdict"], "b_more")
        self.assertEqual(c["false_alarms"]["b_only"], 3)
        self.assertEqual(c["false_alarms"]["verdict"], "too_few_disagreements")

    def test_no_difference_when_models_agree(self):
        c = ev.compare(many([(500, 60)] * 20), "fog")
        self.assertEqual(c["detection"]["disagreements"], 0)
        self.assertEqual(c["detection"]["verdict"], "too_few_disagreements")

    def test_balanced_disagreements_are_not_a_win(self):
        ps = [pair(500, 60, vis_risk=10, hour=i) for i in range(10)] + [pair(500, 10, vis_risk=60, hour=i, day=2) for i in range(10)]
        self.assertEqual(ev.compare(ps, "fog")["detection"]["verdict"], "no_clear_difference")


class EvaluateTest(unittest.TestCase):
    def test_no_records(self):
        r = ev.evaluate([])
        self.assertEqual(r["status"], "insufficient")
        self.assertEqual(r["message"], "Not enough validated observations yet.")
        self.assertNotIn("models", r)

    def test_too_few_scored_hours_gives_no_headline(self):
        r = ev.evaluate(many([(100, 90)] * (ev.MIN_PAIRS - 1)))
        self.assertEqual(r["status"], "insufficient")
        self.assertEqual(r["coverage"]["scored"], ev.MIN_PAIRS - 1)

    def test_missing_observations_are_never_scored_as_correct(self):
        ps = many([(9000, 0)] * 30)
        ps += [pair(None, 0, hour=h, day=10, status="missing") for h in range(10)]
        r = ev.evaluate(ps)
        self.assertEqual(r["coverage"]["no_observation"], 10)
        self.assertEqual(r["coverage"]["scored"], 30)
        self.assertEqual(r["models"]["B"]["fog"]["tn"], 30)

    def test_imbalanced_accuracy_is_not_skill(self):
        r = ev.evaluate(many([(9000, 0)] * 95 + [(100, 0)] * 5))
        fog = r["models"]["B"]["fog"]
        self.assertEqual(fog["accuracy"]["value"], 0.95)
        self.assertEqual(fog["recall"]["value"], 0.0)

    def test_duplicates_count_once(self):
        ps = many([(100, 90)] * 30)
        r = ev.evaluate(ps + [dict(p) for p in ps])
        self.assertEqual(r["coverage"]["scored"], 30)

    def test_headline_uses_latest_forecast_at_least_an_hour_ahead(self):
        hour = [pair(100, 90, lead=0.5, retrieved="r0"), pair(100, 10, lead=2.0, retrieved="r1"),
                pair(100, 90, lead=6.0, retrieved="r2")]
        chosen = ev.select_headline(hour)
        self.assertEqual(len(chosen), 1)
        self.assertEqual(chosen[0]["retrieved_at"], "r1")

    def test_lead_time_buckets_only_where_data_exists(self):
        ps = []
        for i in range(30):
            ps += [pair(100, 90, lead=2, retrieved="a", hour=i % 24, day=1 + i // 24),
                   pair(100, 10, lead=8, retrieved="b", hour=i % 24, day=1 + i // 24)]
        r = ev.evaluate(ps)
        self.assertEqual([(b["from_h"], b["to_h"]) for b in r["lead_time"]], [(0, 3), (6, 12)])
        self.assertEqual(r["lead_time"][0]["models"]["B"]["fog"]["recall"]["value"], 1.0)
        self.assertEqual(r["lead_time"][1]["models"]["B"]["fog"]["recall"]["value"], 0.0)

    def test_backtest_pairs_without_lead_have_no_lead_section(self):
        self.assertEqual(ev.evaluate(many([(100, 90)] * 30))["lead_time"], [])

    def test_time_of_day_uses_ist_hour(self):
        ps = [pair(100, 90, hour=i, ist_hour=4) for i in range(24)] + [pair(9000, 0, hour=i, day=2, ist_hour=14) for i in range(24)]
        r = ev.evaluate(ps)
        buckets = {b["from_ist"]: b for b in r["time_of_day"]}
        self.assertEqual(buckets[3]["fog_hours"], 24)
        self.assertEqual(buckets[12]["fog_hours"], 0)
        self.assertEqual(buckets[0]["n"], 0)

    def test_per_station_and_failures(self):
        ps = [pair(100, 20, hour=i, station="VIDP") for i in range(15)] + [pair(9000, 80, hour=i, station="VILK") for i in range(15)]
        r = ev.evaluate(ps)
        self.assertEqual(set(r["stations"]), {"VIDP", "VILK"})
        self.assertEqual(r["stations"]["VIDP"]["models"]["B"]["dense"]["fn"], 15)
        self.assertEqual(r["failures"]["totals"], {"missed_dense": 15, "false_alarm_dense": 15})
        self.assertEqual(r["failures"]["items"][0]["kind"], "missed_dense")   # worst first

    def test_no_brier_score_for_a_risk_index(self):
        r = ev.evaluate(many([(100, 90)] * 30))
        self.assertFalse(r["brier"]["applicable"])
        self.assertNotIn("brier_score", r)

    def test_smoke_and_haze_are_told_apart_from_fog(self):
        ps = many([(9000, 0)] * 24) + [pair(600, 0, hour=1, day=5, wx=["FU"]), pair(600, 0, hour=2, day=5, wx=["FG"])]
        self.assertEqual(ev.evaluate(ps)["wx_under_1km"], {"smoke": 1, "fog": 1})


def nightly(n_nights, station="VIDP", foggy=lambda night: night % 2 == 0, b_catches=lambda night: True, a_catches=lambda night: False):
    """Fixture nights: 6 hours each from 22:00 IST; fog on some nights, caught by A and/or B."""
    out = []
    for night in range(n_nights):
        day, fog = 1 + night, foggy(night)
        for h in range(6):
            utc_hour = 16 + h   # 16:30Z = 22:00 IST
            stamp_day, stamp_hour = (day, utc_hour) if utc_hour < 24 else (day + 1, utc_hour - 24)
            p = pair(300 if fog else 5000, 60 if (fog and b_catches(night)) or (not fog and night % 3 == 0) else 10,
                     vis_risk=60 if fog and a_catches(night) else 10, station=station, ist_hour=(22 + h) % 24)
            p["valid_utc"] = f"2026-01-{stamp_day:02d}T{stamp_hour:02d}:30Z" if stamp_day <= 31 else f"2026-02-{stamp_day - 31:02d}T{stamp_hour:02d}:30Z"
            out.append(p)
    return out


class ClusteredUncertaintyTest(unittest.TestCase):
    """Regression tests for the headline intervals (STATISTICAL_AUDIT_REPORT.md)."""

    def test_estimates_equal_the_plain_table_and_intervals_contain_them(self):
        ps = nightly(30) + nightly(30, station="VILK")
        u = ev.clustered_uncertainty(ps, replicates=300)
        self.assertTrue(u["available"])
        self.assertEqual(u["block_nights"], 5)
        self.assertEqual(u["station_nights"], 60)
        for m in ("A", "B"):
            t = ev.table(ps, m, "fog")
            self.assertAlmostEqual(u[m]["fog"]["recall"]["estimate"], t["recall"]["value"], places=3)
            if t["precision"]["value"] is not None:
                self.assertAlmostEqual(u[m]["fog"]["precision"]["estimate"], t["precision"]["value"], places=3)
        d = u["difference"]["fog"]["recall"]
        self.assertEqual(d["estimate"], 1.0)
        self.assertEqual(d["verdict"], "b_higher")
        lo, hi = u["B"]["fog"]["precision"]["ci95"]
        self.assertLessEqual(lo, u["B"]["fog"]["precision"]["estimate"])
        self.assertGreaterEqual(hi, u["B"]["fog"]["precision"]["estimate"])

    def test_reproducible(self):
        ps = nightly(20) + nightly(20, station="VILK", b_catches=lambda n: n % 4 == 0)
        self.assertEqual(ev.clustered_uncertainty(ps, replicates=200), ev.clustered_uncertainty(ps, replicates=200))

    def test_wider_than_wilson_when_hours_are_clustered(self):
        # whole nights are caught or missed together: six hours per night carry one night of information
        caught = [c == "1" for c in "1101000111010011100010110100101100011101"]   # irregular, fixed
        ps = nightly(40, foggy=lambda n: True, b_catches=lambda n: caught[n])
        u = ev.clustered_uncertainty(ps, replicates=400)
        boot = u["B"]["fog"]["recall"]["ci95"]
        wilson = ev.table(ps, "B", "fog")["recall"]["ci95"]
        self.assertGreater(boot[1] - boot[0], 1.5 * (wilson[1] - wilson[0]))

    def test_too_few_nights_gives_no_interval(self):
        u = ev.clustered_uncertainty(nightly(5), replicates=50)
        self.assertFalse(u["available"])
        self.assertIn("too few", u["reason"])

    def test_unclear_when_the_interval_spans_zero(self):
        ps = nightly(30, b_catches=lambda n: n % 4 == 0, a_catches=lambda n: n % 4 == 2)
        u = ev.clustered_uncertainty(ps, replicates=300)
        self.assertEqual(u["difference"]["fog"]["recall"]["verdict"], "unclear")


class ComparisonExtrasTest(unittest.TestCase):
    def test_model_b_containing_model_a_is_detected(self):
        spec = [(300, 60)] * 3 + [(5000, 60)] * 2 + [(5000, 10)] * 20
        ps = [pair(o, r, vis_risk=10, hour=i % 24, day=1 + i // 24) for i, (o, r) in enumerate(spec)]
        for p in ps[:2]:
            p["vis_risk"] = 60
        o = ev.warning_overlap(ps, "fog")
        self.assertEqual(o, {"a_only_warnings": 0, "b_only_warnings": 3, "b_contains_a": True})
        ps[10]["vis_risk"] = 60
        self.assertFalse(ev.warning_overlap(ps, "fog")["b_contains_a"])

    def test_independent_events_bridge_short_lifts(self):
        obs = [300, 300, 5000, 300] + [5000] * 6 + [150, 150] + [5000] * 20
        ps = [pair(o, 0, hour=i % 24, day=1 + i // 24) for i, o in enumerate(obs)]
        e = ev.independent_events(ps)
        self.assertEqual((e["fog"]["events"], e["fog"]["hours"], e["fog"]["longest_event_hours"]), (2, 5, 3))   # hours = foggy hours; the bridged 1 h lift is not counted
        self.assertEqual(e["dense"]["events"], 1)
        self.assertTrue(e["fog"]["small_sample"])

    def test_sensitivity_at_the_current_threshold_matches_the_table(self):
        ps = many([(300, 80), (300, 50), (300, 20), (5000, 50), (5000, 30), (5000, 0)] * 5)
        s = ev.threshold_sensitivity(ps)
        self.assertEqual(s["fog"]["current"], 45)
        row = next(r for r in s["fog"]["models"]["B"]["rows"] if r["threshold"] == 45)
        t = ev.table(ps, "B", "fog")
        self.assertEqual((row["tp"], row["fp"]), (t["tp"], t["fp"]))
        self.assertEqual(row["recall"], t["recall"]["value"])
        self.assertEqual(s["fog"]["base_rate"], 0.5)
        self.assertEqual([r["threshold"] for r in s["fog"]["models"]["A"]["rows"]], list(range(5, 100, 5)))

    def test_ablation_needs_the_stored_inputs(self):
        ps = many([(300, 80)] * 30)
        self.assertFalse(ev.ablation(ps, ps)["available"])

    def test_ablation_full_variant_equals_production_model_b(self):
        ps = []
        for i in range(30):
            p = pair(300 if i % 3 == 0 else 5000, 0, hour=i % 24, day=1 + i // 24)
            p.update(fc_vis_m=[150, 3000, 20000][i % 3], temp_c=10.0, dew_c=[9.8, 7.0, 2.0][i % 3], wind_kmh=[2.0, 8.0, 20.0][i % 3])
            ps.append(p)
        stored = __import__("kabniklein.experiments", fromlist=["x"]).score_variant(ps, "B")
        for p, s in zip(ps, stored):
            p["risk"] = s
        out = ev.ablation(ps, ps)
        self.assertTrue(out["available"])
        b = next(v for v in out["variants"] if v["name"] == "B")
        t = ev.table(ps, "B", "fog")
        self.assertEqual((b["fog"]["tp"], b["fog"]["fp"], b["fog"]["fn"]), (t["tp"], t["fp"], t["fn"]))

    def test_evaluate_carries_the_new_blocks_and_keeps_counts_only_for_mcnemar(self):
        r = ev.evaluate(nightly(30) + nightly(30, station="VILK"))
        for key in ("uncertainty", "independent_events", "sensitivity", "ablation"):
            self.assertIn(key, r)
        self.assertIn("hourly_test_note", r["comparison"]["fog"])
        self.assertIn("b_contains_a", r["comparison"]["fog"])

    def test_insufficient_data_has_no_intervals(self):
        r = ev.evaluate(many([(100, 90)] * 5))
        self.assertEqual(r["status"], "insufficient")
        self.assertNotIn("uncertainty", r)


if __name__ == "__main__":
    unittest.main()
