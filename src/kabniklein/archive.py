"""The validation archive: forecasts saved when they were made, airport observations saved
when they arrive, and the two paired up once the forecast hour has passed.

Why an archive at all: Open-Meteo cannot tell us later what its forecast for a past hour said
a day ahead (its Previous Runs API has no visibility). The only honest way to measure day-ahead
accuracy is to keep each forecast at the moment we retrieve it, unchanged.

Layout (one bucket, all under validation/):
  validation/forecasts/YYYY/MM/DD/HH.json    one immutable snapshot per retrieval hour (UTC)
  validation/observations/STATION/YYYY-MM.json   METAR reports, deduplicated
  validation/pairs/YYYY-MM.json              forecast hour + matched observation, by valid month
  validation/state.json                      snapshots still waiting for their hours to pass
  validation/status.json                     what the last run did, for the dashboard

Only airport coordinates and weather go in here: no user, trip or GPS data."""
import datetime as dt
import json
import math
import os

from . import model, observations, stations, weather
from .errors import ServiceUnavailable

UTC = dt.timezone.utc
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
PREFIX = "validation/"
STATE_KEY = PREFIX + "state.json"
STATUS_KEY = PREFIX + "status.json"
SCHEMA = 1
MAX_LEAD_H = 30         # keep forecasts up to this far ahead (lead-time buckets stop at 24 h)
SETTLE_AFTER = dt.timedelta(hours=3)   # wait this long after a valid hour for delayed METARs
OBS_LOOKBACK_H = 36     # each run re-reads this much observation history (fills gaps)
ISSUE_TIME_NOTE = ("Open-Meteo does not report which model run produced a forecast, so the issue time is "
                   "unknown. Lead time is measured from when we retrieved it; the true lead is longer by "
                   "the model's data delay (typically a few hours).")


class StorageError(ServiceUnavailable):
    """The archive could not be read or written."""


def iso(moment):
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(text):
    """'2026-12-20T14:00Z' or '...:00Z' -> aware UTC datetime. ValueError on anything else."""
    if not isinstance(text, str) or not text.endswith("Z"):
        raise ValueError(f"Not a UTC timestamp: {text!r}")
    value = dt.datetime.fromisoformat(text[:-1])
    if value.tzinfo is not None:
        raise ValueError(f"Not a UTC timestamp: {text!r}")
    return value.replace(tzinfo=UTC)


# ---------------------------------------------------------------- storage


class LocalStore:
    """A folder on disk with the same keys as the bucket: offline mode and tests."""

    def __init__(self, root):
        self.root = root

    def _path(self, key):
        if ".." in key.split("/"):
            raise ValueError("Bad key")
        return os.path.join(self.root, *key.split("/"))

    def get(self, key):
        try:
            with open(self._path(key), "rb") as f:
                return f.read()
        except FileNotFoundError:
            return None
        except OSError as error:
            raise StorageError("The local archive could not be read.") from error

    def put(self, key, body):
        path = self._path(key)
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + ".tmp", "wb") as f:
                f.write(body)
            os.replace(path + ".tmp", path)
        except OSError as error:
            raise StorageError("The local archive could not be written.") from error


class S3Store:
    def __init__(self, client, bucket):
        self.client, self.bucket = client, bucket

    def get(self, key):
        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except Exception as error:  # noqa: BLE001
            code = getattr(error, "response", {}).get("Error", {}).get("Code")
            if code in ("NoSuchKey", "404", "NotFound"):
                return None
            raise StorageError("The validation archive could not be read.") from error

    def put(self, key, body):
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=body, ContentType="application/json")
        except Exception as error:  # noqa: BLE001
            raise StorageError("The validation archive could not be written.") from error


def get_json(store, key, default=None):
    raw = store.get(key)
    if raw is None:
        return default
    try:
        return json.loads(raw)
    except ValueError as error:
        raise StorageError(f"Archive file {key} is corrupt.") from error


def put_json(store, key, value):
    store.put(key, json.dumps(value, separators=(",", ":"), sort_keys=True).encode())


# ---------------------------------------------------------------- forecast snapshots


def relative_humidity(temp_c, dew_c):
    if temp_c is None or dew_c is None:
        return None
    magnus = lambda t: math.exp(17.625 * t / (243.04 + t))  # noqa: E731
    return round(min(100.0, 100 * magnus(dew_c) / magnus(temp_c)), 1)


def station_points(ids=None):
    ids = ids or list(stations.STATIONS)
    return {"segments": [{"id": s, "lat": stations.STATIONS[s]["lat"], "lon": stations.STATIONS[s]["lon"]} for s in ids]}


def score_stations(hourly_list, station_ids):
    """Score Open-Meteo hourly series (times in IST, as the live app requests them) for each
    station with the current model, exactly as the advisor scores a road segment. Returns
    {station: [row, ...]} with valid times in both UTC and IST and every model input kept."""
    grid = model.build_grid({"segments": [{} for _ in station_ids]}, hourly_list)
    out = {}
    for row, (station_id, hourly) in enumerate(zip(station_ids, hourly_list)):
        rows = []
        for i, stamp in enumerate(grid["hours"]):
            valid_ist = dt.datetime.fromisoformat(stamp).replace(tzinfo=IST)
            vis, temp, dew, wind = (hourly[k][i] for k in ("visibility", "temperature_2m", "dew_point_2m", "wind_speed_10m"))
            vr = model.visibility_risk(vis)
            pr = model.physics_risk(temp, dew, wind, valid_ist.hour)
            rows.append({
                "valid_utc": valid_ist.astimezone(UTC).strftime("%Y-%m-%dT%H:%MZ"),
                "valid_ist": valid_ist.strftime("%Y-%m-%dT%H:%M+05:30"),
                "visibility_m": None if vis is None else round(vis), "temperature_c": temp, "dew_point_c": dew,
                "rh": relative_humidity(temp, dew), "wind_kmh": wind,
                "vis_risk": None if vr is None else round(vr, 1), "physics_risk": None if pr is None else round(pr, 1),
                "risk": grid["risk"][row][i], "uncertain": grid["uncertain"][row][i],
            })
        out[station_id] = rows
    return out


def make_snapshot(hourly_list, station_ids, retrieved_at, provider="open-meteo", endpoint="forecast"):
    """An archived forecast: only the hours that were still in the future when we fetched it."""
    scored = score_stations(hourly_list, station_ids)
    out = []
    for station_id in station_ids:
        rows = []
        for row in scored[station_id]:
            lead = (parse_utc(row["valid_utc"]) - retrieved_at).total_seconds() / 3600
            if lead <= 0 or lead > MAX_LEAD_H:
                continue  # an hour that had started before we fetched it is not a forecast
            rows.append({**row, "lead_h": round(lead, 2)})
        station = stations.STATIONS[station_id]
        out.append({"station": station_id, "lat": station["lat"], "lon": station["lon"], "rows": rows})
    return {
        "kind": "forecast_snapshot", "schema": SCHEMA, "provider": provider, "endpoint": endpoint,
        "provider_model": "best_match", "issue_time": None, "issue_time_note": ISSUE_TIME_NOTE,
        "retrieved_at": iso(retrieved_at), "model_version": model.MODEL_VERSION, "stations": out,
    }


def snapshot_key(retrieved_at):
    return PREFIX + retrieved_at.astimezone(UTC).strftime("forecasts/%Y/%m/%d/%H.json")


def fetch_snapshot(now):
    ids = list(stations.STATIONS)
    return make_snapshot(weather.forecast(station_points(ids), days=3), ids, now)


def archive_snapshot(store, snapshot):
    """Write once. A second run in the same UTC hour finds the file and leaves it alone, so a
    snapshot is never overwritten with a later forecast. Returns (key, written)."""
    key = snapshot_key(parse_utc(snapshot["retrieved_at"]))
    if store.get(key) is not None:
        return key, False
    put_json(store, key, snapshot)
    return key, True


# ---------------------------------------------------------------- observations


def observation_key(station, month):
    return f"{PREFIX}observations/{station}/{month}.json"


def store_observations(store, records):
    """Merge reports into monthly files per station. Returns how many files changed."""
    groups = {}
    for rec in records:
        if rec["station"] in stations.STATIONS:
            groups.setdefault((rec["station"], rec["obs_time"][:7]), []).append(rec)
    changed = 0
    for (station, month), recs in sorted(groups.items()):
        key = observation_key(station, month)
        doc = get_json(store, key, {"station": station, "month": month, "reports": []})
        merged, did_change = observations.merge(doc["reports"], recs)
        if did_change:
            doc["reports"] = merged
            put_json(store, key, doc)
            changed += 1
    return changed


def load_observations(store, station, months):
    reports = []
    for month in sorted(set(months)):
        reports += get_json(store, observation_key(station, month), {"reports": []})["reports"]
    return reports


# ---------------------------------------------------------------- pairing


def pair_row(source, station, row, snapshot_meta, obs):
    valid = parse_utc(row["valid_utc"])
    pair = {
        "source": source, "station": station, "valid_utc": row["valid_utc"],
        "ist_hour": valid.astimezone(IST).hour, "retrieved_at": snapshot_meta.get("retrieved_at"),
        "lead_h": row.get("lead_h"), "model_version": snapshot_meta.get("model_version"),
        "fc_vis_m": row.get("visibility_m"), "temp_c": row.get("temperature_c"), "dew_c": row.get("dew_point_c"),
        "wind_kmh": row.get("wind_kmh"), "vis_risk": row.get("vis_risk"), "physics_risk": row.get("physics_risk"),
        "risk": row.get("risk"), "uncertain": row.get("uncertain"),
        "obs_status": "ok" if obs else "missing",
    }
    if obs:
        pair.update(obs_vis_m=obs["visibility_m"], obs_vis_ge=obs["visibility_ge"], obs_wx=obs["wx"],
                    obs_time=obs["obs_time"], obs_type=obs["type"], obs_qc=obs["qc"], obs_raw=obs["raw"],
                    obs_source=obs["source"])
    return pair


def pair_snapshot(snapshot, reports_by_station, settled_before, source="live"):
    """Pairs for every row whose valid hour is at least SETTLE_AFTER old. A row with no usable
    report within +-20 minutes is a 'missing' pair: kept for coverage, never scored."""
    pairs = []
    for block in snapshot["stations"]:
        reports = reports_by_station.get(block["station"], [])
        for row in block["rows"]:
            valid = parse_utc(row["valid_utc"])
            if valid > settled_before:
                continue
            if parse_utc(snapshot["retrieved_at"]) >= valid:
                continue  # defensive: never pair a forecast retrieved after its own hour
            pairs.append(pair_row(source, block["station"], row, snapshot, observations.match_hour(reports, valid)))
    return pairs


def pair_key(month):
    return f"{PREFIX}pairs/{month}.json"


def _pair_id(p):
    return (p["station"], p["valid_utc"], p["retrieved_at"])


def upsert_pairs(store, pairs):
    """Insert or refresh pairs by (station, valid hour, retrieval time). A pair only changes when
    an observation turns up for it (a delayed report); a scored pair is never replaced by a
    missing one. Returns the number of pairs added or filled."""
    by_month = {}
    for p in pairs:
        by_month.setdefault(p["valid_utc"][:7], []).append(p)
    count = 0
    for month, items in sorted(by_month.items()):
        key = pair_key(month)
        doc = get_json(store, key, {"month": month, "pairs": []})
        index = {_pair_id(p): i for i, p in enumerate(doc["pairs"])}
        changed = False
        for p in items:
            i = index.get(_pair_id(p))
            if i is None:
                index[_pair_id(p)] = len(doc["pairs"])
                doc["pairs"].append(p)
            elif doc["pairs"][i]["obs_status"] == "missing" and p["obs_status"] == "ok":
                doc["pairs"][i] = p
            else:
                continue
            changed = True
            count += 1
        if changed:
            doc["pairs"].sort(key=lambda p: (p["valid_utc"], p["station"], p["retrieved_at"]))
            put_json(store, key, doc)
    return count


def load_pairs(store, months):
    out = []
    for month in sorted(set(months)):
        out += get_json(store, pair_key(month), {"pairs": []})["pairs"]
    return out


def months_between(start, end):
    """'YYYY-MM' strings covering two dates, inclusive."""
    months, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        months.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return months


# ---------------------------------------------------------------- the scheduled job


def run(store, now=None, fetch_forecast=fetch_snapshot, fetch_reports=None):
    """One validation pass. Every step is idempotent, so running it twice, or after a failed run,
    is safe. A failing source is recorded and the other steps still run."""
    now = now or dt.datetime.now(UTC)
    fetch_reports = fetch_reports or (lambda: observations.fetch_recent(list(stations.STATIONS), OBS_LOOKBACK_H, now)[0])
    state = get_json(store, STATE_KEY, {"pending": []})
    result = {"ran_at": iso(now), "errors": [], "snapshot": None, "observation_files_changed": 0, "pairs_written": 0}

    try:
        key, written = archive_snapshot(store, fetch_forecast(now))
        result["snapshot"] = {"key": key, "written": written}
        if key not in state["pending"]:
            state["pending"].append(key)
    except ServiceUnavailable as error:
        result["errors"].append(f"forecast: {error}")

    try:
        result["observation_files_changed"] = store_observations(store, fetch_reports())
    except ServiceUnavailable as error:
        result["errors"].append(f"observations: {error}")

    settled_before = now - SETTLE_AFTER
    still_pending = []
    observations_cache = {}   # (station, month) -> reports: each file is read once per run, not once per snapshot
    new_pairs = []
    for key in state["pending"]:
        snapshot = get_json(store, key)
        if snapshot is None:
            continue
        months = sorted({r["valid_utc"][:7] for b in snapshot["stations"] for r in b["rows"]})
        reports = {}
        for b in snapshot["stations"]:
            for month in months:
                if (b["station"], month) not in observations_cache:
                    observations_cache[(b["station"], month)] = load_observations(store, b["station"], [month])
            reports[b["station"]] = [r for month in months for r in observations_cache[(b["station"], month)]]
        new_pairs += pair_snapshot(snapshot, reports, settled_before)
        last = max((parse_utc(r["valid_utc"]) for b in snapshot["stations"] for r in b["rows"]), default=None)
        if last is not None and last > settled_before:
            still_pending.append(key)
    # one upsert for all snapshots: each monthly pair file is read and written at most once per run
    result["pairs_written"] = upsert_pairs(store, new_pairs)
    state["pending"] = still_pending
    state["updated_at"] = iso(now)
    put_json(store, STATE_KEY, state)
    status = get_json(store, STATUS_KEY, {"runs": 0, "first_run": iso(now)})
    status.update(runs=status["runs"] + 1, last_run=result, pending_snapshots=len(still_pending))
    if result["snapshot"] and result["snapshot"]["written"]:
        status["snapshots"] = status.get("snapshots", 0) + 1
    put_json(store, STATUS_KEY, status)
    return result
