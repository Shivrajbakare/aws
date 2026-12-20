"""The Prediction Accuracy dashboard's data: one report per (source, station, period).

Three sources, never mixed:
  live      forecasts archived by the hourly validation job when they were made, paired with METAR
            reports once the hour had passed. The only genuine forecast-ahead test.
  backtest  the current model re-run over past winters on Open-Meteo's stitched short-lead
            historical forecasts (scripts/build_backtest.py). Retrospective, not day-ahead.
  replay    the 23 Dec 2025 fog-day replay as shipped, scored by the original model on the road
            segments nearest each airport. One hand-picked day: an illustration, not evidence."""
import datetime as dt
import functools
import gzip
import json
import os

from . import archive, evaluation, model, stations
from .corridor import haversine_km

SOURCES = ("live", "backtest", "replay")
STATION_CHOICES = ("all",) + tuple(stations.STATIONS)
MAX_RANGE_DAYS = 400
LIVE_DEFAULT_DAYS = 30
BACKTEST_FILE = os.path.join(model.DATA_DIR, "backtest_pairs.json.gz")
REPLAY_FILE = os.path.join(model.DATA_DIR, "replay_2025-12-23.json")
PROXY_NOTE = ("Airport sensors measure visibility at one point. They stand in for the surrounding region, "
              "not for every stretch of road.")

LABELS = {
    "live": "Live archive: forecasts saved when they were made",
    "backtest": "Retrospective backtest: short-lead forecasts, re-scored with today's model",
    "replay": "23 Dec 2025 replay: one hand-picked fog day",
}
CAVEATS = {
    "live": [
        "Each forecast was saved when it was fetched and scored once its hour had passed (3 h later, to let delayed reports arrive).",
        "Headline numbers use the latest forecast made at least 1 hour ahead of each hour.",
        "Lead time is counted from when we fetched the forecast. Open-Meteo does not say which model run it came from.",
    ],
    "replay": [
        "One day chosen because it was foggy, so it says nothing about false alarms on ordinary days.",
        "Scored by the original model (before the December 2026 audit) on the road segment nearest each airport: "
        "Noida (about 22 km from Delhi airport) and Lucknow.",
        "Observed values are the lowest visibility reported in each hour, converted from IEM's rounded miles.",
    ],
}


def _ist_date(text):
    return archive.parse_utc(text).astimezone(archive.IST).date()


def parse_query(params):
    """Validate the dashboard's query. ValueError (answered as 400) on anything unexpected."""
    source = (params.get("source") or "backtest").lower()
    if source not in SOURCES:
        raise ValueError(f"source must be one of: {', '.join(SOURCES)}.")
    station = (params.get("station") or "all").upper() if params.get("station") else "all"
    station = "all" if station == "ALL" else station
    if station not in STATION_CHOICES:
        raise ValueError(f"station must be one of: {', '.join(STATION_CHOICES)}.")
    dates = []
    for name in ("from", "to"):
        value = params.get(name)
        if not value:
            dates.append(None)
            continue
        try:
            dates.append(dt.date.fromisoformat(value))
        except (TypeError, ValueError):
            raise ValueError(f"{name} must be a date like 2026-01-15.") from None
    start, end = dates
    if start and end:
        if start > end:
            raise ValueError("from must be on or before to.")
        if (end - start).days > MAX_RANGE_DAYS:
            raise ValueError(f"The period can be at most {MAX_RANGE_DAYS} days.")
    return source, station, start, end


@functools.lru_cache(maxsize=1)
def backtest_doc():
    with gzip.open(BACKTEST_FILE, "rt", encoding="utf-8") as f:
        return json.load(f)


@functools.lru_cache(maxsize=1)
def replay_pairs():
    """The shipped replay file as pairs. Its risk was computed by the original model and it
    has no dew point or wind, so Model B is the stored risk and physics is unknown."""
    with open(REPLAY_FILE, encoding="utf-8") as f:
        doc = json.load(f)
    grid = doc["grid"]
    pairs = []
    for obs in doc["observations"]:
        row = obs["segment"]
        for i, stamp in enumerate(grid["hours"]):
            valid = dt.datetime.fromisoformat(stamp).replace(tzinfo=archive.IST).astimezone(archive.UTC)
            fc = grid["visibility_m"][row][i]
            seen = obs["visibility_m"][i] if i < len(obs["visibility_m"]) else None
            vr = model.visibility_risk(fc)
            pair = {
                "source": "replay", "station": obs["station"], "valid_utc": valid.strftime("%Y-%m-%dT%H:%MZ"),
                "ist_hour": int(stamp[11:13]), "retrieved_at": None, "lead_h": None,
                "model_version": "risk-v1 (original model, stored in the replay file)",
                "fc_vis_m": fc, "vis_risk": None if vr is None else round(vr, 1), "physics_risk": None,
                "risk": grid["risk"][row][i], "uncertain": grid["uncertain"][row][i],
                "obs_status": "ok" if seen is not None else "missing",
            }
            if seen is not None:
                pair.update(obs_vis_m=seen, obs_vis_ge=False, obs_wx=[], obs_time=None, obs_type="METAR",
                            obs_qc=["hourly_minimum_from_rounded_miles"], obs_raw=None, obs_source="iem (vsby)")
            pairs.append(pair)
    return pairs


def stations_meta(source):
    corridor = model.load_corridor()
    out = {}
    for sid, s in stations.STATIONS.items():
        out[sid] = {"name": s["name"], "city": s["city"], "lat": s["lat"], "lon": s["lon"],
                    "distance_to_route_km": round(stations.distance_to_corridor_km(s, corridor), 1)}
    if source == "replay":
        for obs_id, segment in (("VIDP", 0), ("VILK", len(corridor["segments"]) - 1)):
            seg = corridor["segments"][segment]
            s = stations.STATIONS[obs_id]
            out[obs_id]["forecast_point"] = f"road segment {seg['name']}"
            out[obs_id]["forecast_point_km_from_airport"] = round(haversine_km([s["lon"], s["lat"]], [seg["lon"], seg["lat"]]), 1)
    else:
        for sid in out:
            out[sid]["forecast_point"] = "the airport's own coordinates"
            out[sid]["forecast_point_km_from_airport"] = 0.0
    return out


def _filter(pairs, station, start, end):
    out = []
    for p in pairs:
        if station != "all" and p["station"] != station:
            continue
        day = _ist_date(p["valid_utc"])
        if (start and day < start) or (end and day > end):
            continue
        out.append(p)
    return out


def _available(pairs):
    if not pairs:
        return None
    return {"from": _ist_date(min(p["valid_utc"] for p in pairs)).isoformat(),
            "to": _ist_date(max(p["valid_utc"] for p in pairs)).isoformat()}


def report(source, station="all", start=None, end=None, store=None, today=None):
    """The dashboard payload. `store` is the validation archive (S3 or a local folder) and is
    only needed for the live source."""
    base = {"source": source, "label": LABELS[source], "station": station, "proxy_note": PROXY_NOTE,
            "stations_meta": stations_meta(source)}
    if source == "backtest":
        doc = backtest_doc()
        pairs = doc["pairs"]
        base.update(caveats=doc["caveats"], built_at=doc["built_at"], periods=doc["periods"],
                    forecast_source=doc["forecast_source"], observation_source=doc["observation_source"])
    elif source == "replay":
        pairs = replay_pairs()
        base.update(caveats=CAVEATS["replay"])
    else:
        base["caveats"] = CAVEATS["live"]
        if store is None:
            return {**base, "status": "offline", "message": (
                "The live archive is kept in S3 by the hourly validation job, and this copy of the app is "
                "running without it. Nothing to score here yet."), "coverage": {"scored": 0}}
        today = today or dt.datetime.now(archive.IST).date()
        end = end or today
        start = start or end - dt.timedelta(days=LIVE_DEFAULT_DAYS - 1)
        months = archive.months_between(start - dt.timedelta(days=1), end)
        pairs = archive.load_pairs(store, months)
        status = archive.get_json(store, archive.STATUS_KEY, {}) or {}
        base["archive"] = {"snapshots": status.get("snapshots", 0), "first_run": status.get("first_run"),
                           "last_run": (status.get("last_run") or {}).get("ran_at"),
                           "pending_snapshots": status.get("pending_snapshots", 0)}
    base["available"] = _available(pairs)
    chosen = _filter(pairs, station, start, end)
    base["requested"] = {"from": start.isoformat() if start else None, "to": end.isoformat() if end else None}
    result = {**base, **evaluation.evaluate(chosen, base["stations_meta"])}
    if len(result["coverage"].get("model_versions", [])) > 1:
        result.setdefault("warnings", []).append("This period mixes model versions; numbers pool forecasts from more than one model.")
    return result
