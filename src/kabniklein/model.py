"""Fog visibility-risk model and departure-time advisor.

Pure functions, no AWS calls, so everything here is unit tested and also runs locally.

The output is a VISIBILITY RISK INDEX (0-100) per road segment per hour. It is not a crash
probability: India does not publish geolocated crash records to validate one against.
"""
import datetime as dt
import functools
import json
import os

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")

# Stored with every archived forecast, so accuracy is never pooled across model changes without
# saying so. Bump it whenever a constant or formula below changes what risk a forecast gets.
# v1 was the original hackathon model (the 23 Dec 2025 replay file was scored with it).
MODEL_VERSION = "risk-v2-2026-12"

# After the forecast says fog has burned off, real fog often lingers. On 23 Dec 2025 the
# forecast showed Delhi at 13 km visibility at 10:00 while the airport measured 354 m.
# So during the morning burn-off window, risk can only fall by this factor per hour.
PERSISTENCE = 0.8
BURN_OFF_HOURS = range(6, 15)

# Physics alone is a weaker signal than a visibility forecast, so it counts at 85%.
PHYSICS_WEIGHT = 0.85
# Signals this far apart (0-100 scale) are flagged as a disagreement.
DISAGREEMENT = 45
# A cell missing one of the two signals is never shown below "patchy": we lack the
# evidence to call it clear. (Disagreeing cells already land at 38 or above.)
UNCERTAIN_FLOOR = 25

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
    if not hourly_by_segment or len(hourly_by_segment) != len(corridor["segments"]):
        raise ValueError("Need exactly one hourly forecast per road segment.")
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
            parts = [x for x in (vr, None if pr is None else PHYSICS_WEIGHT * pr) if x is not None]
            raw = max(parts) if parts else None
            if raw is not None and previous is not None and hour in BURN_OFF_HOURS:
                raw = max(raw, previous * PERSISTENCE)
            # Flag hours where the two signals disagree or one is missing: never present those as clear.
            unsure = vr is None or pr is None or abs(vr - pr) >= DISAGREEMENT
            if unsure and raw is not None:
                raw = max(raw, UNCERTAIN_FLOOR)
            row_unc.append(unsure)
            row_risk.append(None if raw is None else round(raw))
            row_vis.append(None if v is None else round(v))
            previous = raw
        risk.append(row_risk)
        vis.append(row_vis)
        uncertain.append(row_unc)
    return {"hours": hours, "risk": risk, "visibility_m": vis, "uncertain": uncertain}


@functools.lru_cache(maxsize=256)
def _parse_hour(stamp):
    return dt.datetime.fromisoformat(stamp)


def _risk_at(risks, flags, offset, last):
    """Risk in one grid row `offset` hours after the first forecast hour: (risk, uncertain, index).

    Open-Meteo values are instantaneous at the top of each hour, so we interpolate between
    the two surrounding hours instead of using the earlier hour for the whole hour. Outside
    the forecast, or next to a missing value, the risk is unknown (None)."""
    if offset < 0 or offset > last + 1e-9:
        return None, False, None
    i = min(int(offset), last)
    frac = offset - i
    if frac < 1e-9 or i == last:
        r = risks[i]
        return r, bool(flags[i]) and r is not None, i
    r0, r1 = risks[i], risks[i + 1]
    if r0 is None or r1 is None:
        return None, False, i
    return r0 + (r1 - r0) * frac, bool(flags[i] or flags[i + 1]), i


def sample(grid, row, when):
    """Risk on one road segment (grid row) at a datetime: (risk or None, uncertain, hour index)."""
    offset = (when - _parse_hour(grid["hours"][0])).total_seconds() / 3600
    return _risk_at(grid["risk"][row], grid["uncertain"][row], offset, len(grid["hours"]) - 1)


def ordered_segments(corridor, direction):
    return corridor["segments"] if direction == "forward" else corridor["segments"][::-1]


def _speed(base, risk):
    """Fog slows the car: up to half speed at risk 100."""
    return base * (1 - 0.5 * (risk or 0) / 100)


class _Road:
    """A corridor in travel order, with each segment's grid row, ready for fast simulation.
    Times are float hours after the grid's first hour."""

    def __init__(self, corridor, grid, direction):
        self.segments = ordered_segments(corridor, direction)
        self.rows = [(grid["risk"][s["id"]], grid["uncertain"][s["id"]], s["km_end"] - s["km_start"])
                     for s in self.segments]
        self.base = corridor["base_speed_kmh"]
        self.t0 = _parse_hour(grid["hours"][0])
        self.last = len(grid["hours"]) - 1

    def offset(self, when):
        return (when - self.t0).total_seconds() / 3600

    def stamp(self, offset):
        return (self.t0 + dt.timedelta(hours=offset)).isoformat(timespec="minutes")

    def leg(self, position, offset):
        """Drive one segment entered at `offset`: (risk, uncertain, hour index, hours taken).
        The weather point is the segment's middle, so the risk is read when the car gets
        there (estimated from the risk at entry)."""
        risks, flags, km = self.rows[position]
        entry = _risk_at(risks, flags, offset, self.last)[0]
        middle = offset + km / 2 / _speed(self.base, entry)
        value, unsure, index = _risk_at(risks, flags, middle, self.last)
        risk = None if value is None else round(value)
        return risk, unsure, index, km / _speed(self.base, risk)


def simulate_trip(corridor, grid, depart, direction="forward", stop=None, detail=True, road=None):
    """Drive the corridor from `depart` (naive IST datetime). Fog slows the car, which
    keeps it in fog longer, as in real life. `stop` = (position, wait_minutes): pull over
    before the segment at that position in travel order and wait.
    detail=False skips the per-segment legs, for fast searches over many trips."""
    road = road or _Road(corridor, grid, direction)
    t = road.offset(depart)
    legs = []
    totals = {"dense": 0.0, "fog": 0.0, "patchy": 0.0, "lower": 0.0, "unknown": 0.0}
    exposure = 0.0
    max_risk = None
    stop_times = None
    for position, seg in enumerate(road.segments):
        if stop and position == stop[0]:
            stop_times = (t, t + stop[1] / 60)
            t = stop_times[1]
        km = road.rows[position][2]
        risk, unsure, index, hours = road.leg(position, t)
        key = band(risk)
        if detail:
            legs.append({
                "segment": seg["id"],
                "enter": road.stamp(t),
                "hour_index": index,
                "risk": risk,
                "band": key,
                "uncertain": unsure,
            })
        totals[key] += km
        exposure += km * (50 if risk is None else risk) / 100
        if risk is not None and (max_risk is None or risk > max_risk):
            max_risk = risk
        t += hours
    trip = {
        "depart": depart.isoformat(timespec="minutes"),
        "arrive": road.stamp(t),
        "duration_h": round(t - road.offset(depart), 2),
        "km_by_band": {k: round(v) for k, v in totals.items()},
        "exposure": round(exposure, 1),
        "max_risk": max_risk,
    }
    if detail:
        trip["legs"] = legs
    if stop_times:
        trip["stop_times"] = [road.stamp(x) for x in stop_times]
    return trip


BREAK_WAITS = (30, 60, 90, 120, 150, 180)
# A stop in the first stretch of the trip is just "leave later" in disguise, which the main
# recommendation already covers. A fog break means: drive the clear part, then wait.
BREAK_MIN_KM = 50
BREAK_MIN_FRACTION = 0.15
# Among breaks that skip the most thick fog, take the shortest wait whose overall fog
# exposure is within this tolerance of the best (the rule `recommend` uses for departures).
# Without it the search kept choosing the 3 h maximum to shave off moderate fog.
BREAK_TOLERANCE = 1.3
BREAK_MIN_SAVING_KM = 25  # a break must skip at least this much thick fog to be worth suggesting


def fog_break(corridor, grid, depart, direction="forward", baseline=None):
    """If you must leave at `depart`, where should you pull over, and for how long, so the fog
    lifts before you reach the worst stretch? Returns None when a break doesn't help enough.

    The drive up to a stop is the same whatever the wait, so it is simulated once (prefix
    sums); only the rest of the trip is re-driven for each stop and wait."""
    baseline = baseline or simulate_trip(corridor, grid, depart, direction, detail=False)
    if baseline["km_by_band"]["dense"] == 0:
        return None
    road = _Road(corridor, grid, direction)
    n = len(road.segments)
    min_km = max(BREAK_MIN_KM, BREAK_MIN_FRACTION * corridor["total_km"])

    # prefix[p] = (time, dense km, exposure, unknown km) on arrival at segment p, without stopping
    prefix = []
    t, dense, exposure, unknown = road.offset(depart), 0.0, 0.0, 0.0
    for position in range(n):
        prefix.append((t, dense, exposure, unknown))
        risk, _, _, hours = road.leg(position, t)
        km = road.rows[position][2]
        dense += km if band(risk) == "dense" else 0.0
        unknown += km if risk is None else 0.0
        exposure += km * (50 if risk is None else risk) / 100
        t += hours

    candidates = []  # (dense km, exposure, position, wait)
    km_done = 0.0
    for position in range(1, n):
        km_done += road.rows[position - 1][2]
        if km_done < min_km:
            continue
        t_stop, dense0, exposure0, unknown0 = prefix[position]
        for wait in BREAK_WAITS:
            t, dense, exposure, unknown = t_stop + wait / 60, dense0, exposure0, unknown0
            for later in range(position, n):
                risk, _, _, hours = road.leg(later, t)
                km = road.rows[later][2]
                if risk is None:
                    unknown += km
                    exposure += km * 0.5
                else:
                    dense += km if risk >= 70 else 0.0
                    exposure += km * risk / 100
                t += hours
            if round(unknown):
                continue
            candidates.append((round(dense), round(exposure, 1), position, wait))
    best = choose_break(candidates)
    if not best:
        return None
    position, wait = best
    trip = simulate_trip(corridor, grid, depart, direction, stop=(position, wait), road=road)
    saved = baseline["km_by_band"]["dense"] - trip["km_by_band"]["dense"]
    if saved < BREAK_MIN_SAVING_KM:
        return None
    segments = road.segments
    before = segments[position - 1]
    lat, lon = before["path"][-1] if direction == "forward" else before["path"][0]
    km_from_start = sum(s["km_end"] - s["km_start"] for s in segments[:position])
    trip["stop"] = {
        "position": position,
        "near": before["name"],
        "lat": lat,
        "lon": lon,
        "km_from_start": round(km_from_start),
        "arrive": trip["stop_times"][0],
        "resume": trip["stop_times"][1],
        "wait_min": wait,
        "saves_dense_km": round(saved),
    }
    return trip


def choose_break(candidates, tolerance=BREAK_TOLERANCE):
    """candidates: (dense km, exposure, position, wait). Least thick fog first; then the
    shortest wait with exposure close to the best; ties go to the stop further along
    (same fog, more of the journey done). Returns (position, wait) or None."""
    if not candidates:
        return None
    least_dense = min(c[0] for c in candidates)
    pool = [c for c in candidates if c[0] == least_dense]
    least_exposure = min(c[1] for c in pool)
    good = [c for c in pool if c[1] <= least_exposure * tolerance + 10]
    dense, exposure, position, wait = min(good, key=lambda c: (c[3], c[1], -c[2]))
    return position, wait


def departure_options(corridor, grid, earliest, latest, step_minutes=30, direction="forward"):
    options = []
    road = _Road(corridor, grid, direction)
    t = earliest
    while t <= latest:
        trip = simulate_trip(corridor, grid, t, direction, road=road)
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


# IMD calls fog "dense" under 200 m; WMO calls it fog under 1 km.
VERIFY_EVENTS = (("dense", 200, 70), ("fog", 1000, 45))


def _scores(hits, misses, false_alarms, correct_negatives):
    events, warned = hits + misses, hits + false_alarms
    return {
        "hits": hits, "misses": misses, "false_alarms": false_alarms, "correct_negatives": correct_negatives,
        "n": hits + misses + false_alarms + correct_negatives,
        # probability of detection: of the hours the sensor saw the event, how many did we flag?
        "pod": round(hits / events, 2) if events else None,
        # false alarm ratio: of the hours we flagged, how many did the sensor not confirm?
        "far": round(false_alarms / warned, 2) if warned else None,
        # critical success index: hits / (hits + misses + false alarms)
        "csi": round(hits / (events + false_alarms), 2) if events + false_alarms else None,
    }


def verify(grid, observations):
    """Score the risk index against what airport sensors measured, hour by hour.

    For each event ("dense": observed < 200 m vs risk >= 70; "fog": observed < 1 km vs
    risk >= 45) count hits, misses, false alarms and correct negatives, per station and
    pooled. This is a small sample (a few stations, one or two days): it shows how the
    index behaved, it does not prove skill."""
    result = {"events": {key: {"observed_below_m": m, "risk_at_least": r} for key, m, r in VERIFY_EVENTS},
              "stations": [], "pooled": {}}
    pooled = {key: [0, 0, 0, 0] for key, _, _ in VERIFY_EVENTS}
    for obs in observations:
        row = obs["segment"]
        station = {"station": obs["station"], "name": obs["name"]}
        for key, metres, threshold in VERIFY_EVENTS:
            counts = [0, 0, 0, 0]  # hits, misses, false alarms, correct negatives
            for i, seen in enumerate(obs["visibility_m"]):
                risk = grid["risk"][row][i] if i < len(grid["risk"][row]) else None
                if seen is None or risk is None:
                    continue
                observed, flagged = seen < metres, risk >= threshold
                counts[0 if observed and flagged else 1 if observed else 2 if flagged else 3] += 1
            station[key] = _scores(*counts)
            pooled[key] = [a + b for a, b in zip(pooled[key], counts)]
        result["stations"].append(station)
    result["pooled"] = {key: _scores(*counts) for key, counts in pooled.items()}
    return result
