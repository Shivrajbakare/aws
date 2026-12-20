"""Forecast verification: how the risk index compared with what airport sensors measured.

Input is a list of pairs (see archive.pair_row): one forecast hour at one station plus the METAR
report matched to it. Pure functions: no I/O, so every number here is reproducible in tests.

Ground rules (see FOG_VALIDATION_METHODOLOGY.md):
- A pair without a usable observation is reported as missing. It is never scored, and never
  counted as a correct "no fog".
- Visibility errors compare forecast visibility with observed visibility. They are never derived
  from the risk score.
- A risk score is not a probability, so no Brier score is computed for it.
- Model A (visibility-only baseline) and Model B (full model) are scored on exactly the same
  hours, with the same thresholds.
- Every rate comes with its sample size. Headline rates and the A/B differences get a 95%
  night-block bootstrap interval (clustered_uncertainty): fog hours are not independent, so the
  per-rate Wilson interval (still in "ci95") is too narrow and is kept only for breakdowns, labelled
  as assuming independent hours. Under MIN_EVENTS events, a rate is labelled a small sample."""
import math

from . import experiments, resampling

# Observed visibility classes (metres). "Dense" follows IMD; "fog" is the WMO 1 km definition.
OBS_CLASSES = (("dense", 0, 200), ("fog", 200, 1000), ("poor", 1000, 2000), ("clear", 2000, float("inf")))
# Events scored as yes/no: observed below `below_m` vs the model's score at least `risk_at_least`.
# 70 and 45 are the app's own "dense fog likely" and "fog likely" bands, unchanged.
EVENTS = {
    "fog": {"label": "Fog (observed under 1 km)", "below_m": 1000, "risk_at_least": 45},
    "dense": {"label": "Dense fog (observed under 200 m)", "below_m": 200, "risk_at_least": 70},
}
MODELS = {
    "A": {"field": "vis_risk", "label": "Model A: forecast visibility only (baseline)"},
    "B": {"field": "risk", "label": "Model B: full model (visibility + dew point, wind, persistence)"},
}
VIS_CAP_M = 10000      # METAR reports 9999 for "10 km or more"; cap both sides there
MIN_PAIRS = 24         # fewer scored hours than this: no headline numbers at all
MIN_EVENTS = 10        # fewer observed events than this: rates are labelled "small sample"
MIN_DISCORDANT = 10    # fewer A/B disagreements than this: no verdict on the difference
LEAD_BUCKETS = ((0, 3), (3, 6), (6, 12), (12, 24))
HEADLINE_MIN_LEAD_H = 1
TIME_BUCKETS = tuple((h, h + 3) for h in range(0, 24, 3))
NO_DATA_MESSAGE = "Not enough validated observations yet."
BOOT_REPLICATES = 1000      # night-block bootstrap for the headline intervals (seeded)
BOOT_BLOCK_NIGHTS = 5       # consecutive station-nights per block; 1 when a station has under 15 nights
MIN_NIGHTS_FOR_INTERVAL = 10  # per station; below this no bootstrap interval is shown
MIN_INDEPENDENT_EVENTS = 10 # fewer separate fog spells than this: the comparison is labelled a small sample
SWEEP_THRESHOLDS = tuple(range(5, 100, 5))


def obs_class(vis_m):
    if vis_m is None:
        return None
    for key, lo, hi in OBS_CLASSES:
        if lo <= vis_m < hi:
            return key
    return None


def wilson(successes, n, z=1.96):
    """95% Wilson score interval for a proportion; None when n is 0."""
    if not n:
        return None
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return [round(max(0.0, centre - half), 3), round(min(1.0, centre + half), 3)]


def _rate(num, den):
    return {"value": round(num / den, 3) if den else None, "num": num, "den": den, "ci95": wilson(num, den)}


def confusion(tp, fp, fn, tn):
    """All the standard scores from a 2x2 table, each with its numerator and denominator."""
    n = tp + fp + fn + tn
    precision, recall = _rate(tp, tp + fp), _rate(tp, tp + fn)
    f1 = None
    if precision["value"] is not None and recall["value"] is not None and precision["value"] + recall["value"] > 0:
        f1 = round(2 * tp / (2 * tp + fp + fn), 3)
    elif tp + fp + fn:
        f1 = 0.0
    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": tn, "n": n, "events": tp + fn,
        "accuracy": _rate(tp + tn, n), "precision": precision, "recall": recall, "f1": f1,
        "specificity": _rate(tn, tn + fp),
        "false_alarm_rate": _rate(fp, fp + tn),      # FPR: of the clear hours, how many we flagged
        "miss_rate": _rate(fn, tp + fn),             # FNR: of the fog hours, how many we missed
        "false_alarm_ratio": _rate(fp, tp + fp),     # FAR: of our warnings, how many were wrong
        "csi": _rate(tp, tp + fp + fn),
        "small_sample": tp + fn < MIN_EVENTS,
    }


def _observed(p, event):
    return p["obs_vis_m"] < EVENTS[event]["below_m"]


def _flagged(p, model, event):
    value = p.get(MODELS[model]["field"])
    return value is not None and value >= EVENTS[event]["risk_at_least"]


def scored(pairs):
    """Pairs with a usable observation and both model scores: the only ones that count."""
    return [p for p in pairs if p.get("obs_status") == "ok" and p.get("obs_vis_m") is not None
            and p.get("vis_risk") is not None and p.get("risk") is not None]


def table(pairs, model, event):
    tp = fp = fn = tn = 0
    for p in pairs:
        seen, said = _observed(p, event), _flagged(p, model, event)
        if seen and said:
            tp += 1
        elif seen:
            fn += 1
        elif said:
            fp += 1
        else:
            tn += 1
    return confusion(tp, fp, fn, tn)


def _binomial_two_sided(k, n):
    """Exact two-sided p-value for k successes in n trials at p = 0.5 (McNemar's exact test)."""
    if n == 0:
        return 1.0
    k = min(k, n - k)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def _paired_test(b_only, a_only):
    """Exact McNemar test on the hours where exactly one model said yes."""
    n = b_only + a_only
    p_value = _binomial_two_sided(b_only, n)
    if n < MIN_DISCORDANT:
        verdict = "too_few_disagreements"
    elif p_value >= 0.05:
        verdict = "no_clear_difference"
    else:
        verdict = "b_more" if b_only > a_only else "a_more"
    return {"b_only": b_only, "a_only": a_only, "disagreements": n, "mcnemar_p": round(p_value, 4), "verdict": verdict}


def compare(pairs, event):
    """Model A vs Model B on the same hours, as two separate questions, because a single
    "accuracy" verdict would just reward whichever model warns less (most hours are clear):
      detection    - in hours the event happened, does one model catch it more often?
      false_alarms - in hours it did not, does one model cry wolf more often?
    Only hours where the models disagree can separate them."""
    caught = {"A": 0, "B": 0}
    alarm = {"A": 0, "B": 0}
    for p in pairs:
        a, b = _flagged(p, "A", event), _flagged(p, "B", event)
        if a == b:
            continue
        bucket = caught if _observed(p, event) else alarm
        bucket["B" if b else "A"] += 1
    return {"detection": _paired_test(caught["B"], caught["A"]),
            "false_alarms": _paired_test(alarm["B"], alarm["A"])}


def false_alarms_by_observed(pairs, model, event):
    """What the airport actually saw in the hours a model warned and the event did not happen."""
    counts = {}
    for p in pairs:
        if _flagged(p, model, event) and not _observed(p, event):
            cls = obs_class(p["obs_vis_m"])
            counts[cls] = counts.get(cls, 0) + 1
    return counts


def _capped(v):
    return min(v, VIS_CAP_M)


def visibility_errors(pairs):
    """Forecast visibility against observed, both capped at 10 km. Bias > 0: forecast too clear."""
    rows = [(_capped(p["fc_vis_m"]), _capped(p["obs_vis_m"])) for p in pairs if p.get("fc_vis_m") is not None]
    if not rows:
        return {"n": 0}
    errors = [f - o for f, o in rows]
    within2 = sum(1 for f, o in rows if max(f, 1) / max(o, 1) <= 2 and max(o, 1) / max(f, 1) <= 2)
    return {
        "n": len(rows),
        "mae_m": round(sum(abs(e) for e in errors) / len(rows)),
        "rmse_m": round(math.sqrt(sum(e * e for e in errors) / len(rows))),
        "bias_m": round(sum(errors) / len(rows)),
        "within_factor_2": _rate(within2, len(rows)),
        "median_forecast_m": _median([f for f, _ in rows]),
        "median_observed_m": _median([o for _, o in rows]),
    }


def _median(values):
    s = sorted(values)
    if not s:
        return None
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else round((s[mid - 1] + s[mid]) / 2)


def select_headline(pairs, min_lead=HEADLINE_MIN_LEAD_H):
    """One pair per station-hour. For archived live forecasts (several per hour, one per retrieval),
    take the latest forecast made at least `min_lead` hours ahead: what a traveller checking
    the app an hour before leaving would have seen. Pairs without a lead time (backtest, replay)
    are already one per hour. Exact duplicates are dropped first."""
    seen, best = set(), {}
    for p in pairs:
        ident = (p["station"], p["valid_utc"], p.get("retrieved_at"))
        if ident in seen:
            continue
        seen.add(ident)
        lead = p.get("lead_h")
        if lead is not None and lead < min_lead:
            continue
        key = (p["station"], p["valid_utc"])
        current = best.get(key)
        if current is None or (lead is not None and (current.get("lead_h") is None or lead < current["lead_h"])):
            best[key] = p
    return sorted(best.values(), key=lambda p: (p["valid_utc"], p["station"]))


def _bucket_pairs(pairs, lo, hi):
    """Within one lead bucket, one pair per station-hour: the shortest lead in the bucket."""
    inside = [p for p in pairs if p.get("lead_h") is not None and lo <= p["lead_h"] < hi]
    return select_headline(inside, min_lead=0)


def _event_summary(pairs):
    return {model: {event: table(pairs, model, event) for event in EVENTS} for model in MODELS}


def _wx_breakdown(pairs):
    """What the airport reported when visibility was under 1 km: fog, mist, haze or smoke."""
    counts = {}
    for p in pairs:
        if p["obs_vis_m"] >= 1000:
            continue
        codes = " ".join(p.get("obs_wx") or [])
        kind = ("fog" if "FG" in codes else "mist" if "BR" in codes else "smoke" if "FU" in codes
                else "haze" if "HZ" in codes else "none reported")
        counts[kind] = counts.get(kind, 0) + 1
    return counts


def failures(pairs, limit=60):
    """The hours the full model got wrong, worst first: missed dense fog, missed fog, false alarms."""
    rows = []
    for p in pairs:
        cls = obs_class(p["obs_vis_m"])
        risk = p["risk"]
        if cls == "dense" and risk < EVENTS["dense"]["risk_at_least"]:
            kind, rank = "missed_dense", 0
        elif cls in ("dense", "fog") and risk < EVENTS["fog"]["risk_at_least"]:
            kind, rank = "missed_fog", 1
        elif cls in ("poor", "clear") and risk >= EVENTS["dense"]["risk_at_least"]:
            kind, rank = "false_alarm_dense", 2
        elif cls in ("poor", "clear") and risk >= EVENTS["fog"]["risk_at_least"]:
            kind, rank = "false_alarm_fog", 3
        else:
            continue
        rows.append((rank, -abs(risk - (100 if rank < 2 else 0)), {
            "kind": kind, "station": p["station"], "valid_utc": p["valid_utc"], "ist_hour": p["ist_hour"],
            "lead_h": p.get("lead_h"), "observed_m": p["obs_vis_m"], "observed_class": cls,
            "wx": p.get("obs_wx") or [], "metar": p.get("obs_raw"), "forecast_m": p.get("fc_vis_m"),
            "risk": risk, "vis_risk": p["vis_risk"], "physics_risk": p.get("physics_risk"),
            "uncertain": p.get("uncertain"), "a_flagged": _flagged(p, "A", "fog"),
        }))
    rows.sort(key=lambda r: (r[0], r[1], r[2]["valid_utc"]))
    totals = {}
    for _, _, r in rows:
        totals[r["kind"]] = totals.get(r["kind"], 0) + 1
    return {"totals": totals, "items": [r for _, _, r in rows[:limit]], "shown": min(limit, len(rows))}


def _r(x, digits=3):
    return None if x is None else round(x, digits)


def _specs():
    return [(MODELS[m]["field"], EVENTS[e]["risk_at_least"], EVENTS[e]["below_m"]) for e in EVENTS for m in MODELS]


def clustered_uncertainty(pairs, replicates=BOOT_REPLICATES):
    """95% intervals that respect how fog behaves: hours within a night, and nights within a spell,
    are not independent (STATISTICAL_AUDIT_REPORT.md). Station-nights (noon to noon IST) are
    resampled in circular blocks of consecutive nights, separately per station, so the Wilson
    intervals' assumption of independent hours is not needed. Seeded: the same data always gives
    the same intervals. Differences are paired (same resampled nights for both models)."""
    nights = {}
    for p in pairs:
        nights.setdefault(p["station"], set()).add(resampling.night_of(p["valid_utc"]))
    fewest = min((len(v) for v in nights.values()), default=0)
    if fewest < MIN_NIGHTS_FOR_INTERVAL:
        return {"available": False, "station_nights": sum(len(v) for v in nights.values()),
                "reason": f"Fewer than {MIN_NIGHTS_FOR_INTERVAL} nights at a station: too few independent nights for a "
                          "trustworthy interval. Treat every rate here as a rough indication."}
    block = BOOT_BLOCK_NIGHTS if fewest >= 3 * BOOT_BLOCK_NIGHTS else 1
    keys = [(e, m) for e in EVENTS for m in MODELS]

    def statistic(counts):
        out = {}
        for i, (e, m) in enumerate(keys):
            for k, v in resampling.rates(counts, 4 * i).items():
                out[f"{m}|{e}|{k}"] = v
        for e in EVENTS:
            for k in ("recall", "precision", "f1", "fpr"):
                a, b = out[f"A|{e}|{k}"], out[f"B|{e}|{k}"]
                out[f"diff|{e}|{k}"] = None if a is None or b is None else b - a
        return out
    boot = resampling.block_bootstrap(pairs, _specs(), statistic, replicates=replicates, block_nights=block)
    out: dict = {"available": True, "method": "night-block bootstrap", "block_nights": block, "replicates": replicates, "seed": resampling.DEFAULT_SEED,
           "station_nights": sum(len(v) for v in nights.values()), "A": {}, "B": {}, "difference": {}}
    for name, v in boot.items():
        who, e, k = name.split("|")
        if k == "miss_rate":
            continue
        slot = out["difference" if who == "diff" else who].setdefault(e, {})
        slot[k] = {"estimate": _r(v["estimate"]), "ci95": [_r(x) for x in v["ci95"]] if v["ci95"] else None, "se": _r(v["se"], 4)}
    for e in EVENTS:
        for k, d in out["difference"].get(e, {}).items():
            lo_hi = d["ci95"]
            d["verdict"] = ("unclear" if lo_hi is None or lo_hi[0] <= 0 <= lo_hi[1] else "b_higher" if lo_hi[0] > 0 else "a_higher")
    return out


def warning_overlap(pairs, event):
    """Hours where only one model warned. Model B's score is max(visibility risk, physics), so
    whenever A warns, B warns too: B's extra detections are then guaranteed by construction, and an
    hourly test of "B detects more" carries no information. This makes that visible."""
    a_only = b_only = 0
    for p in pairs:
        a, b = _flagged(p, "A", event), _flagged(p, "B", event)
        a_only += a and not b
        b_only += b and not a
    return {"a_only_warnings": a_only, "b_only_warnings": b_only, "b_contains_a": a_only == 0}


def independent_events(pairs):
    """Fog is counted in hours, but hours come in spells. A spell (event) is a run of observed hours
    below the threshold at one station; lifts of up to 2 hours are bridged."""
    out = {}
    for e, spec in EVENTS.items():
        runs = resampling.events(pairs, spec["below_m"], max_gap_h=2)
        hours = sorted(r["hours"] for r in runs)
        by_station = {}
        for r in runs:
            by_station[r["station"]] = by_station.get(r["station"], 0) + 1
        out[e] = {"events": len(runs), "by_station": by_station, "hours": sum(1 for p in pairs if _observed(p, e)),
                  "median_event_hours": _median(hours), "longest_event_hours": hours[-1] if hours else None,
                  "small_sample": len(runs) < MIN_INDEPENDENT_EVENTS}
    return out


def threshold_sensitivity(pairs):
    """Precision, recall and false-positive rate of both models at every threshold from 5 to 95.
    Descriptive only: the production thresholds (45, 70) were not chosen from this curve, and a
    threshold read off it is tuned on the same data it is shown on."""
    out = {}
    for e, spec in EVENTS.items():
        observed = [_observed(p, e) for p in pairs]
        out[e] = {"current": spec["risk_at_least"], "models": {}}
        for m, info in MODELS.items():
            scores = [p.get(info["field"]) for p in pairs]
            rows = experiments.sweep(scores, observed, SWEEP_THRESHOLDS)
            out[e]["models"][m] = {
                "average_precision": _r(experiments.average_precision(scores, observed)),
                "rows": [{"threshold": r["threshold"], "tp": r["tp"], "fp": r["fp"], "recall": _r(r["recall"]),
                          "precision": _r(r["precision"]), "fpr": _r(r["fpr"], 4), "f1": _r(r["f1"])} for r in rows],
            }
        out[e]["base_rate"] = _r(sum(observed) / len(observed), 4) if observed else None
    return out


ABLATION_VARIANTS = ("A", "A+persistence", "A+physics", "B-wind", "B-time", "B-persistence", "B", "physics-only")


def ablation(all_pairs, headline):
    """Model B's components switched off one at a time, re-scored offline from the inputs stored
    with each pair (experiments.score_variant reproduces production Model B exactly). Exploratory:
    these are the same hours the model was built and judged on. Nothing here changes production."""
    usable = [p for p in headline if None not in (p.get("temp_c"), p.get("dew_c"), p.get("wind_kmh"), p.get("fc_vis_m"))]
    if not headline or len(usable) < 0.9 * len(headline):
        return {"available": False,
                "reason": "This source does not store the forecast inputs (temperature, dew point, wind) needed to re-score the model."}
    wanted = {id(p) for p in headline}
    variants = []
    for name in ABLATION_VARIANTS:
        scores = {id(p): s for p, s in zip(all_pairs, experiments.score_variant(all_pairs, name)) if id(p) in wanted}
        row: dict = {"name": name, "label": experiments.VARIANTS[name]["label"]}
        for e, spec in EVENTS.items():
            s = [scores.get(id(p)) for p in headline]
            o = [_observed(p, e) for p in headline]
            t = experiments.summarize(*experiments.confusion(s, o, spec["risk_at_least"]))
            row[e] = {k: (_r(v) if isinstance(v, float) else v) for k, v in t.items() if k in ("tp", "fp", "fn", "recall", "precision", "f1", "fpr")}
            row[e]["average_precision"] = _r(experiments.average_precision(s, o))
        variants.append(row)
    return {"available": True, "variants": variants, "exploratory": True,
            "note": "Exploratory: scored on the same hours the components were designed and judged on. "
                    "MODEL_ABLATION_REPORT.md has the intervals and the held-out check."}


SERIES_FIELDS = ("valid_utc", "station", "forecast_m", "observed_m", "risk_a", "risk_b", "uncertain", "wx")


def _series(pairs):
    """Hour-by-hour values for the charts, as compact rows (field names in SERIES_FIELDS)."""
    return {"fields": SERIES_FIELDS,
            "rows": [[p["valid_utc"], p["station"], p.get("fc_vis_m"), p["obs_vis_m"], p["vis_risk"], p["risk"],
                      bool(p.get("uncertain")), " ".join(p.get("obs_wx") or [])] for p in pairs]}


def _brief(pairs):
    """Per-group numbers for the station, time-of-day and lead-time breakdowns."""
    ok = scored(pairs)
    out: dict = {"n": len(ok), "fog_hours": sum(1 for p in ok if _observed(p, "fog")),
           "dense_hours": sum(1 for p in ok if _observed(p, "dense"))}
    if ok:
        out["models"] = {m: {e: table(ok, m, e) for e in EVENTS} for m in MODELS}
        out["visibility"] = visibility_errors(ok)
    return out


def evaluate(pairs, stations_meta=None):
    """Everything the dashboard shows, from one list of pairs already filtered to a source,
    station set and period."""
    headline = select_headline(pairs)
    ok = scored(headline)
    missing = sum(1 for p in headline if p.get("obs_status") != "ok")
    unusable = len(headline) - missing - len(ok)  # observed, but a forecast field is missing
    period = [headline[0]["valid_utc"], headline[-1]["valid_utc"]] if headline else None
    result: dict = {
        "period": period,
        "coverage": {"station_hours": len(headline), "scored": len(ok), "no_observation": missing,
                     "unusable": unusable, "stations": sorted({p["station"] for p in headline}),
                     "model_versions": sorted({p.get("model_version") or "unknown" for p in headline})},
        "thresholds": {"events": EVENTS, "observed_classes": [[k, lo, None if hi == float("inf") else hi] for k, lo, hi in OBS_CLASSES],
                       "models": MODELS, "min_events": MIN_EVENTS, "min_pairs": MIN_PAIRS},
        "brier": {"applicable": False, "reason": "The risk index is a 0-100 score, not a calibrated probability, so a Brier score would be meaningless."},
    }
    if len(ok) < MIN_PAIRS:
        result.update(status="insufficient", message=NO_DATA_MESSAGE)
        return result
    classes = {k: sum(1 for p in ok if obs_class(p["obs_vis_m"]) == k) for k, _, _ in OBS_CLASSES}
    result.update(
        status="ok",
        observed_classes=classes,
        wx_under_1km=_wx_breakdown(ok),
        visibility=visibility_errors(ok),
        visibility_in_fog=visibility_errors([p for p in ok if p["obs_vis_m"] < 1000]),
        models=_event_summary(ok),
        uncertainty=clustered_uncertainty(ok),
        independent_events=independent_events(ok),
        comparison={event: {**compare(ok, event), **warning_overlap(ok, event),
                            "hourly_test_note": "The hourly McNemar counts assume independent hours; fog hours are strongly "
                                                "correlated, so they are shown as counts only and not used as evidence."}
                    for event in EVENTS},
        sensitivity=threshold_sensitivity(ok),
        ablation=ablation(pairs, ok),
        false_alarm_observed={m: {e: false_alarms_by_observed(ok, m, e) for e in EVENTS} for m in MODELS},
        literal_dense={  # how often the forecast visibility itself went under 200 m in a dense-fog hour
            "dense_hours": classes["dense"],
            "forecast_under_200m": sum(1 for p in ok if p["obs_vis_m"] < 200 and p.get("fc_vis_m") is not None and p["fc_vis_m"] < 200),
        },
        stations={s: {**_brief([p for p in headline if p["station"] == s]), **((stations_meta or {}).get(s) or {})}
                  for s in result["coverage"]["stations"]},
        time_of_day=[{"from_ist": lo, "to_ist": hi, **_brief([p for p in headline if lo <= p["ist_hour"] < hi])}
                     for lo, hi in TIME_BUCKETS],
        lead_time=[{"from_h": lo, "to_h": hi, **_brief(_bucket_pairs(pairs, lo, hi))} for lo, hi in LEAD_BUCKETS
                   if any(p.get("lead_h") is not None and lo <= p["lead_h"] < hi for p in pairs)],
        failures=failures(ok),
        series=_series(ok),
    )
    return result
