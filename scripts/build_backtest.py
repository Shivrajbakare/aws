"""Build the retrospective backtest: the current model run over past winters at the two
airports, compared with what the airports' sensors reported.

THIS IS NOT A DAY-AHEAD FORECAST TEST. Open-Meteo's Historical Forecast API stitches together
the first hours of each model run, so these are short-lead forecasts (a few hours ahead, exact
lead unknown). Its Previous Runs API, which does keep day-ahead values, has no visibility.
A genuine day-ahead test needs forecasts archived when made: see archive.py.

Sources:
- Forecast: Open-Meteo Historical Forecast API, "best_match", at each airport's coordinates.
  Weather data by Open-Meteo.com, CC BY 4.0.
- Observed: METAR via Iowa Environmental Mesonet, visibility parsed from the raw report.

Usage: python scripts/build_backtest.py [START:END ...]
  default periods: 2025-11-15:2026-02-28 2026-11-01:<three days ago>
Writes src/kabniklein/data/backtest_pairs.json.gz (overwrites only that file)."""
import datetime as dt
import gzip
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from kabniklein import archive, model, observations, stations, weather  # noqa: E402

UTC = dt.timezone.utc
OUT = os.path.join(model.DATA_DIR, "backtest_pairs.json.gz")
CHUNK_DAYS = 7  # Open-Meteo counts a request over 2 weeks as several calls


def default_periods():
    end = dt.date.today() - dt.timedelta(days=3)
    return [(dt.date(2025, 11, 15), dt.date(2026, 2, 28)), (dt.date(2026, 11, 1), end)]


def chunks(start, end, days):
    while start <= end:
        stop = min(end, start + dt.timedelta(days=days - 1))
        yield start, stop
        start = stop + dt.timedelta(days=1)


def build(periods):
    ids = list(stations.STATIONS)
    points = archive.station_points(ids)
    pairs, notes = [], []
    for start, end in periods:
        for lo, hi in chunks(start, end, CHUNK_DAYS):
            print(f"forecast {lo}..{hi}", flush=True)
            scored = archive.score_stations(weather.historical_forecast(points, lo.isoformat(), hi.isoformat()), ids)
            time.sleep(1)
            # IST days -> UTC window, plus the 20-minute matching margin on each side
            t0 = dt.datetime.combine(lo, dt.time()).replace(tzinfo=archive.IST).astimezone(UTC) - dt.timedelta(hours=1)
            t1 = dt.datetime.combine(hi, dt.time(23, 59)).replace(tzinfo=archive.IST).astimezone(UTC) + dt.timedelta(hours=1)
            print(f"metar    {t0:%Y-%m-%d %H:%M}..{t1:%Y-%m-%d %H:%M} UTC", flush=True)
            reports = observations.fetch_iem(ids, t0, t1, attempts=6)
            time.sleep(2)  # IEM asks for about one request per second
            by_station = {}
            for rec in reports:
                by_station.setdefault(rec["station"], []).append(rec)
            merged = {s: observations.merge([], recs)[0] for s, recs in by_station.items()}
            meta = {"retrieved_at": None, "model_version": model.MODEL_VERSION}
            for station_id in ids:
                found = merged.get(station_id, [])
                for row in scored[station_id]:
                    valid = archive.parse_utc(row["valid_utc"])
                    pairs.append(archive.pair_row("backtest", station_id, {**row, "lead_h": None}, meta,
                                                  observations.match_hour(found, valid)))
                notes.append({"station": station_id, "from": lo.isoformat(), "to": hi.isoformat(),
                              "reports": len(found), "forecast_hours": len(scored[station_id])})
    return pairs, notes


def main(argv):
    periods = [tuple(dt.date.fromisoformat(x) for x in arg.split(":")) for arg in argv] or default_periods()
    pairs, notes = build(periods)
    corridor = model.load_corridor()
    doc = {
        "kind": "backtest",
        "label": "Retrospective backtest (short-lead forecasts, not day-ahead)",
        "built_at": archive.iso(dt.datetime.now(UTC)),
        "periods": [[a.isoformat(), b.isoformat()] for a, b in periods],
        "model_version": model.MODEL_VERSION,
        "forecast_source": "Open-Meteo Historical Forecast API (best_match), at each airport. CC BY 4.0, Open-Meteo.com",
        "observation_source": "METAR via Iowa Environmental Mesonet; visibility parsed from the raw report",
        "caveats": [
            "Short lead: the Historical Forecast API joins the first hours of each model run, so these forecasts were made only a few hours ahead. Day-ahead accuracy is likely lower.",
            "Recomputed with the current model, after the fact. Nothing here was shown to a user at the time.",
            "Airport sensors measure one point. They stand in for the region, not for the road.",
        ],
        "stations": {s: {"distance_to_route_km": round(stations.distance_to_corridor_km(stations.STATIONS[s], corridor), 1)}
                     for s in stations.STATIONS},
        "chunks": notes,
        "pairs": pairs,
    }
    with gzip.open(OUT, "wt", encoding="utf-8") as f:
        json.dump(doc, f, separators=(",", ":"))
    ok = sum(p["obs_status"] == "ok" for p in pairs)
    print(f"wrote {OUT}: {len(pairs)} station-hours, {ok} with a matched METAR, {os.path.getsize(OUT)} bytes")


if __name__ == "__main__":
    main(sys.argv[1:])
