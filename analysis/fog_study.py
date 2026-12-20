"""The fog model study: statistical audit, visibility-bias analysis, component ablation, threshold
sensitivity with a chronological split, calibration, and the forecast-source comparison.

Research code, not deployed. Every number in STATISTICAL_AUDIT_REPORT.md, VISIBILITY_BIAS_ANALYSIS.md
and MODEL_ABLATION_REPORT.md comes from analysis/results/study_results.json written by this script.

Usage: python analysis/fog_study.py            (about 1-2 minutes; seeded, so reruns give identical numbers)
Inputs: src/kabniklein/data/backtest_pairs.json.gz, and analysis/data/sources.json.gz if present."""
import collections
import datetime as dt
import gzip
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
from kabniklein import evaluation, experiments as ex, model, observations, resampling as rs  # noqa: E402

BACKTEST = os.path.join(HERE, "..", "src", "kabniklein", "data", "backtest_pairs.json.gz")
SOURCES = os.path.join(HERE, "data", "sources.json.gz")
OUT = os.path.join(HERE, "results", "study_results.json")
REPS = 2000
BLOCK = 5            # primary: circular blocks of 5 station-nights (~ cube root of 155 nights per station)
AP_REPS = 400
EVENTS = {"fog": (1000, 45), "dense": (200, 70)}
# Pre-specified before any tuning (see MODEL_ABLATION_REPORT.md, "Split")
SPLIT = {"development": ("2025-11-15", "2026-01-15"), "test_late_winter": ("2026-01-16", "2026-02-28"),
         "test_next_winter": ("2026-11-01", "2026-12-17")}
WEIGHTS = (0.5, 0.6, 0.7, 0.85)


def r4(x):
    return None if x is None else round(x, 4)


def load():
    with gzip.open(BACKTEST, "rt", encoding="utf-8") as f:
        doc = json.load(f)
    pairs = doc["pairs"]
    for name in ex.VARIANTS:
        for p, s in zip(pairs, ex.score_variant(pairs, name)):
            p["v_" + name] = s
    return doc, pairs


def scored(pairs):
    return [p for p in pairs if p["obs_status"] == "ok" and p.get("obs_vis_m") is not None]


def boot(pairs, fields, event, block=BLOCK, reps=REPS):
    below, thr = EVENTS[event]
    specs = [(f, thr, below) for f in fields]

    def stat(c):
        out = {}
        for i, f in enumerate(fields):
            for k, v in rs.rates(c, 4 * i).items():
                out[f"{f}:{k}"] = v
        if len(fields) == 2:
            for k in ("recall", "precision", "f1", "fpr"):
                a, b = out[f"{fields[0]}:{k}"], out[f"{fields[1]}:{k}"]
                out[f"diff:{k}"] = None if a is None or b is None else b - a
        return out
    return rs.block_bootstrap(pairs, specs, stat, replicates=reps, block_nights=block)


def ap_boot(pairs, fields, below, reps=AP_REPS, block=BLOCK, seed=7):
    """Average precision for each field and the difference fields[1] - fields[0], night-block bootstrap."""
    import random
    by = {}
    for p in pairs:
        by.setdefault(p["station"], {}).setdefault(rs.night_of(p["valid_utc"]), []).append(p)
    nights = {s: [v for _, v in sorted(d.items())] for s, d in by.items()}

    def ap_of(rows):
        obs = [p["obs_vis_m"] < below for p in rows]
        return [ex.average_precision([p[f] for p in rows], obs) for f in fields]
    est = ap_of(pairs)
    rng = random.Random(seed)
    draws = []
    for _ in range(reps):
        rows = []
        for s in sorted(nights):
            n = len(nights[s])
            taken = 0
            while taken < n:
                start = rng.randrange(n)
                for k in range(min(block, n - taken)):
                    rows += nights[s][(start + k) % n]
                    taken += 1
        draws.append(ap_of(rows))

    def ci(vals):
        vals = sorted(vals)
        return [r4(vals[int(0.025 * (len(vals) - 1))]), r4(vals[int(0.975 * (len(vals) - 1))])]
    out = {f: {"estimate": r4(est[i]), "ci95": ci([d[i] for d in draws])} for i, f in enumerate(fields)}
    if len(fields) == 2:
        out["diff"] = {"estimate": r4(est[1] - est[0]), "ci95": ci([d[1] - d[0] for d in draws])}
    return out


def table(pairs, field, event):
    below, thr = EVENTS[event]
    return ex.summarize(*ex.confusion([p[field] for p in pairs], [p["obs_vis_m"] < below for p in pairs], thr))


# ---------------------------------------------------------------- 1. statistical audit


def audit(pairs, S):
    out = {"pairs": len(pairs), "scored": len(S), "missing": len(pairs) - len(S)}
    out["reproduced"] = {m: {e: table(S, f, e) for e in EVENTS} for m, f in (("A", "vis_risk"), ("B", "risk"))}
    dash = evaluation.evaluate(pairs)
    out["matches_dashboard"] = all(
        (dash["models"][m][e]["tp"], dash["models"][m][e]["fp"], dash["models"][m][e]["fn"], dash["models"][m][e]["tn"])
        == tuple(out["reproduced"][m][e][k] for k in ("tp", "fp", "fn", "tn")) for m in "AB" for e in EVENTS)
    out["wilson_iid"] = {m: {e: {k: dash["models"][m][e][k]["ci95"] for k in ("recall", "precision", "specificity")}
                             for e in EVENTS} for m in "AB"}
    out["bootstrap"] = {e: {f"block_{k}": boot(S, ["vis_risk", "risk"], e, block=k) for k in (1, 3, 5, 7)} for e in EVENTS}
    de = {}
    for e in EVENTS:
        b = out["bootstrap"][e][f"block_{BLOCK}"]
        for m, f in (("A", "vis_risk"), ("B", "risk")):
            t = out["reproduced"][m][e]
            for k, den in (("recall", t["tp"] + t["fn"]), ("precision", t["tp"] + t["fp"])):
                d = rs.design_effect(b[f"{f}:{k}"]["se"], t[k], den)
                de[f"{m}_{e}_{k}"] = {"n": den, "design_effect": r4(d), "effective_n": None if not d else round(den / d)}
    out["design_effects"] = de
    out["events"] = {e: {"hours": sum(p["obs_vis_m"] < below for p in S),
                         "events": len(rs.events(S, below)),
                         "by_station": dict(collections.Counter(x["station"] for x in rs.events(S, below))),
                         "median_hours": sorted(x["hours"] for x in rs.events(S, below))[len(rs.events(S, below)) // 2]}
                     for e, (below, _) in EVENTS.items()}
    out["autocorrelation_lag1_hour"] = {
        "observed_fog": r4(rs.lag1_autocorrelation(S, lambda p: p["obs_vis_m"] < 1000)),
        "B_false_alarm": r4(rs.lag1_autocorrelation(S, lambda p: p["risk"] >= 45 and p["obs_vis_m"] >= 1000)),
        "B_miss": r4(rs.lag1_autocorrelation(S, lambda p: p["risk"] < 45 and p["obs_vis_m"] < 1000))}
    nightly = {}
    for st in ("VIDP", "VILK"):
        fog_night = collections.defaultdict(bool)
        for p in S:
            if p["station"] == st:
                fog_night[rs.night_of(p["valid_utc"])] |= p["obs_vis_m"] < 1000
        keys = sorted(fog_night)
        xy = [(fog_night[a], fog_night[b]) for a, b in zip(keys, keys[1:])
              if (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days == 1]
        mx, my = sum(a for a, _ in xy) / len(xy), sum(b for _, b in xy) / len(xy)
        num = sum((a - mx) * (b - my) for a, b in xy)
        den = math.sqrt(sum((a - mx) ** 2 for a, _ in xy) * sum((b - my) ** 2 for _, b in xy))
        nightly[st] = {"fog_nights": sum(fog_night.values()), "nights": len(fog_night), "night_to_night_autocorrelation": r4(num / den)}
    out["nightly"] = nightly
    # superset structure: every A warning is a B warning
    for e, (below, thr) in EVENTS.items():
        a_only = sum(1 for p in S if p["vis_risk"] >= thr and p["risk"] < thr)
        b_only = [p for p in S if p["risk"] >= thr and p["vis_risk"] < thr]
        out[f"superset_{e}"] = {"A_only_warnings": a_only, "B_only_warnings": len(b_only),
                                "B_only_hits": sum(p["obs_vis_m"] < below for p in b_only)}
        for p in S:
            p[f"bonly_{e}"] = 100 if p["risk"] >= thr and p["vis_risk"] < thr else 0
        b1 = rs.block_bootstrap(S, [(f"bonly_{e}", 50, below)], lambda c: rs.rates(c, 0), replicates=REPS, block_nights=BLOCK)
        out[f"superset_{e}"]["B_only_precision"] = {"estimate": r4(b1["precision"]["estimate"]), "ci95": b1["precision"]["ci95"]}
        out[f"superset_{e}"]["base_rate"] = r4(sum(p["obs_vis_m"] < below for p in S) / len(S))
    # the original McNemar p, reproduced, for the record
    out["mcnemar_hourly"] = {e: evaluation.compare(S, e) for e in EVENTS}
    # missing observations: are they random?
    missing = [p for p in pairs if p["obs_status"] != "ok"]
    out["missingness"] = {
        "by_station": dict(collections.Counter(p["station"] for p in missing)),
        "share_with_B_fog_warning": r4(sum(p["risk"] >= 45 for p in missing) / len(missing)),
        "share_with_B_fog_warning_scored": r4(sum(p["risk"] >= 45 for p in S) / len(S)),
    }
    bounds = {}
    for e, (below, thr) in EVENTS.items():
        t = out["reproduced"]["B"][e]
        mw = sum(p["risk"] >= thr for p in missing)
        mq = len(missing) - mw
        bounds[e] = {  # all missing hours foggy / all clear: the extremes the true value lies between
            "recall_if_all_missing_foggy": r4((t["tp"] + mw) / (t["tp"] + t["fn"] + len(missing))),
            "recall_if_all_missing_clear": r4(t["recall"]),
            "precision_if_all_missing_foggy": r4((t["tp"] + mw) / (t["tp"] + t["fp"] + mw)),
            "precision_if_all_missing_clear": r4(t["tp"] / (t["tp"] + t["fp"] + mw)),
            "missing_B_warnings": mw, "missing_B_quiet": mq}
    out["missingness"]["bounds_B"] = bounds
    dense_fp = [p for p in S if p["risk"] >= 70 and p["obs_vis_m"] >= 200]
    out["dense_false_alarm_composition_B"] = dict(collections.Counter(evaluation.obs_class(p["obs_vis_m"]) for p in dense_fp))
    out["per_station"] = {st: {e: boot([p for p in S if p["station"] == st], ["vis_risk", "risk"], e) for e in EVENTS}
                          for st in ("VIDP", "VILK")}
    return out


# ---------------------------------------------------------------- 2. visibility bias


def med(v):
    v = sorted(v)
    return v[len(v) // 2] if v else None


def lr(p):
    return math.log2(max(min(p["fc_vis_m"], 10000), 50) / max(min(p["obs_vis_m"], 10000), 50))


def bias_block(rows):
    if not rows:
        return {"n": 0}
    r = [lr(p) for p in rows if p.get("fc_vis_m") is not None]
    e = [min(p["fc_vis_m"], 10000) - min(p["obs_vis_m"], 10000) for p in rows if p.get("fc_vis_m") is not None]
    return {"n": len(r), "median_forecast_m": med([p["fc_vis_m"] for p in rows]), "median_observed_m": med([p["obs_vis_m"] for p in rows]),
            "median_log2_ratio": r4(med(r)), "share_forecast_over_2x": r4(sum(x > 1 for x in r) / len(r)),
            "share_forecast_under_half": r4(sum(x < -1 for x in r) / len(r)), "share_within_2x": r4(sum(abs(x) <= 1 for x in r) / len(r)),
            "mae_m": round(sum(map(abs, e)) / len(e)), "bias_m": round(sum(e) / len(e)), "rmse_m": round(math.sqrt(sum(x * x for x in e) / len(e)))}


TIME_BANDS = {"night 21-03": (21, 22, 23, 0, 1, 2), "early morning 03-09": (3, 4, 5, 6, 7, 8),
              "late morning 09-12": (9, 10, 11), "afternoon 12-18": (12, 13, 14, 15, 16, 17), "evening 18-21": (18, 19, 20)}
VIS_CLASSES = (("dense <200 m", 0, 200), ("fog 200 m-1 km", 200, 1000), ("poor 1-2 km", 1000, 2000), ("haze 2-5 km", 2000, 5000), ("5 km+", 5000, 10 ** 9))


def bias(S):
    out = {"all": bias_block(S)}
    fc = sorted(p["fc_vis_m"] for p in S)
    ob = sorted(p["obs_vis_m"] for p in S)
    qs = (0.05, 0.25, 0.5, 0.75, 0.95, 0.99)
    out["quantiles"] = {"forecast": {str(q): fc[int(q * (len(fc) - 1))] for q in qs}, "observed": {str(q): ob[int(q * (len(ob) - 1))] for q in qs},
                        "observed_over_5km_share": r4(sum(v > 5000 for v in ob) / len(ob)), "forecast_at_least_10km_share": r4(sum(v >= 10000 for v in fc) / len(fc))}
    for st in ("VIDP", "VILK"):
        rows = [p for p in S if p["station"] == st]
        out[st] = {"all": bias_block(rows),
                   "by_time": {k: bias_block([p for p in rows if p["ist_hour"] in hs]) for k, hs in TIME_BANDS.items()},
                   "by_observed_class": {k: bias_block([p for p in rows if lo <= p["obs_vis_m"] < hi]) for k, lo, hi in VIS_CLASSES},
                   "by_month": {m: bias_block([p for p in rows if rs.night_of(p["valid_utc"])[:7] == m])
                                for m in sorted({rs.night_of(p["valid_utc"])[:7] for p in rows})}}
    wx = {}
    for k, lo, hi in VIS_CLASSES:
        c = collections.Counter()
        for p in S:
            if lo <= p["obs_vis_m"] < hi:
                codes = " ".join(p["obs_wx"])
                c["FG" if "FG" in codes else "BR" if "BR" in codes else "FU" if "FU" in codes else "HZ" if "HZ" in codes else "none"] += 1
        wx[k] = dict(c)
    out["weather_codes_by_observed_class"] = wx
    # forecast vs METAR-observed temperature, dew point, spread and wind
    diffs = collections.defaultdict(list)
    for p in S:
        m = observations.parse_metar(p["obs_raw"])
        if None in (m["temperature_c"], m["dew_point_c"], p.get("temp_c"), p.get("dew_c")):
            continue
        fog = p["obs_vis_m"] < 1000
        for tag in ("all", "fog") if fog else ("all",):
            diffs[f"temperature_{tag}"].append(p["temp_c"] - m["temperature_c"])
            diffs[f"dew_point_{tag}"].append(p["dew_c"] - m["dew_point_c"])
            diffs[f"spread_{tag}"].append((p["temp_c"] - p["dew_c"]) - (m["temperature_c"] - m["dew_point_c"]))
            if m["wind_kmh"] is not None and p.get("wind_kmh") is not None:
                diffs[f"wind_{tag}"].append(p["wind_kmh"] - m["wind_kmh"])
            diffs[f"forecast_spread_{tag}"].append(p["temp_c"] - p["dew_c"])
            diffs[f"observed_spread_{tag}"].append(m["temperature_c"] - m["dew_point_c"])
    out["inputs_vs_metar"] = {k: {"n": len(v), "mean": r4(sum(v) / len(v)), "median": r4(med(v))} for k, v in diffs.items()}
    # how often fog was observed, by forecast variable (conditional frequency; association, not cause)

    def cond(key_fn, bins):
        rows = []
        for label, test in bins:
            inside = [p for p in S if key_fn(p) is not None and test(key_fn(p))]
            rows.append({"bin": label, "n": len(inside), "observed_fog_share": r4(sum(p["obs_vis_m"] < 1000 for p in inside) / len(inside)) if inside else None,
                         "observed_dense_share": r4(sum(p["obs_vis_m"] < 200 for p in inside) / len(inside)) if inside else None})
        return rows
    spread = lambda p: None if p.get("temp_c") is None or p.get("dew_c") is None else p["temp_c"] - p["dew_c"]  # noqa: E731
    out["conditional_fog_frequency"] = {
        "forecast_dewpoint_depression_c": cond(spread, [("<0.5", lambda x: x < 0.5), ("0.5-1", lambda x: 0.5 <= x < 1), ("1-1.5", lambda x: 1 <= x < 1.5),
                                                       ("1.5-2.5", lambda x: 1.5 <= x < 2.5), ("2.5-4", lambda x: 2.5 <= x < 4), ("4-6", lambda x: 4 <= x < 6), (">=6", lambda x: x >= 6)]),
        "forecast_wind_kmh": cond(lambda p: p.get("wind_kmh"), [("<3", lambda x: x < 3), ("3-5", lambda x: 3 <= x < 5), ("5-10", lambda x: 5 <= x < 10),
                                                               ("10-15", lambda x: 10 <= x < 15), (">=15", lambda x: x >= 15)]),
        "forecast_visibility_m": cond(lambda p: p.get("fc_vis_m"), [("<200", lambda x: x < 200), ("200-600", lambda x: 200 <= x < 600), ("600-1200", lambda x: 600 <= x < 1200),
                                                                   ("1.2-2 km", lambda x: 1200 <= x < 2000), ("2-5 km", lambda x: 2000 <= x < 5000), ("5-10 km", lambda x: 5000 <= x < 10000), (">=10 km", lambda x: x >= 10000)]),
        "ist_hour_band": cond(lambda p: p["ist_hour"], [(k, (lambda hs: lambda x: x in hs)(hs)) for k, hs in TIME_BANDS.items()]),
        "forecast_relative_humidity": cond(lambda p: None if spread(p) is None else 100 * math.exp(17.625 * p["dew_c"] / (243.04 + p["dew_c"])) / math.exp(17.625 * p["temp_c"] / (243.04 + p["temp_c"])),
                                           [("<80%", lambda x: x < 80), ("80-90%", lambda x: 80 <= x < 90), ("90-95%", lambda x: 90 <= x < 95), (">=95%", lambda x: x >= 95)]),
    }
    # forecast cooling over the previous 3 hours (same station, consecutive hours)
    idx = {(p["station"], p["valid_utc"]): p for p in S}

    def cooling(p):
        t = dt.datetime.fromisoformat(p["valid_utc"][:16]) - dt.timedelta(hours=3)
        q = idx.get((p["station"], t.strftime("%Y-%m-%dT%H:%MZ")))
        return None if q is None or q.get("temp_c") is None or p.get("temp_c") is None else p["temp_c"] - q["temp_c"]
    out["conditional_fog_frequency"]["forecast_temperature_change_3h_c"] = cond(cooling, [("cooling >2", lambda x: x < -2), ("cooling 0.5-2", lambda x: -2 <= x < -0.5),
                                                                                       ("steady", lambda x: -0.5 <= x <= 0.5), ("warming 0.5-2", lambda x: 0.5 < x <= 2), ("warming >2", lambda x: x > 2)])
    return out


# ---------------------------------------------------------------- 3. ablation


def ablation(S):
    out = {}
    base_ap = {}
    for name in ex.VARIANTS:
        row = {"label": ex.VARIANTS[name]["label"]}
        for e, (below, _) in EVENTS.items():
            row[e] = table(S, "v_" + name, e)
        out[name] = row
    for e, (below, _) in EVENTS.items():
        for name in ex.VARIANTS:
            ref = "v_A" if name != "A" else None
            if ref:
                b = boot(S, [ref, "v_" + name], e)
                out[name][e]["vs_A"] = {k: {"estimate": r4(b[f"diff:{k}"]["estimate"]), "ci95": b[f"diff:{k}"]["ci95"]} for k in ("recall", "precision", "f1", "fpr")}
            if name.startswith("B-"):
                b = boot(S, ["v_" + name, "v_B"], e)
                out[name][e]["B_minus_this"] = {k: {"estimate": r4(b[f"diff:{k}"]["estimate"]), "ci95": b[f"diff:{k}"]["ci95"]} for k in ("recall", "precision", "f1", "fpr")}
        base_ap[e] = {name: r4(ex.average_precision([p["v_" + name] for p in S], [p["obs_vis_m"] < below for p in S])) for name in ex.VARIANTS}
    out["_average_precision"] = base_ap
    out["_average_precision_ci"] = {e: {"A_vs_B": ap_boot(S, ["v_A", "v_B"], below), "A_vs_physics_only": ap_boot(S, ["v_A", "v_physics-only"], below)}
                                    for e, (below, _) in EVENTS.items()}
    out["_base_rate"] = {e: r4(sum(p["obs_vis_m"] < below for p in S) / len(S)) for e, (below, _) in EVENTS.items()}
    return out


# ---------------------------------------------------------------- 4. thresholds, split, calibration


def thresholds(pairs):
    S = scored(pairs)
    out = {"exploratory_full_data": {}}
    for e, (below, _) in EVENTS.items():
        obs = [p["obs_vis_m"] < below for p in S]
        out["exploratory_full_data"][e] = {n: [{k: r4(v) if isinstance(v, float) else v for k, v in row.items()} for row in ex.sweep([p["v_" + n] for p in S], obs)]
                                           for n in ("A", "B", "physics-only")}
    parts = ex.split_by_night(pairs, SPLIT)
    out["split"] = {k: {"nights": SPLIT[k], "hours": len(scored(v)),
                        "fog_events": len(rs.events(scored(v), 1000)), "dense_events": len(rs.events(scored(v), 200))} for k, v in parts.items()}
    # candidates re-scored for each physics weight
    weighted = {}
    for w in WEIGHTS:
        scores = ex.score_variant(pairs, "B", weight=w)
        for p, s in zip(pairs, scores):
            p[f"w_{w}"] = s
        weighted[w] = f"w_{w}"
    dev = scored(parts["development"])
    tuned = {}
    for e, (below, prod_thr) in EVENTS.items():
        obs = [p["obs_vis_m"] < below for p in dev]
        cands = {}
        for rule in ("f1", "precision_at_recall"):
            for family, fields in (("A", {"A": "v_A"}), ("B", {"B": "v_B"}), ("B_weight", {f"w={w}": f for w, f in weighted.items()})):
                best = None
                for label, field in fields.items():
                    pick = ex.choose_threshold([p[field] for p in dev], obs, rule)
                    if pick and (best is None or (pick["f1"] if rule == "f1" else pick["precision"]) > (best[1]["f1"] if rule == "f1" else best[1]["precision"])):
                        best = (label, pick, field)
                if best:
                    cands[f"{family}|{rule}"] = {"variant": best[0], "field": best[2], "threshold": best[1]["threshold"],
                                                 "development": {k: r4(v) if isinstance(v, float) else v for k, v in best[1].items()}}
        tuned[e] = cands
    out["tuned_on_development"] = tuned
    results = {}
    for e, (below, prod_thr) in EVENTS.items():
        res = {}
        for part in ("test_late_winter", "test_next_winter"):
            T = scored(parts[part])
            if not T:
                continue
            rows = {"production_A": ("v_A", prod_thr), "production_B": ("v_B", prod_thr)}
            for key, c in tuned[e].items():
                rows[key] = (c["field"], c["threshold"])
            res[part] = {}
            for key, (field, thr) in rows.items():
                below_ = below
                specs = [(field, thr, below_)]
                b = rs.block_bootstrap(T, specs, lambda c: rs.rates(c, 0), replicates=REPS, block_nights=BLOCK)
                res[part][key] = {"field": field, "threshold": thr,
                                  **{k: {"estimate": r4(b[k]["estimate"]), "ci95": b[k]["ci95"]} for k in ("recall", "precision", "f1", "fpr")},
                                  **dict(zip(("tp", "fp", "fn", "tn"), rs.tally(T, specs)))}
        results[e] = res
    out["held_out"] = results
    return out


def calibration(pairs):
    parts = ex.split_by_night(pairs, SPLIT)
    dev = scored(parts["development"])
    tests = scored(parts["test_late_winter"]) + scored(parts["test_next_winter"])
    out = {}
    for e, (below, _) in EVENTS.items():
        for field in ("v_A", "v_B"):
            od = [p["obs_vis_m"] < below for p in dev]
            ot = [p["obs_vis_m"] < below for p in tests]
            tab = ex.fit_binned_probability([p[field] for p in dev], od)
            probs = [ex.apply_probability(tab, p[field]) for p in tests]
            clim = sum(od) / len(od)
            b, bc = ex.brier(probs, ot), ex.brier([clim] * len(ot), ot)
            out[f"{e}|{field}"] = {
                "reliability_development": ex.reliability([p[field] for p in dev], od),
                "reliability_test": ex.reliability([p[field] for p in tests], ot),
                "fitted_bins": [[lo, min(hi, 100), r4(pr)] for lo, hi, pr in tab],
                "test_brier": r4(b), "test_brier_climatology": r4(bc), "test_brier_skill_score": r4(1 - b / bc),
                "test_ece": r4(ex.expected_calibration_error(probs, ot)),
                "test_climatology_development": r4(clim), "test_base_rate": r4(sum(ot) / len(ot))}
    return out


# ---------------------------------------------------------------- 5. forecast sources


def sources(pairs):
    """Same physics formula and thresholds, different forecast model inputs. Nothing is tuned here,
    but picking the best of several sources is itself a selection, so the result is reported per
    period: a source that is only better in one winter is not evidence."""
    if not os.path.exists(SOURCES):
        return {"available": False, "reason": "analysis/data/sources.json.gz not found: run analysis/fetch_sources.py"}
    with gzip.open(SOURCES, "rt", encoding="utf-8") as f:
        src = json.load(f)
    out = {"available": True, "fetched_at": src["fetched_at"], "endpoint": src.get("source"), "models": {},
           "note": "best_match is the bundled backtest itself (fetched 2026-12-20 for the backtest build); "
                   "other models were fetched from the same historical-forecast endpoint by analysis/fetch_sources.py"}
    keys = [f"{p['station']}|{p['valid_utc']}" for p in pairs]
    models = src["models"]
    ok = [i for i, p in enumerate(pairs) if p["obs_status"] == "ok" and p.get("obs_vis_m") is not None]

    def complete(m, k):
        return k in models[m] and None not in models[m][k][1:]
    coverage = {m: sum(complete(m, keys[i]) for i in ok) / len(ok) for m in models}
    out["coverage"] = {m: r4(c) for m, c in coverage.items()}
    full = [m for m in models if coverage[m] > 0.98]
    out["excluded_from_common_set"] = {m: "covers only %.0f%% of scored hours" % (100 * c) for m, c in coverage.items() if m not in full}
    common = [i for i in ok if all(complete(m, keys[i]) for m in full)]
    out["evaluation_hours"] = len(common)
    out["common_set_models"] = ["best_match"] + full
    periods = {name: (lo, hi) for name, (lo, hi) in SPLIT.items()}

    def period_of(p):
        n = rs.night_of(p["valid_utc"])
        return next((name for name, (lo, hi) in periods.items() if lo <= n <= hi), None)

    variants = {"best_match": None}
    variants.update({m: m for m in models})
    scored_by = {}
    for name, m in variants.items():
        clones = []
        for p, k in zip(pairs, keys):
            q = dict(p)
            if m is not None:
                v = models[m].get(k)
                vis, t, d, w = v if v else (None, None, None, None)
                q.update(fc_vis_m=vis, temp_c=t, dew_c=d, wind_kmh=w, retrieved_at=None)
            clones.append(q)
        for variant in ("A", "physics-only", "B"):
            for q, s in zip(clones, ex.score_variant(clones, variant)):
                q["s_" + variant] = s
        scored_by[name] = clones
        idx = common if (m is None or m in full) else [i for i in ok if complete(m, keys[i])]
        sub = [clones[i] for i in idx]
        rows = {"hours": len(sub), "set": "common" if idx is common else "own coverage only (not comparable)"}
        has_vis = all(q["fc_vis_m"] is not None for q in sub)
        rows["has_visibility"] = has_vis
        if has_vis:
            rows["visibility"] = bias_block(sub)
            vis_values = [q["fc_vis_m"] for q in sub]
            rows["visibility_distinct_values"] = len(set(vis_values))
            rows["visibility_min_m"] = min(vis_values)
        for variant in ("A", "physics-only", "B") if has_vis else ("physics-only",):
            rows[variant] = {}
            for e, (below, _) in EVENTS.items():
                t = table(sub, "s_" + variant, e)
                t["average_precision"] = r4(ex.average_precision([q["s_" + variant] for q in sub], [q["obs_vis_m"] < below for q in sub]))
                t["by_period"] = {}
                for pname in periods:
                    part = [q for q in sub if period_of(q) == pname]
                    if part:
                        pt = table(part, "s_" + variant, e)
                        t["by_period"][pname] = {k: r4(v) if isinstance(v, float) else v for k, v in pt.items()
                                                 if k in ("tp", "fp", "fn", "recall", "precision", "f1")}
                rows[variant][e] = {k: r4(v) if isinstance(v, float) else v for k, v in t.items()}
        out["models"][name] = rows
    # paired, night-block bootstrap: each alternative's physics-only and B variants vs production B
    out["paired_vs_production_B"] = {}
    base = [scored_by["best_match"][i] for i in common]
    for m in full:
        for variant in ("physics-only", "B"):
            alt = scored_by[m]
            if variant == "B" and not all(alt[i]["fc_vis_m"] is not None for i in common):
                continue
            rows = []
            for i, q in zip(common, base):
                r = dict(q)
                r["alt"] = alt[i]["s_" + variant]
                rows.append(r)
            res = {}
            for e in EVENTS:
                b = boot(rows, ["risk", "alt"], e)
                res[e] = {k.split(":")[1]: {"estimate": r4(v["estimate"]), "ci95": v["ci95"]}
                          for k, v in b.items() if k.startswith("diff:")}
            out["paired_vs_production_B"][f"{m}|{variant}"] = res
    return out


def main():
    doc, pairs = load()
    S = scored(pairs)
    results = {"generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "backtest_built_at": doc["built_at"], "model_version": model.MODEL_VERSION,
               "method": {"bootstrap_replicates": REPS, "block_nights": BLOCK, "seed": rs.DEFAULT_SEED, "split": SPLIT}}
    for name, fn, arg in (("audit", audit, (pairs, S)), ("bias", bias, (S,)), ("ablation", ablation, (S,)),
                          ("thresholds", thresholds, (pairs,)), ("calibration", calibration, (pairs,)), ("sources", sources, (pairs,))):
        print("running", name, flush=True)
        results[name] = fn(*arg)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=1, default=str)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
