"""Build the replay file for a real dense-fog morning.

Combines (1) what Open-Meteo's forecast said at the time, run through our model, with
(2) what airport visibility sensors actually measured (METAR, via Iowa Environmental Mesonet).

Usage: python scripts/build_replay.py 2025-12-23
"""
import csv
import datetime as dt
import io
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from kabniklein import model, weather  # noqa: E402

STATIONS = {  # METAR station -> (name, lat, lon)
    "VIDP": ("Delhi IGI Airport", 28.567, 77.117),
    "VILK": ("Lucknow Airport", 26.761, 80.889),
}


def nearest_segment(corridor, lat, lon):
    return min(corridor["segments"], key=lambda s: (s["lat"] - lat) ** 2 + (s["lon"] - lon) ** 2)["id"]


def metar(day):
    d = dt.date.fromisoformat(day)
    prev, nxt = d - dt.timedelta(days=1), d + dt.timedelta(days=1)
    url = (
        "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?"
        + "".join(f"station={s}&" for s in STATIONS)
        + f"data=vsby&year1={prev.year}&month1={prev.month}&day1={prev.day}"
        + f"&year2={nxt.year}&month2={nxt.month}&day2={nxt.day}"
        + "&tz=Asia/Kolkata&format=onlycomma&missing=M&trace=T"
    )
    with urllib.request.urlopen(url, timeout=60) as response:
        rows = list(csv.DictReader(io.StringIO(response.read().decode())))
    hourly = {}
    for r in rows:
        if r["vsby"] in ("M", "T", ""):
            continue
        hour = r["valid"][:13].replace(" ", "T") + ":00"
        metres = round(float(r["vsby"]) * 1609)
        key = (r["station"], hour)
        hourly[key] = min(hourly.get(key, 10**9), metres)
    return hourly


def main(day):
    corridor = model.load_corridor()
    d = dt.date.fromisoformat(day)
    start = (d - dt.timedelta(days=1)).isoformat()
    grid = model.build_grid(corridor, weather.historical_forecast(corridor, start, day))
    observed = metar(day)
    observations = []
    for code, (name, lat, lon) in STATIONS.items():
        values = {h: v for (s, h), v in observed.items() if s == code and h in grid["hours"]}
        observations.append({
            "station": code,
            "name": name,
            "segment": nearest_segment(corridor, lat, lon),
            "visibility_m": [values.get(h) for h in grid["hours"]],
        })
    out = {
        "date": day,
        "title": f"Replay: {d.strftime('%d %b %Y')}, a real dense-fog morning",
        "sources": "Forecast: Open-Meteo historical forecast API (CC BY 4.0). "
                   "Observed: airport METAR via Iowa Environmental Mesonet.",
        "grid": grid,
        "observations": observations,
    }
    path = os.path.join(model.DATA_DIR, f"replay_{day}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"))
    print("wrote", path, len(grid["hours"]), "hours")


if __name__ == "__main__":
    main(sys.argv[1])
