"""Fog visibility-risk model and departure-time advisor.

Pure functions, no AWS calls, so everything here is unit tested and also runs locally.

The output is a VISIBILITY RISK INDEX (0-100) per road segment per hour. It is not a crash
probability: India does not publish geolocated crash records to validate one against.
"""
import datetime as dt
import json
import os

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")

# After the forecast says fog has burned off, real fog often lingers. On 23 Dec 2025 the
# forecast showed Delhi at 10 km visibility at 10:00 while the airport measured 353 m.
# So during the morning burn-off window, risk can only fall by this factor per hour.
PERSISTENCE = 0.8
BURN_OFF_HOURS = range(6, 15)

BANDS = [  # (minimum risk, key, label)
    (70, "dense", "Dense fog likely (under ~200 m)"),
    (45, "fog", "Fog likely (~200–500 m)"),
    (25, "patchy", "Patchy fog possible"),
    (0, "lower", "Lower fog risk (not a guarantee)"),
]


def load_corridor():
    with open(os.path.join(DATA_DIR, "corridor.json"), encoding="utf-8") as f:
        return json.load(f)


def _interp(x, points):
    """Piecewise-linear interpolation through (x, y) points, clamped at both ends."""
    if x <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return points[-1][1]


def visibility_risk(vis_m):
    if vis_m is None:
        return None
    return _interp(vis_m, [(200, 100), (500, 75), (1000, 50), (2000, 25), (5000, 5), (8000, 0)])


def physics_risk(temp_c, dew_c, wind_kmh, hour):
    """Radiation-fog ingredients: saturated air, light wind, long night."""
    if None in (temp_c, dew_c, wind_kmh):
        return None
    saturation = _interp(temp_c - dew_c, [(0.5, 1.0), (1.5, 0.75), (2.5, 0.45), (4.0, 0.1), (6.0, 0.0)])
    calm = _interp(wind_kmh, [(5, 1.0), (10, 0.7), (15, 0.4), (25, 0.1)])
    time_of_day = {10: 0.8, 11: 0.6, 12: 0.3, 13: 0.3, 14: 0.3, 15: 0.3, 16: 0.5, 17: 0.5}.get(hour, 1.0 if hour < 10 else 0.8)
    return 100 * saturation * calm * time_of_day


def band(risk):
    if risk is None:
        return "unknown"
    for minimum, key, _ in BANDS:
        if risk >= minimum:
            return key
    return "lower"


def build_grid(corridor, hourly_by_segment):
    """hourly_by_segment: one Open-Meteo `hourly` dict per corridor segment, same order."""
    hours = hourly_by_segment[0]["time"]
    risk, vis, uncertain = [], [], []
    for hourly in hourly_by_segment:
        row_risk, row_vis, row_unc = [], [], []
        previous = None
        for i, stamp in enumerate(hours):
            hour = int(stamp[11:13])
            v = hourly["visibility"][i]
            vr = visibility_risk(v)
            pr = physics_risk(hourly["temperature_2m"][i], hourly["dew_point_2m"][i], hourly["wind_speed_10m"][i], hour)
            parts = [x for x in (vr, None if pr is None else 0.85 * pr) if x is not None]
            raw = max(parts) if parts else None
            if raw is not None and previous is not None and hour in BURN_OFF_HOURS:
                raw = max(raw, previous * PERSISTENCE)
            # Flag hours where the two signals disagree: never present those as clear.
            row_unc.append(vr is None or pr is None or abs(vr - pr) >= 45)
            row_risk.append(None if raw is None else round(raw))
            row_vis.append(None if v is None else round(v))
            previous = raw
        risk.append(row_risk)
        vis.append(row_vis)
        uncertain.append(row_unc)
    return {"hours": hours, "risk": risk, "visibility_m": vis, "uncertain": uncertain}


def _hour_index(grid, when):
    first = dt.datetime.fromisoformat(grid["hours"][0])
    index = int((when - first).total_seconds() // 3600)
    return index if 0 <= index < len(grid["hours"]) else None


def simulate_trip(corridor, grid, depart, direction="forward"):
    """Drive the corridor from `depart` (naive IST datetime). Fog slows the car, which
    keeps it in fog longer, as in real life."""
    segments = corridor["segments"] if direction == "forward" else corridor["segments"][::-1]
    base = corridor["base_speed_kmh"]
    t = depart
    legs = []
    totals = {"dense": 0.0, "fog": 0.0, "patchy": 0.0, "lower": 0.0, "unknown": 0.0}
    exposure = 0.0
    for seg in segments:
        km = seg["km_end"] - seg["km_start"]
        index = _hour_index(grid, t)
        risk = None if index is None else grid["risk"][seg["id"]][index]
        speed = base * (1 - 0.5 * (risk or 0) / 100)
        hours = km / speed
        legs.append({
            "segment": seg["id"],
            "enter": t.isoformat(timespec="minutes"),
            "hour_index": index,
            "risk": risk,
            "band": band(risk),
            "uncertain": bool(index is not None and grid["uncertain"][seg["id"]][index]),
        })
        totals[band(risk)] += km
        exposure += km * (50 if risk is None else risk) / 100
        t += dt.timedelta(hours=hours)
    return {
        "depart": depart.isoformat(timespec="minutes"),
        "arrive": t.isoformat(timespec="minutes"),
        "duration_h": round((t - depart).total_seconds() / 3600, 2),
        "km_by_band": {k: round(v) for k, v in totals.items()},
        "exposure": round(exposure, 1),
        "max_risk": max((leg["risk"] for leg in legs if leg["risk"] is not None), default=None),
        "legs": legs,
    }


def departure_options(corridor, grid, earliest, latest, step_minutes=30, direction="forward"):
    options = []
    t = earliest
    while t <= latest:
        trip = simulate_trip(corridor, grid, t, direction)
        if trip["km_by_band"]["unknown"] == 0:  # skip trips that run past the forecast
            options.append(trip)
        t += dt.timedelta(minutes=step_minutes)
    return options


def recommend(options, tolerance=1.3):
    """The EARLIEST departure that avoids as much dense fog as possible and whose overall fog
    exposure is close to the best available. Waiting until late evening to shave off a few
    more km would put people on the road at night, which is its own risk."""
    if not options:
        return None
    least_dense = min(o["km_by_band"]["dense"] for o in options)
    candidates = [o for o in options if o["km_by_band"]["dense"] == least_dense]
    least_exposure = min(o["exposure"] for o in candidates)
    good_enough = [o for o in candidates if o["exposure"] <= least_exposure * tolerance + 10]
    return min(good_enough, key=lambda o: o["depart"])
