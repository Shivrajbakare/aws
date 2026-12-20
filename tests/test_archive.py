"""The validation archive: immutable forecast snapshots, observation storage, pairing and the
scheduled job. TEST FIXTURES ONLY: the forecasts are synthetic and labelled 'test-fixture'."""
import datetime as dt
import json
import shutil
import tempfile
import unittest

from fakes import ClientError, FakeS3, hours_from

from kabniklein import archive, model, observations
from kabniklein.errors import ServiceUnavailable

UTC = dt.timezone.utc
IST = archive.IST
STATIONS = ["VIDP", "VILK"]


def series(start_ist, n=72, vis=20000, temp=18, dew=6, wind=12):
    """Open-Meteo-shaped hourly dict, IST wall-clock times like the live app requests."""
    stamps = hours_from(start_ist, n)
    def as_list(v):
        return v if isinstance(v, list) else [v] * n
    return {"time": stamps, "visibility": as_list(vis), "temperature_2m": as_list(temp),
            "dew_point_2m": as_list(dew), "wind_speed_10m": as_list(wind)}


def snapshot(retrieved, vis=20000):
    start = retrieved.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    return archive.make_snapshot([series(start, vis=vis), series(start, vis=vis)], STATIONS, retrieved)


def report(station, when, metres):
    raw = f"{station} {when:%d%H%M}Z 00000KT {metres:04d} {'FG' if metres < 1000 else 'NSC'} 10/09 Q1016"
    return observations.make_record(station, when, raw, "test-fixture", archive.iso(when))


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="kn-archive-")
        self.store = archive.LocalStore(self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class SnapshotTest(StoreCase):
    def test_only_future_hours_are_kept_with_lead_time(self):
        now = dt.datetime(2026, 12, 20, 10, 17, tzinfo=UTC)  # 15:47 IST
        snap = snapshot(now)
        rows = snap["stations"][0]["rows"]
        self.assertEqual(rows[0]["valid_utc"], "2026-12-20T10:30Z")   # 16:00 IST
        self.assertEqual(rows[0]["valid_ist"], "2026-12-20T16:00+05:30")
        self.assertAlmostEqual(rows[0]["lead_h"], 0.22, places=2)
        self.assertTrue(all(0 < r["lead_h"] <= archive.MAX_LEAD_H for r in rows))
        self.assertTrue(all(archive.parse_utc(r["valid_utc"]) > now for r in rows))

    def test_snapshot_records_provenance_and_both_models(self):
        snap = snapshot(dt.datetime(2026, 12, 20, 10, 0, tzinfo=UTC), vis=150)
        self.assertEqual(snap["model_version"], model.MODEL_VERSION)
        self.assertIsNone(snap["issue_time"])      # Open-Meteo doesn't say; never guessed
        self.assertIn("issue time is unknown", snap["issue_time_note"])
        self.assertEqual(snap["provider"], "open-meteo")
        row = snap["stations"][0]["rows"][0]
        for key in ("visibility_m", "temperature_c", "dew_point_c", "rh", "wind_kmh", "vis_risk", "physics_risk", "risk", "uncertain"):
            self.assertIn(key, row)
        self.assertEqual(row["vis_risk"], 100.0)
        self.assertEqual(row["rh"], archive.relative_humidity(18, 6))

    def test_no_personal_or_trip_data(self):
        text = json.dumps(snapshot(dt.datetime(2026, 12, 20, 10, 0, tzinfo=UTC)))
        for word in ("from", "to", "origin", "destination", "user", "gps", "route"):
            self.assertNotIn(f'"{word}"', text)
        self.assertEqual({b["station"] for b in json.loads(text)["stations"]}, set(STATIONS))

    def test_new_snapshot_written_and_duplicate_left_alone(self):
        t = dt.datetime(2026, 12, 20, 10, 5, tzinfo=UTC)
        key, written = archive.archive_snapshot(self.store, snapshot(t))
        self.assertTrue(written)
        self.assertEqual(key, "validation/forecasts/2026/12/20/10.json")
        before = self.store.get(key)
        key2, written2 = archive.archive_snapshot(self.store, snapshot(t + dt.timedelta(minutes=40), vis=100))
        self.assertEqual(key2, key)
        self.assertFalse(written2)
        self.assertEqual(self.store.get(key), before)  # immutable: a later forecast never overwrites

    def test_missing_forecast_fields_are_kept_as_missing(self):
        t = dt.datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
        start = dt.datetime(2026, 12, 20)
        s = series(start)
        s["visibility"] = [None] * 72
        snap = archive.make_snapshot([s, series(start)], STATIONS, t)
        row = snap["stations"][0]["rows"][0]
        self.assertIsNone(row["visibility_m"])
        self.assertIsNone(row["vis_risk"])
        self.assertTrue(row["uncertain"])

    def test_invalid_timestamps(self):
        for bad in ("2026-12-20T10:00", "2026-12-20T10:00+05:30Z", "yesterday", None, ""):
            with self.assertRaises(ValueError):
                archive.parse_utc(bad)


class ObservationStoreTest(StoreCase):
    def test_grouped_by_station_and_month_and_deduplicated(self):
        t = dt.datetime(2026, 11, 30, 23, 30, tzinfo=UTC)
        recs = [report("VIDP", t, 100), report("VIDP", t + dt.timedelta(minutes=30), 200),
                report("VILK", t, 5000), report("XXXX", t, 50)]
        self.assertEqual(archive.store_observations(self.store, recs), 3)  # VIDP Nov, VIDP Dec, VILK Nov
        self.assertEqual(archive.store_observations(self.store, recs), 0)  # idempotent
        self.assertEqual(len(archive.load_observations(self.store, "VIDP", ["2026-11", "2026-12"])), 2)
        self.assertIsNone(self.store.get("validation/observations/XXXX/2026-11.json"))


class PairingTest(StoreCase):
    def test_pairs_only_settled_hours_and_marks_missing(self):
        t = dt.datetime(2026, 12, 20, 0, 5, tzinfo=UTC)
        snap = snapshot(t)
        first = archive.parse_utc(snap["stations"][0]["rows"][0]["valid_utc"])
        reports = {"VIDP": [report("VIDP", first, 150)], "VILK": []}
        pairs = archive.pair_snapshot(snap, reports, settled_before=first + dt.timedelta(hours=1))
        self.assertEqual(len(pairs), 4)   # two settled hours x two stations
        vidp = [p for p in pairs if p["station"] == "VIDP"]
        self.assertEqual(vidp[0]["obs_status"], "ok")
        self.assertEqual(vidp[0]["obs_vis_m"], 150)
        self.assertEqual(vidp[1]["obs_status"], "missing")
        self.assertNotIn("obs_vis_m", vidp[1])     # missing is never filled with a value

    def test_forecast_retrieved_after_its_hour_is_never_paired(self):
        t = dt.datetime(2026, 12, 20, 0, 5, tzinfo=UTC)
        snap = snapshot(t)
        snap["retrieved_at"] = "2026-12-25T00:00:00Z"  # tampered: claims retrieval after every row
        self.assertEqual(archive.pair_snapshot(snap, {}, settled_before=t + dt.timedelta(days=3)), [])

    def test_same_valid_hour_from_different_retrievals_are_separate_pairs(self):
        t1 = dt.datetime(2026, 12, 20, 0, 5, tzinfo=UTC)
        t2 = t1 + dt.timedelta(hours=3)
        later = t1 + dt.timedelta(days=2)
        pairs = archive.pair_snapshot(snapshot(t1), {}, later) + archive.pair_snapshot(snapshot(t2), {}, later)
        hour = "2026-12-20T06:30Z"
        same = [p for p in pairs if p["valid_utc"] == hour and p["station"] == "VIDP"]
        self.assertEqual(len(same), 2)
        self.assertEqual(sorted(round(p["lead_h"]) for p in same), [3, 6])
        self.assertEqual(archive.upsert_pairs(self.store, pairs), len(pairs))
        self.assertEqual(archive.upsert_pairs(self.store, pairs), 0)   # no duplicates on rerun

    def test_delayed_observation_fills_a_missing_pair_but_never_the_reverse(self):
        t = dt.datetime(2026, 12, 20, 0, 5, tzinfo=UTC)
        snap = snapshot(t)
        first = archive.parse_utc(snap["stations"][0]["rows"][0]["valid_utc"])
        settled = first + dt.timedelta(minutes=1)
        archive.upsert_pairs(self.store, archive.pair_snapshot(snap, {}, settled))
        filled = archive.pair_snapshot(snap, {"VIDP": [report("VIDP", first, 300)]}, settled)
        self.assertEqual(archive.upsert_pairs(self.store, filled), 1)
        self.assertEqual(archive.upsert_pairs(self.store, archive.pair_snapshot(snap, {}, settled)), 0)
        stored = archive.load_pairs(self.store, ["2026-12"])
        self.assertEqual([p["obs_status"] for p in stored if p["station"] == "VIDP"], ["ok"])

    def test_months_between(self):
        self.assertEqual(archive.months_between(dt.date(2025, 11, 30), dt.date(2026, 2, 1)),
                         ["2025-11", "2025-12", "2026-01", "2026-02"])


class RunTest(StoreCase):
    def test_hourly_job_end_to_end(self):
        t0 = dt.datetime(2026, 12, 20, 0, 5, tzinfo=UTC)
        snap0 = snapshot(t0, vis=150)
        hours = [archive.parse_utc(r["valid_utc"]) for r in snap0["stations"][0]["rows"]]
        reports = [report(s, h, 120) for s in STATIONS for h in hours]

        r = archive.run(self.store, t0, fetch_forecast=lambda now: snapshot(now, vis=150), fetch_reports=lambda: reports)
        self.assertEqual(r["errors"], [])
        self.assertTrue(r["snapshot"]["written"])
        self.assertEqual(r["pairs_written"], 0)           # nothing has settled yet
        r = archive.run(self.store, t0 + dt.timedelta(hours=5), fetch_forecast=lambda now: snapshot(now, vis=150),
                        fetch_reports=lambda: reports)
        self.assertGreater(r["pairs_written"], 0)
        pairs = archive.load_pairs(self.store, ["2026-12"])
        settled = t0 + dt.timedelta(hours=5) - archive.SETTLE_AFTER
        self.assertTrue(all(archive.parse_utc(p["valid_utc"]) <= settled for p in pairs))
        self.assertTrue(all(p["obs_status"] == "ok" and p["obs_vis_m"] == 120 for p in pairs))
        state = archive.get_json(self.store, archive.STATE_KEY)
        self.assertEqual(len(state["pending"]), 2)
        later = t0 + dt.timedelta(hours=40)
        archive.run(self.store, later, fetch_forecast=lambda now: snapshot(now), fetch_reports=lambda: [])
        state = archive.get_json(self.store, archive.STATE_KEY)
        self.assertEqual(state["pending"], ["validation/forecasts/2026/12/21/16.json"])  # only the newest
        status = archive.get_json(self.store, archive.STATUS_KEY)
        self.assertEqual((status["runs"], status["snapshots"]), (3, 3))

    def test_steady_state_storage_requests_are_bounded_and_pairs_match_per_snapshot_pairing(self):
        class Counting(archive.LocalStore):
            def __init__(s, root):
                super().__init__(root)
                s.gets = s.puts = 0

            def get(s, key):
                s.gets += 1
                return super().get(key)

            def put(s, key, body, *a, **k):
                s.puts += 1
                return super().put(key, body, *a, **k)
        store = Counting(self.dir)
        t0 = dt.datetime(2026, 12, 29, 0, 20, tzinfo=UTC)   # the run crosses a month boundary
        per_run = []
        for h in range(42):
            now = t0 + dt.timedelta(hours=h)
            reports = [report(s, now - dt.timedelta(hours=k), 300 if k % 5 else 3000) for s in STATIONS for k in range(36)]
            g, p = store.gets, store.puts
            archive.run(store, now, fetch_forecast=lambda n: snapshot(n), fetch_reports=lambda: reports)
            per_run.append((store.gets - g, store.puts - p))
        steady = per_run[36:]
        self.assertEqual(len(archive.get_json(store, archive.STATE_KEY)["pending"]), 33)
        # 33 pending snapshots: one read each, plus observation and pair files read once per run
        self.assertTrue(all(g <= 33 + 12 for g, _ in steady), steady)
        self.assertTrue(all(p <= 8 for _, p in steady), steady)
        # the batched job writes exactly what pairing each settled snapshot on its own would write
        months = ["2026-12", "2027-01", "2027-02"]
        expected = {}
        pairs = archive.load_pairs(store, months)
        ids = [(p["station"], p["valid_utc"], p["retrieved_at"]) for p in pairs]
        self.assertEqual(len(ids), len(set(ids)))
        settled = t0 + dt.timedelta(hours=41) - archive.SETTLE_AFTER
        for snap_hour in (0, 10, 20):
            snap = archive.get_json(store, archive.snapshot_key(t0 + dt.timedelta(hours=snap_hour)))
            reps = {s: archive.load_observations(store, s, months) for s in STATIONS}
            for p in archive.pair_snapshot(snap, reps, settled):
                expected[(p["station"], p["valid_utc"], p["retrieved_at"])] = p
        stored = {i: p for i, p in zip(ids, pairs)}
        for k, p in expected.items():
            self.assertEqual(stored[k], p)

    def test_a_failing_source_is_recorded_and_the_rest_still_runs(self):
        t0 = dt.datetime(2026, 12, 20, 0, 5, tzinfo=UTC)

        def down(now):
            raise ServiceUnavailable("Open-Meteo down")
        r = archive.run(self.store, t0, fetch_forecast=down, fetch_reports=lambda: [report("VIDP", t0, 300)])
        self.assertEqual(r["errors"], ["forecast: Open-Meteo down"])
        self.assertEqual(r["observation_files_changed"], 1)

        def metar_down():
            raise ServiceUnavailable("IEM down")
        r = archive.run(self.store, t0, fetch_forecast=lambda now: snapshot(now), fetch_reports=metar_down)
        self.assertEqual(r["errors"], ["observations: IEM down"])
        self.assertTrue(r["snapshot"]["written"])


class S3StoreTest(unittest.TestCase):
    def test_missing_key_is_none_and_failures_raise(self):
        s3 = FakeS3()
        store = archive.S3Store(s3, "b")
        self.assertIsNone(store.get("validation/state.json"))
        store.put("k.json", b"{}")
        self.assertEqual(store.get("k.json"), b"{}")
        s3.fail = ClientError("AccessDenied")
        with self.assertRaises(archive.StorageError):
            store.get("k.json")
        with self.assertRaises(archive.StorageError):
            store.put("k.json", b"{}")

    def test_storage_failure_stops_the_job_with_a_service_error(self):
        s3 = FakeS3()
        s3.fail = ClientError("SlowDown")
        with self.assertRaises(ServiceUnavailable):
            archive.run(archive.S3Store(s3, "b"), dt.datetime(2026, 12, 20, tzinfo=UTC),
                        fetch_forecast=lambda now: snapshot(now), fetch_reports=lambda: [])

    def test_corrupt_file_is_an_error_not_silently_empty(self):
        s3 = FakeS3()
        s3.objects["validation/state.json"] = b"{not json"
        with self.assertRaises(archive.StorageError):
            archive.get_json(archive.S3Store(s3, "b"), "validation/state.json")


if __name__ == "__main__":
    unittest.main()
