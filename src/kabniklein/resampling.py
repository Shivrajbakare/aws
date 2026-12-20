"""Uncertainty for hourly verification scores whose hours are not independent.

Fog persists: in the two-winter backtest, an hour's observed fog state correlates 0.83 with the
next hour's, and 883 fog hours make up only 134 separate fog events. Tests and intervals that treat
every hour as an independent trial (Wilson, McNemar on hours) therefore overstate the evidence.

This module resamples whole *station-nights* instead (12:00 to 12:00 IST, so a night's fog episode is
never cut in two), optionally in blocks of consecutive nights to keep multi-day fog spells
together. Model A and Model B are always resampled together, so comparisons stay paired.

Pure Python, seeded, deterministic."""
import datetime as dt
import math
import random

IST_OFFSET = dt.timedelta(hours=5, minutes=30)
DEFAULT_SEED = 2026
DEFAULT_REPLICATES = 2000


def night_of(valid_utc):
    """The station-night an hour belongs to: the IST date of the evening it starts on (noon-to-noon)."""
    moment = dt.datetime.fromisoformat(valid_utc[:16]) + IST_OFFSET - dt.timedelta(hours=12)
    return moment.date().isoformat()


def tally(pairs, specs):
    """Flattened confusion counts [tp, fp, fn, tn] for each spec (field, risk_at_least, below_m)."""
    out = [0] * (4 * len(specs))
    for p in pairs:
        seen_vis = p["obs_vis_m"]
        for i, (field, threshold, below) in enumerate(specs):
            value = p.get(field)
            said = value is not None and value >= threshold
            seen = seen_vis < below
            out[4 * i + (0 if seen and said else 2 if seen else 1 if said else 3)] += 1
    return out


def _quantile(sorted_values, q):
    if not sorted_values:
        return None
    pos = q * (len(sorted_values) - 1)
    lo = math.floor(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo)


def night_tallies(pairs, specs):
    """{station: [(night, counts), ...]} sorted by night. Only nights with scored hours appear."""
    groups = {}
    for p in pairs:
        groups.setdefault(p["station"], {}).setdefault(night_of(p["valid_utc"]), []).append(p)
    return {station: [(night, tally(rows, specs)) for night, rows in sorted(nights.items())]
            for station, nights in groups.items()}


def block_bootstrap(pairs, specs, statistic, replicates=DEFAULT_REPLICATES, block_nights=1, seed=DEFAULT_SEED):
    """Percentile 95% intervals for every value `statistic(counts)` returns.

    Resampling is stratified by station (each station keeps its own number of nights) and draws
    circular blocks of `block_nights` consecutive nights. block_nights=1 is a station-night cluster
    bootstrap. Returns {name: {"estimate", "ci95", "se", "replicates"}} where estimate is computed
    on the real data. Values the statistic leaves undefined (None) in a replicate are skipped and the
    number of valid replicates is reported."""
    by_station = night_tallies(pairs, specs)
    width = 4 * len(specs)
    actual = [0] * width
    for nights in by_station.values():
        for _, counts in nights:
            actual = [a + c for a, c in zip(actual, counts)]
    estimate = statistic(actual)
    rng = random.Random(seed)
    draws = {name: [] for name in estimate}
    stations = sorted(by_station)
    for _ in range(replicates):
        total = [0] * width
        for station in stations:
            nights = by_station[station]
            n = len(nights)
            taken = 0
            while taken < n:
                start = rng.randrange(n)
                for k in range(min(block_nights, n - taken)):
                    counts = nights[(start + k) % n][1]
                    for j in range(width):
                        total[j] += counts[j]
                    taken += 1
        for name, value in statistic(total).items():
            if value is not None:
                draws[name].append(value)
    out = {}
    for name, value in estimate.items():
        values = sorted(draws[name])
        mean = sum(values) / len(values) if values else None
        se = math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1)) if len(values) > 1 else None
        out[name] = {"estimate": value,
                     "ci95": None if not values else [round(_quantile(values, 0.025), 4), round(_quantile(values, 0.975), 4)],
                     "se": None if se is None else round(se, 4), "replicates": len(values)}
    return out


def rates(counts, offset=0):
    """Recall, precision, F1, false-alarm rate (FPR) and miss rate from one [tp, fp, fn, tn] slice."""
    tp, fp, fn, tn = counts[offset:offset + 4]
    recall = tp / (tp + fn) if tp + fn else None
    precision = tp / (tp + fp) if tp + fp else None
    f1 = 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None
    fpr = fp / (fp + tn) if fp + tn else None
    return {"recall": recall, "precision": precision, "f1": f1, "fpr": fpr, "miss_rate": None if recall is None else 1 - recall}


def paired_statistic(counts):
    """For specs [(A...), (B...)]: each model's rates and the difference B - A."""
    a, b = rates(counts, 0), rates(counts, 4)
    out = {}
    for name in a:
        out[f"A_{name}"] = a[name]
        out[f"B_{name}"] = b[name]
        out[f"diff_{name}"] = None if a[name] is None or b[name] is None else b[name] - a[name]
    return out


def events(pairs, below_m, max_gap_h=2):
    """Separate observed events: runs of hours under `below_m` at one station, merging runs split by
    at most `max_gap_h` hours (a missing report or a brief lift). Returns a list of
    {station, start, end, hours}."""
    out = []
    by_station = {}
    for p in pairs:
        if p.get("obs_vis_m") is not None and p["obs_vis_m"] < below_m:
            by_station.setdefault(p["station"], []).append(dt.datetime.fromisoformat(p["valid_utc"][:16]))
    for station, hours in sorted(by_station.items()):
        hours.sort()
        start = end = hours[0]
        count = 1
        for h in hours[1:]:
            if h - end <= dt.timedelta(hours=max_gap_h + 1):
                end, count = h, count + 1
            else:
                out.append({"station": station, "start": start.isoformat(), "end": end.isoformat(), "hours": count})
                start = end = h
                count = 1
        out.append({"station": station, "start": start.isoformat(), "end": end.isoformat(), "hours": count})
    return out


def lag1_autocorrelation(pairs, indicator):
    """Correlation of indicator(hour) with indicator(next hour) over consecutive hours at each station."""
    rows = {}
    for p in pairs:
        rows.setdefault(p["station"], []).append(p)
    xs, ys = [], []
    for station_rows in rows.values():
        station_rows.sort(key=lambda p: p["valid_utc"])
        for a, b in zip(station_rows, station_rows[1:]):
            gap = dt.datetime.fromisoformat(b["valid_utc"][:16]) - dt.datetime.fromisoformat(a["valid_utc"][:16])
            if gap == dt.timedelta(hours=1):
                xs.append(1.0 if indicator(a) else 0.0)
                ys.append(1.0 if indicator(b) else 0.0)
    if len(xs) < 3:
        return None
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
    return None if den == 0 else num / den


def design_effect(bootstrap_se, rate, n):
    """How much wider the clustered standard error is than an independent-hours one, squared.
    Effective sample size = n / design effect."""
    if bootstrap_se is None or rate is None or n == 0 or rate in (0, 1):
        return None
    iid_se = math.sqrt(rate * (1 - rate) / n)
    return (bootstrap_se / iid_se) ** 2
