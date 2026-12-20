"""METAR parsing, quality flags, deduplication, matching to forecast hours, and source failures.

TEST FIXTURES: the METAR strings below are copied from real VIDP/VILK reports (IEM archive,
22-23 Dec 2025) or written to exercise one rule. They are never used for any reported metric."""
import datetime as dt
import json
import unittest
from unittest import mock

import fakes  # noqa: F401 - puts src/ on the path

from kabniklein import observations as obs
from kabniklein.errors import ServiceUnavailable

UTC = dt.timezone.utc
T0 = dt.datetime(2025, 12, 23, 2, 0, tzinfo=UTC)


def rec(raw, when=T0, station="VIDP", **kw):
    return obs.make_record(station, when, raw, "test-fixture", "2025-12-23T03:00:00Z", **kw)


class ParseMetarTest(unittest.TestCase):
    def test_real_dense_fog_report(self):
        p = obs.parse_metar("VIDP 230200Z 25003KT 0050 R28/0150 R27/0300 FG VV/// 10/10 Q1016 NOSIG")
        self.assertEqual(p["station"], "VIDP")
        self.assertEqual((p["day"], p["hour"], p["minute"]), (23, 2, 0))
        self.assertEqual(p["visibility_m"], 50)          # metres from the report, not IEM's rounded miles
        self.assertEqual(p["visibility_from"], "metar_m")
        self.assertEqual(p["wx"], ["FG"])
        self.assertEqual((p["temperature_c"], p["dew_point_c"]), (10, 10))
        self.assertEqual(p["wind_kmh"], 5.6)              # 3 kt

    def test_9999_and_cavok_mean_ten_km_or_more(self):
        for raw in ("VILK 230300Z 00000KT 9999 NSC 15/05 Q1015", "VILK 230300Z 00000KT CAVOK 15/05 Q1015"):
            p = obs.parse_metar(raw)
            self.assertEqual(p["visibility_m"], 10000)
            self.assertTrue(p["visibility_ge"])

    def test_statute_miles(self):
        self.assertEqual(obs.parse_metar("KXYZ 010000Z 10010KT 1 1/2SM BR 05/04 A2992")["visibility_m"], 2414)
        self.assertEqual(obs.parse_metar("KXYZ 010000Z 10010KT M1/4SM FG 05/05 A2992")["visibility_m"], 402)
        p = obs.parse_metar("KXYZ 010000Z 10010KT P6SM SKC 05/01 A2992")
        self.assertEqual(p["visibility_m"], 9656)
        self.assertTrue(p["visibility_ge"])

    def test_trend_group_is_not_read_as_the_observation(self):
        p = obs.parse_metar("VIDP 230230Z 24003KT 0800 FG 10/10 Q1017 BECMG 2000 BR")
        self.assertEqual(p["visibility_m"], 800)
        self.assertEqual(p["wx"], ["FG"])

    def test_ndv_negative_temperatures_and_mps_wind(self):
        p = obs.parse_metar("SPECI COR VILK 230115Z 03002MPS 4000NDV HZ M01/M03 Q1020")
        self.assertEqual(p["type"], "SPECI")
        self.assertTrue(p["corrected"])
        self.assertEqual(p["visibility_m"], 4000)
        self.assertEqual((p["temperature_c"], p["dew_point_c"]), (-1, -3))
        self.assertEqual(p["wind_kmh"], 7.2)

    def test_missing_and_garbage_reports(self):
        for raw in ("", "   ", "VIDP 230200Z 00000KT NSC 10/09 Q1016", "not a metar at all"):
            p = obs.parse_metar(raw)
            self.assertIsNone(p["visibility_m"], raw)


class RecordTest(unittest.TestCase):
    def test_valid_record_is_usable(self):
        r = rec("VIDP 230200Z 25003KT 0050 FG VV/// 10/10 Q1016")
        self.assertTrue(r["usable"])
        self.assertEqual(r["qc"], [])
        self.assertEqual(r["obs_time"], "2025-12-23T02:00Z")

    def test_missing_visibility_is_flagged_and_never_filled_in(self):
        r = rec("VIDP 230200Z 00000KT NSC 10/09 Q1016")
        self.assertIsNone(r["visibility_m"])
        self.assertIn("no_visibility", r["qc"])
        self.assertFalse(r["usable"])

    def test_report_time_disagreeing_with_source_time(self):
        r = rec("VIDP 230230Z 25003KT 0050 FG 10/10 Q1016")  # body says 02:30, source said 02:00
        self.assertIn("time_mismatch", r["qc"])
        self.assertFalse(r["usable"])

    def test_report_from_another_station_is_rejected(self):
        r = rec("VILK 230200Z 25003KT 0050 FG 10/10 Q1016", station="VIDP")
        self.assertIn("unparseable", r["qc"])
        self.assertFalse(r["usable"])

    def test_inconsistencies_are_flagged_but_kept(self):
        r = rec("VIDP 230200Z 25003KT 3000 FG 10/12 Q1016")
        self.assertIn("fog_reported_with_vis_ge_1km", r["qc"])
        self.assertIn("dew_point_above_temperature", r["qc"])
        self.assertTrue(r["usable"])
        r = rec("VIDP 230200Z 25003KT 0400 NSC 10/09 Q1016")
        self.assertIn("low_vis_without_obscuration_code", r["qc"])
        r = rec("VIDP 230200Z 25003KT 0050 FG 10/10 Q1016", source_vis_m=3000)
        self.assertIn("source_visibility_disagrees", r["qc"])

    def test_delayed_report_keeps_its_receipt_time(self):
        r = rec("VIDP 230200Z 25003KT 0050 FG 10/10 Q1016", receipt_time="2025-12-23T04:40:00.000Z")
        self.assertEqual(r["receipt_time"], "2025-12-23T04:40:00.000Z")
        self.assertEqual(r["obs_time"], "2025-12-23T02:00Z")  # matched on observation time, not receipt


class MergeTest(unittest.TestCase):
    def test_duplicates_collapse_and_merge_is_idempotent(self):
        a = rec("VIDP 230200Z 25003KT 0050 FG 10/10 Q1016")
        merged, changed = obs.merge([], [a, dict(a)])
        self.assertEqual(len(merged), 1)
        self.assertTrue(changed)
        again, changed = obs.merge(merged, [dict(a)])
        self.assertEqual(again, merged)
        self.assertFalse(changed)

    def test_correction_replaces_original(self):
        a = rec("VIDP 230200Z 25003KT 0050 FG 10/10 Q1016")
        cor = rec("VIDP COR 230200Z 25003KT 0100 FG 10/10 Q1016")
        merged, _ = obs.merge([a], [cor])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["visibility_m"], 100)
        merged, changed = obs.merge(merged, [a])  # the original arriving again does not undo it
        self.assertEqual(merged[0]["visibility_m"], 100)
        self.assertFalse(changed)

    def test_speci_and_metar_at_same_minute_are_both_kept(self):
        a = rec("VIDP 230200Z 25003KT 0050 FG 10/10 Q1016")
        b = rec("SPECI VIDP 230200Z 25003KT 0050 FG 10/10 Q1016")
        self.assertEqual(len(obs.merge([], [a, b])[0]), 2)


class MatchTest(unittest.TestCase):
    def setUp(self):
        self.reports = [
            rec("VIDP 230130Z 25003KT 0800 FG 10/10 Q1016", T0 - dt.timedelta(minutes=30)),
            rec("VIDP 230150Z 25003KT 0600 FG 10/10 Q1016", T0 - dt.timedelta(minutes=10)),
            rec("SPECI VIDP 230210Z 25003KT 0100 FG 10/10 Q1016", T0 + dt.timedelta(minutes=10)),
        ]

    def test_closest_report_within_20_minutes(self):
        self.assertEqual(obs.match_hour(self.reports, T0)["visibility_m"], 600)

    def test_routine_metar_preferred_at_equal_distance(self):
        self.assertEqual(obs.match_hour(self.reports, T0)["type"], "METAR")

    def test_nothing_within_20_minutes_is_missing_not_clear(self):
        self.assertIsNone(obs.match_hour(self.reports, T0 + dt.timedelta(hours=2)))

    def test_unusable_reports_are_skipped(self):
        bad = rec("VIDP 230200Z 00000KT NSC 10/09 Q1016")
        self.assertIsNone(obs.match_hour([bad], T0))


IEM_CSV = """station,valid,metar,vsby
VIDP,2025-12-23 02:00,VIDP 230200Z 25003KT 0050 R28/0150 FG VV/// 10/10 Q1016 NOSIG,0.03
VILK,2025-12-23 02:00,VILK 230200Z 00000KT 0100 FG VV/// 11/11 Q1017 NOSIG,0.06
VIDP,not-a-time,VIDP 230200Z 25003KT 0050 FG 10/10 Q1016,0.03
VIDP,2025-12-23 02:30,M,M
"""


class SourceTest(unittest.TestCase):
    def test_iem_csv(self):
        records = obs.parse_iem_csv(IEM_CSV, "2025-12-23T03:00:00Z")
        self.assertEqual([(r["station"], r["visibility_m"]) for r in records], [("VIDP", 50), ("VILK", 100)])
        self.assertTrue(all(r["source"] == "iem" for r in records))

    def test_iem_unexpected_format(self):
        with self.assertRaises(ServiceUnavailable):
            obs.parse_iem_csv("<html>error</html>", "x")

    def test_aviationweather_json(self):
        items = [{"icaoId": "VIDP", "reportTime": "2025-12-23T02:00:00.000Z", "receiptTime": "2025-12-23T02:04:11.000Z",
                  "rawOb": "VIDP 230200Z 25003KT 0050 FG 10/10 Q1016", "visib": 0.03},
                 {"icaoId": "VIDP", "rawOb": "missing its time"}]
        records = obs.parse_awc_json(json.dumps(items), "2025-12-23T03:00:00Z")
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["receipt_time"], "2025-12-23T02:04:11.000Z")
        for bad in ("not json", '{"error": "x"}'):
            with self.assertRaises(ServiceUnavailable):
                obs.parse_awc_json(bad, "x")

    def test_falls_back_to_aviationweather_when_iem_fails(self):
        awc = json.dumps([{"icaoId": "VIDP", "reportTime": "2025-12-23T02:00:00.000Z",
                           "rawOb": "VIDP 230200Z 25003KT 0050 FG 10/10 Q1016"}])

        def fake(url, timeout=25, attempts=2):
            if "mesonet" in url:
                raise ServiceUnavailable("IEM down")
            return awc
        with mock.patch.object(obs, "_http", fake):
            records, source = obs.fetch_recent(["VIDP"], now=T0 + dt.timedelta(hours=1))
        self.assertEqual(source, "aviationweather.gov")
        self.assertEqual(records[0]["visibility_m"], 50)

    def test_both_sources_failing_raises(self):
        def down(url, timeout=25, attempts=2):
            raise ServiceUnavailable("down")
        with mock.patch.object(obs, "_http", down):
            with self.assertRaises(ServiceUnavailable):
                obs.fetch_recent(["VIDP"], now=T0)

    def test_iem_window_is_filtered_to_the_request(self):
        with mock.patch.object(obs, "_http", lambda url, timeout=25, attempts=2: IEM_CSV):
            records = obs.fetch_iem(["VIDP", "VILK"], T0 + dt.timedelta(minutes=1), T0 + dt.timedelta(hours=1))
        self.assertEqual(records, [])


if __name__ == "__main__":
    unittest.main()
