"""Experimental re-scoring of archived forecast hours: component ablation, threshold sweeps and
score calibration. Nothing here changes what the app shows; production scoring stays in model.py.

Every variant re-scores the inputs stored with each pair (forecast visibility, temperature, dew
point, wind, IST hour) the way model.build_grid does, with individual components switched off.
The full variant reproduces build_grid's stored risk exactly (tested), which is what makes the
ablation trustworthy."""
import datetime as dt

from . import model

# Components of Model B, exactly as model.build_grid combines them:
#   saturation  physics factor from dew-point depression (temperature - dew point)
#   calm        physics factor from wind speed
#   tod         physics factor for time of day (IST)
#   weight      physics counts at PHYSICS_WEIGHT (0.85) against visibility risk
#   persistence during 06-14 IST, risk may fall by at most 20% per hour
#   floor       hours flagged uncertain are floored at 25 (below both event thresholds)
VARIANTS = {
    "A": {"label": "Model A: forecast visibility only", "visibility": True},
    "A+dewpoint": {"label": "A + dew-point saturation", "visibility": True, "saturation": True},
    "A+dewpoint+wind": {"label": "A + saturation × calm wind", "visibility": True, "saturation": True, "calm": True},
    "A+dewpoint+time": {"label": "A + saturation × time of day", "visibility": True, "saturation": True, "tod": True},
    "A+physics": {"label": "A + full physics (no persistence)", "visibility": True, "saturation": True, "calm": True, "tod": True},
    "A+persistence": {"label": "A + morning persistence (no physics)", "visibility": True, "persistence": True},
    "B-wind": {"label": "Model B without the wind factor", "visibility": True, "saturation": True, "tod": True, "persistence": True, "floor": True},
    "B-time": {"label": "Model B without the time-of-day factor", "visibility": True, "saturation": True, "calm": True, "persistence": True, "floor": True},
    "B-persistence": {"label": "Model B without persistence", "visibility": True, "saturation": True, "calm": True, "tod": True, "floor": True},
    "B": {"label": "Model B: full model (production)", "visibility": True, "saturation": True, "calm": True, "tod": True, "persistence": True, "floor": True},
    "physics-only": {"label": "Physics only (no forecast visibility)", "saturation": True, "calm": True, "tod": True},
}
SATURATION = [(0.5, 1.0), (1.5, 0.75), (2.5, 0.45), (4.0, 0.1), (6.0, 0.0)]
CALM = [(5, 1.0), (10, 0.7), (15, 0.4), (25, 0.1)]
TOD = {10: 0.8, 11: 0.6, 12: 0.3, 13: 0.3, 14: 0.3, 15: 0.3, 16: 0.5, 17: 0.5}


def _ist_hour(valid_utc):
    return (dt.datetime.fromisoformat(valid_utc[:16]) + dt.timedelta(hours=5, minutes=30)).hour


def _physics(p, hour, flags):
    if not flags.get("saturation") or None in (p.get("temp_c"), p.get("dew_c")):
        return None
    value = 100 * model._interp(p["temp_c"] - p["dew_c"], SATURATION)
    if flags.get("calm"):
        if p.get("wind_kmh") is None:
            return None
        value *= model._interp(p["wind_kmh"], CALM)
    if flags.get("tod"):
        value *= TOD.get(hour, 1.0 if hour < 10 else 0.8)
    return value


def score_variant(pairs, name, weight=model.PHYSICS_WEIGHT):
    """Scores for `pairs` under one variant, in the same order. Persistence carries from one hour to
    the next only within one forecast (same station and retrieval) and only across consecutive hours,
    as in build_grid's continuous hourly series. Pass every pair of a forecast, scored or not, so the
    persistence chain is not broken by an hour that lacks an observation."""
    flags = VARIANTS[name]
    order = sorted(range(len(pairs)), key=lambda i: (pairs[i]["station"], str(pairs[i].get("retrieved_at")), pairs[i]["valid_utc"]))
    out = [None] * len(pairs)
    previous, previous_key, previous_time = None, None, None
    for i in order:
        p = pairs[i]
        key = (p["station"], p.get("retrieved_at"))
        when = dt.datetime.fromisoformat(p["valid_utc"][:16])
        if key != previous_key or previous_time is None or when - previous_time != dt.timedelta(hours=1):
            previous = None
        hour = _ist_hour(p["valid_utc"])
        vr = model.visibility_risk(p.get("fc_vis_m")) if flags.get("visibility") else None
        pr = _physics(p, hour, flags)
        parts = [x for x in (vr, None if pr is None else weight * pr) if x is not None]
        raw = max(parts) if parts else None
        if flags.get("persistence") and raw is not None and previous is not None and hour in model.BURN_OFF_HOURS:
            raw = max(raw, previous * model.PERSISTENCE)
        if flags.get("floor") and raw is not None:
            full_pr = model.physics_risk(p.get("temp_c"), p.get("dew_c"), p.get("wind_kmh"), hour)
            full_vr = model.visibility_risk(p.get("fc_vis_m"))
            if full_vr is None or full_pr is None or abs(full_vr - full_pr) >= model.DISAGREEMENT:
                raw = max(raw, model.UNCERTAIN_FLOOR)
        out[i] = None if raw is None else (round(raw) if name == "B" or flags.get("floor") else round(raw, 1))
        previous, previous_key, previous_time = raw, key, when
    return out


def confusion(scores, observed, threshold):
    tp = fp = fn = tn = 0
    for s, seen in zip(scores, observed):
        said = s is not None and s >= threshold
        if seen and said:
            tp += 1
        elif seen:
            fn += 1
        elif said:
            fp += 1
        else:
            tn += 1
    return tp, fp, fn, tn


def summarize(tp, fp, fn, tn):
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "recall": tp / (tp + fn) if tp + fn else None,
            "precision": tp / (tp + fp) if tp + fp else None,
            "f1": 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None,
            "fpr": fp / (fp + tn) if fp + tn else None,
            "fnr": fn / (tp + fn) if tp + fn else None}


def sweep(scores, observed, thresholds=range(5, 100, 5)):
    """Precision, recall, F1 and false-positive rate at each threshold."""
    return [{"threshold": t, **summarize(*confusion(scores, observed, t))} for t in thresholds]


def average_precision(scores, observed):
    """Area under the precision-recall curve (step-wise, ties grouped). Threshold-free:
    it measures how well a score ranks fog hours above other hours, whatever the cut-off."""
    pairs = sorted(((s if s is not None else -1, bool(o)) for s, o in zip(scores, observed)), key=lambda x: -x[0])
    positives = sum(o for _, o in pairs)
    if not positives:
        return None
    ap, tp, fp, i, last_recall = 0.0, 0, 0, 0, 0.0
    while i < len(pairs):
        j = i
        while j < len(pairs) and pairs[j][0] == pairs[i][0]:
            tp += pairs[j][1]
            fp += not pairs[j][1]
            j += 1
        recall = tp / positives
        ap += (recall - last_recall) * (tp / (tp + fp))
        last_recall, i = recall, j
    return ap


def choose_threshold(scores, observed, rule, thresholds=range(5, 100, 1), min_recall=0.6):
    """Pick a threshold on development data only.
    rule 'f1': maximise F1. rule 'precision_at_recall': highest precision with recall >= min_recall."""
    best, best_key = None, None
    for row in sweep(scores, observed, thresholds):
        if rule == "f1":
            key = row["f1"] if row["f1"] is not None else -1
        else:
            if row["recall"] is None or row["recall"] < min_recall or row["precision"] is None:
                continue
            key = row["precision"]
        if best_key is None or key > best_key:
            best, best_key = row, key
    return best


def reliability(scores, observed, edges=(0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 101)):
    """Observed event frequency in each score bin. This is a description of the score, not a
    claim that it is a probability."""
    rows = []
    for lo, hi in zip(edges, edges[1:]):
        inside = [o for s, o in zip(scores, observed) if s is not None and lo <= s < hi]
        rows.append({"from": lo, "to": min(hi, 100), "n": len(inside),
                     "observed_frequency": sum(inside) / len(inside) if inside else None})
    return rows


def fit_binned_probability(scores, observed, edges=(0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 101), prior=1.0):
    """A histogram calibration fitted on development data: P(event | score bin), with a light
    pull towards the overall rate (prior pseudo-counts) so sparse bins are not 0 or 1."""
    base = sum(observed) / len(observed)
    table = []
    for lo, hi in zip(edges, edges[1:]):
        inside = [o for s, o in zip(scores, observed) if s is not None and lo <= s < hi]
        weight = len(inside) + prior
        table.append((lo, hi, (sum(inside) + prior * base) / weight if weight else base))
    return table


def apply_probability(table, score):
    if score is None:
        return None
    for lo, hi, p in table:
        if lo <= score < hi:
            return p
    return table[-1][2]


def brier(probabilities, observed):
    rows = [(p, o) for p, o in zip(probabilities, observed) if p is not None]
    return sum((p - o) ** 2 for p, o in rows) / len(rows) if rows else None


def expected_calibration_error(probabilities, observed, bins=10):
    rows = [(p, o) for p, o in zip(probabilities, observed) if p is not None]
    total = 0.0
    for b in range(bins):
        inside = [(p, o) for p, o in rows if b / bins <= p < (b + 1) / bins or (b == bins - 1 and p == 1)]
        if inside:
            total += len(inside) / len(rows) * abs(sum(p for p, _ in inside) / len(inside) - sum(o for _, o in inside) / len(inside))
    return total


def split_by_night(pairs, boundaries):
    """Chronological split on station-nights (noon-to-noon IST, so a fog night is never split).
    boundaries: {name: (first_night, last_night)} as ISO dates, inclusive. Each pair lands in at
    most one part; ValueError if the parts overlap."""
    from .resampling import night_of

    spans = sorted(boundaries.items(), key=lambda kv: kv[1][0])
    for (_, (_, end)), (_, (start, _)) in zip(spans, spans[1:]):
        if start <= end:
            raise ValueError("Split periods overlap.")
    out = {name: [] for name in boundaries}
    for p in pairs:
        night = night_of(p["valid_utc"])
        for name, (start, end) in boundaries.items():
            if start <= night <= end:
                out[name].append(p)
                break
    return out
