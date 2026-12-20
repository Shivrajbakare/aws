"""Fetch alternative forecast models for the forecast-source comparison (research only, not deployed).

For each model, ask Open-Meteo's Historical Forecast API for the same hours and airports as the
backtest (backtest_pairs.json.gz), so every source is judged on identical observations.

Which models carry visibility over Delhi was checked on 20 Dec 2026 (see VISIBILITY_BIAS_ANALYSIS.md):
best_match (already in the backtest), gfs_seamless, ukmo_seamless, kma_seamless and cma_grapes_global
return visibility; ecmwf_ifs025, icon_seamless, jma_seamless, gem_seamless and meteofrance_seamless
return temperature, dew point and wind but no visibility.

Usage: python analysis/fetch_sources.py   (about 60 requests; writes analysis/data/sources.json.gz)
Weather data by Open-Meteo.com, CC BY 4.0."""
import datetime as dt
import gzip
import json
import os
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
from kabniklein import stations  # noqa: E402

URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"
MODELS = ["gfs_seamless", "ukmo_seamless", "kma_seamless", "cma_grapes_global", "ecmwf_ifs025", "icon_seamless"]
PERIODS = [("2025-11-15", "2026-02-28"), ("2026-11-01", "2026-12-17")]
CHUNK_DAYS = 31
OUT = os.path.join(HERE, "data", "sources.json.gz")
IST = dt.timedelta(hours=5, minutes=30)


def chunks(start, end):
    a, b = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    while a <= b:
        c = min(b, a + dt.timedelta(days=CHUNK_DAYS - 1))
        yield a.isoformat(), c.isoformat()
        a = c + dt.timedelta(days=1)


def fetch(model, start, end):
    ids = list(stations.STATIONS)
    query = urllib.parse.urlencode({
        "latitude": ",".join(str(stations.STATIONS[s]["lat"]) for s in ids),
        "longitude": ",".join(str(stations.STATIONS[s]["lon"]) for s in ids),
        "hourly": "visibility,temperature_2m,dew_point_2m,wind_speed_10m", "timezone": "Asia/Kolkata",
        "models": model, "start_date": start, "end_date": end})
    request = urllib.request.Request(f"{URL}?{query}", headers={"User-Agent": "kab-niklein-research"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                data = json.loads(response.read())
            return dict(zip(ids, data if isinstance(data, list) else [data]))
        except Exception:  # noqa: BLE001
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"Open-Meteo did not answer for {model} {start}..{end}")


def main():
    out = {"fetched_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "source": URL, "models": {}}
    for model in MODELS:
        rows = {}
        for start, end in (c for period in PERIODS for c in chunks(*period)):
            print(model, start, end, flush=True)
            for station, loc in fetch(model, start, end).items():
                h = loc["hourly"]
                for i, stamp in enumerate(h["time"]):
                    valid = (dt.datetime.fromisoformat(stamp) - IST).strftime("%Y-%m-%dT%H:%MZ")
                    rows[f"{station}|{valid}"] = [h[k][i] for k in ("visibility", "temperature_2m", "dew_point_2m", "wind_speed_10m")]
            time.sleep(1)
        out["models"][model] = rows
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with gzip.open(OUT, "wt", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"))
    print("wrote", OUT, os.path.getsize(OUT), "bytes")


if __name__ == "__main__":
    main()
