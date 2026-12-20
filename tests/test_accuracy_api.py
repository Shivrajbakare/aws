"""GET /api/accuracy, GET /accuracy.js and the validation Lambda, with S3 and the network faked.

The 'live' archive used here is TEST FIXTURE data written into a fake bucket. The backtest and
replay tests read the real bundled datasets and only check structure and consistency."""
import base64
import datetime as dt
import gzip
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from fakes import ClientError, World, body, call

from kabniklein import accuracy, app, archive, model, observations
from kabniklein.errors import ServiceUnavailable

UTC = dt.timezone.utc


def fixture_pairs(n=30, missing=0, day="2025-12-20"):
    """One pair per hour from `day` 00:30 UTC; every second scored hour is fog (300 m)."""
    out = []
    base = dt.datetime.fromisoformat(day).replace(minute=30, tzinfo=UTC)
    for i in range(n + missing):
        valid = base + dt.timedelta(hours=i)
        stamp = valid.strftime("%Y-%m-%dT%H:%MZ")
        p = {"source": "live", "station": "VIDP", "valid_utc": stamp, "ist_hour": valid.astimezone(archive.IST).hour,
             "retrieved_at": archive.iso(valid - dt.timedelta(hours=3.5)), "lead_h": 3.5, "model_version": model.MODEL_VERSION,
             "fc_vis_m": 5000, "vis_risk": 10, "physics_risk": 60, "risk": 51, "uncertain": False,
             "obs_status": "missing" if i >= n else "ok"}
        if i < n:
            p.update(obs_vis_m=300 if i % 2 else 8000, obs_vis_ge=False, obs_wx=["FG"] if i % 2 else [],
                     obs_raw="TEST FIXTURE", obs_qc=[], obs_type="METAR", obs_time=stamp, obs_source="test-fixture")
        out.append(p)
    return out


class ValidationTest(unittest.TestCase):
    def test_bad_parameters_are_400(self):
        for params in ({"source": "nope"}, {"station": "KJFK"}, {"from": "2026-13-01"}, {"to": "yesterday"},
                       {"from": "2026-02-01", "to": "2026-01-01"}, {"from": "2024-01-01", "to": "2026-01-01"}):
            with World():
                r = call("/api/accuracy", **params)
            self.assertEqual(r["statusCode"], 400, params)
            self.assertIn("error", body(r))

    def test_parse_defaults(self):
        self.assertEqual(accuracy.parse_query({}), ("backtest", "all", None, None))
        self.assertEqual(accuracy.parse_query({"source": "LIVE", "station": "vilk"})[:2], ("live", "VILK"))


class BacktestTest(unittest.TestCase):
    def test_backtest_report(self):
        with World():
            r = call("/api/accuracy", source="backtest")
        self.assertEqual(r["statusCode"], 200)
        d = body(r)
        self.assertEqual(d["status"], "ok")
        self.assertIn("Retrospective backtest", d["label"])
        self.assertTrue(any("not day-ahead" in c or "Short lead" in c for c in d["caveats"]))
        self.assertEqual(d["coverage"]["model_versions"], [model.MODEL_VERSION])
        self.assertEqual(d["lead_time"], [])            # no fabricated lead times
        self.assertEqual(set(d["stations"]), {"VIDP", "VILK"})
        self.assertNotIn("test-fixture", json.dumps(d))  # fixtures never leak into reported data
        s = d["stations"]
        self.assertEqual(s["VIDP"]["n"] + s["VILK"]["n"], d["coverage"]["scored"])

    def test_station_and_date_filters(self):
        with World():
            one = body(call("/api/accuracy", source="backtest", station="VILK", **{"from": "2025-12-01", "to": "2025-12-31"}))
        self.assertEqual(one["coverage"]["stations"], ["VILK"])
        self.assertLessEqual(one["coverage"]["station_hours"], 31 * 24)
        self.assertGreaterEqual(one["period"][0], "2025-11-30T18:30Z")
        self.assertLessEqual(one["period"][1], "2025-12-31T18:29Z")

    def test_period_with_no_data_says_so(self):
        with World():
            d = body(call("/api/accuracy", source="backtest", **{"from": "2024-01-01", "to": "2024-01-31"}))
        self.assertEqual(d["status"], "insufficient")
        self.assertEqual(d["message"], "Not enough validated observations yet.")

    def test_large_range_and_gzip(self):
        with World():
            r = app.api_handler({"routeKey": "GET /api/accuracy", "headers": {"accept-encoding": "gzip"},
                                 "queryStringParameters": {"source": "backtest", "from": "2025-11-15", "to": "2026-12-17"}}, None)
        self.assertEqual(r["statusCode"], 200)
        self.assertEqual(r["headers"]["Content-Encoding"], "gzip")
        d = json.loads(gzip.decompress(base64.b64decode(r["body"])))
        self.assertEqual(d["status"], "ok")

    def test_bundled_backtest_is_consistent(self):
        doc = accuracy.backtest_doc()
        keys = {(p["station"], p["valid_utc"]) for p in doc["pairs"]}
        self.assertEqual(len(keys), len(doc["pairs"]))   # one pair per station-hour
        for p in doc["pairs"][:500]:
            if p["obs_status"] == "ok":
                self.assertLessEqual(abs(dt.datetime.fromisoformat(p["obs_time"][:-1]) - dt.datetime.fromisoformat(p["valid_utc"][:-1])),
                                     dt.timedelta(minutes=20))
            self.assertIsNone(p["lead_h"])

    def test_backtest_statistics_match_the_audit(self):
        """Regression: the dashboard's intervals and comparison on the bundled backtest are the ones
        STATISTICAL_AUDIT_REPORT.md reports (night-block bootstrap, 5-night blocks, seed 2026)."""
        with World():
            d = body(call("/api/accuracy", source="backtest"))
        u = d["uncertainty"]
        self.assertTrue(u["available"])
        self.assertEqual((u["block_nights"], u["station_nights"]), (5, 310))
        self.assertEqual(u["B"]["fog"]["recall"]["estimate"], 0.784)
        self.assertEqual(u["B"]["fog"]["precision"]["estimate"], 0.369)
        self.assertEqual(u["difference"]["fog"]["recall"]["verdict"], "b_higher")
        self.assertEqual(u["difference"]["fog"]["precision"]["verdict"], "a_higher")
        self.assertEqual(u["difference"]["fog"]["f1"]["verdict"], "unclear")     # not robust: interval spans 0
        self.assertEqual(u["difference"]["dense"]["f1"]["verdict"], "a_higher")  # B worse on dense-fog F1
        lo, hi = u["B"]["fog"]["recall"]["ci95"]
        wilson = d["models"]["B"]["fog"]["recall"]["ci95"]
        self.assertGreater(hi - lo, wilson[1] - wilson[0])                       # clustered is wider than i.i.d.
        c = d["comparison"]["fog"]
        self.assertEqual((c["a_only_warnings"], c["b_only_warnings"], c["b_contains_a"]), (0, 1539, True))
        self.assertEqual((d["independent_events"]["fog"]["events"], d["independent_events"]["dense"]["events"]), (134, 43))
        self.assertTrue(d["ablation"]["available"])
        self.assertEqual({v["name"] for v in d["ablation"]["variants"]} >= {"A", "B", "B-persistence"}, True)
        s = d["sensitivity"]["fog"]["models"]
        self.assertEqual((s["A"]["average_precision"], s["B"]["average_precision"]), (0.442, 0.557))


class ReplayTest(unittest.TestCase):
    def test_replay_matches_the_existing_verification(self):
        with World():
            d = body(call("/api/accuracy", source="replay"))
            replay = body(call("/api/replay"))
        pooled = replay["verification"]["pooled"]["dense"]
        B = d["models"]["B"]["dense"]
        self.assertEqual((B["tp"], B["fn"], B["fp"]), (pooled["hits"], pooled["misses"], pooled["false_alarms"]))
        self.assertIn("hand-picked", d["label"])
        self.assertEqual(d["stations_meta"]["VIDP"]["forecast_point"], "road segment Noida")


class LiveTest(unittest.TestCase):
    def test_empty_archive_is_insufficient(self):
        with World(now=dt.datetime(2025, 12, 23, 12, 0)):
            d = body(call("/api/accuracy", source="live"))
        self.assertEqual(d["status"], "insufficient")
        self.assertEqual(d["coverage"]["scored"], 0)
        self.assertNotIn("models", d)

    def test_without_any_archive_it_is_offline(self):
        with World(bucket=None):
            d = body(call("/api/accuracy", source="live"))
        self.assertEqual(d["status"], "offline")

    def test_local_folder_archive_for_offline_mode(self):
        folder = tempfile.mkdtemp(prefix="kn-live-")
        try:
            with World(bucket=None, now=dt.datetime(2025, 12, 21, 12, 0)):
                archive.upsert_pairs(archive.LocalStore(folder), fixture_pairs())
                with mock.patch.dict(os.environ, {"VALIDATION_DIR": folder}):
                    d = body(call("/api/accuracy", source="live"))
            self.assertEqual(d["status"], "ok")
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def test_archived_pairs_are_scored_with_partial_data(self):
        with World(now=dt.datetime(2025, 12, 21, 12, 0)) as w:
            archive.upsert_pairs(archive.S3Store(w.s3, "test-bucket"), fixture_pairs(30, missing=5))
            d = body(call("/api/accuracy", source="live"))
        self.assertEqual(d["status"], "ok")
        self.assertEqual(d["coverage"]["scored"], 30)
        self.assertEqual(d["coverage"]["no_observation"], 5)
        self.assertEqual(d["models"]["B"]["fog"]["tp"], 15)
        self.assertEqual(d["models"]["A"]["fog"]["tp"], 0)
        self.assertEqual([b["from_h"] for b in d["lead_time"]], [3])

    def test_s3_failure_is_503(self):
        with World() as w:
            w.s3.fail = ClientError("InternalError")
            r = call("/api/accuracy", source="live")
        self.assertEqual(r["statusCode"], 503)
        self.assertIn("archive", body(r)["error"])


class ScriptRouteTest(unittest.TestCase):
    def test_dashboard_script_is_served(self):
        with World():
            r = call("/accuracy.js")
        self.assertEqual(r["statusCode"], 200)
        self.assertIn("javascript", r["headers"]["Content-Type"])


class ValidationHandlerTest(unittest.TestCase):
    def test_hourly_job_writes_to_the_bucket(self):
        csv_text = "station,valid,metar,vsby\nVIDP,2025-12-23 02:00,VIDP 230200Z 25003KT 0050 FG 10/10 Q1016,0.03\n"
        with World() as w, mock.patch.object(observations, "_http", lambda url, timeout=25, attempts=2: csv_text), \
                mock.patch.object(archive.dt, "datetime", wraps=dt.datetime) as fake_dt:
            fake_dt.now.return_value = dt.datetime(2025, 12, 23, 3, 10, tzinfo=UTC)
            result = app.validation_handler({}, None)
            keys = set(w.s3.objects)
        self.assertEqual(result["errors"], [])
        self.assertIn("validation/forecasts/2025/12/23/03.json", keys)
        self.assertIn("validation/observations/VIDP/2025-12.json", keys)
        self.assertIn("validation/status.json", keys)

    def test_without_storage_the_job_refuses_to_run(self):
        with World(bucket=None):
            with self.assertRaises(RuntimeError):
                app.validation_handler({}, None)

    def test_service_error_class(self):
        self.assertTrue(issubclass(archive.StorageError, ServiceUnavailable))


if __name__ == "__main__":
    unittest.main()
