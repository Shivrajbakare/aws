# Statistical audit of the fog accuracy claims

Date: 20 December 2026. Model version audited: `risk-v2-2026-12`. Data: the bundled backtest
(`src/kabniklein/data/backtest_pairs.json.gz`, built 2026-12-20T10:15:47Z, sha256 `2d9632c6…80b3afd5`).

Every number below is produced by `python analysis/fog_study.py` (seeded; it writes
`analysis/results/study_results.json`), unless stated otherwise. Nothing here was tuned before this
audit was complete.

## Summary

| | Verdict |
|---|---|
| The confusion-matrix counts and rates on the dashboard | **Correct.** Recomputed independently from the raw METAR text: identical. |
| The 95% intervals (Wilson) | **Too narrow.** They assume every hour is independent. Fog hours are not: the right intervals are 1.4–3.8 times wider. |
| "Model B detects more fog than Model A, p < 0.001" | **Not evidence.** True by construction (B warns whenever A warns), and the hourly test is invalid under autocorrelation. |
| "Model B is better than Model A" | **Not shown.** B trades precision for recall. On fog F1 the difference is +0.07 with a 95% interval of −0.01 to +0.16. On dense fog, B is worse (F1 −0.09, −0.19 to −0.02). |
| The precision figure | Model B's fog precision is **37%** (692 of 1,876 warnings verified); **63% of its warnings did not verify**. The "about 30% over-warnings" statement made in an earlier handover was wrong. |

## 1. What was evaluated

- 7,344 station-hours: Delhi (VIDP) and Lucknow (VILK).
  - 15 Nov 2025 – 28 Feb 2026, and 1 Nov – 17 Dec 2026.
  - 155 nights per station; 310 station-nights.
- **7,252 scored hours.** 92 hours had no METAR within ±20 minutes: VILK 79, VIDP 13.
- **Forecasts.** Open-Meteo Historical Forecast API (`best_match`), at each airport's coordinates.
  - The API stitches together the first hours of successive model runs, so these are **short-lead forecasts reconstructed after the fact**. They are not archived day-ahead forecasts.
  - Issue time is not available from the API.
- **Observations.** METAR via Iowa Environmental Mesonet. Visibility is parsed from the raw report text.
- **Events and thresholds** (the app's existing bands, unchanged):
  - fog: observed < 1,000 m against risk ≥ 45;
  - dense fog: observed < 200 m against risk ≥ 70.

## 1.1 Recomputation from raw data

| Check | Result |
|---|---|
| METAR visibility re-parsed from `obs_raw` vs stored `obs_vis_m` | 0 mismatches |
| Observation matched more than 20 minutes from the valid hour | 0 |
| Duplicate station-hours | 0 |
| Model B risk re-scored from the stored inputs (`experiments.score_variant`) vs stored `risk` | 0 mismatches in 7,344 hours |
| Model A (`vis_risk`) re-scored | 0 mismatches |
| A and B evaluated on the same hours | Yes: both on the same 7,252 hours; no hour has one score and not the other |
| Dashboard counts vs independent recount | Identical |

**Counts and denominators:**

| Model | Event | TP | FP | FN | TN | Recall | Precision | FPR (fog-free hours flagged) |
|---|---|---|---|---|---|---|---|---|
| A | fog | 262 | 75 | 621 | 6,294 | 262/883 = 29.7% | 262/337 = 77.7% | 75/6,369 = 1.2% |
| B | fog | 692 | 1,184 | 191 | 5,185 | 692/883 = 78.4% | 692/1,876 = 36.9% | 1,184/6,369 = 18.6% |
| A | dense | 109 | 192 | 84 | 6,867 | 109/193 = 56.5% | 109/301 = 36.2% | 192/7,059 = 2.7% |
| B | dense | 170 | 616 | 23 | 6,443 | 170/193 = 88.1% | 170/786 = 21.6% | 616/7,059 = 8.7% |

### Missing observations

The missing hours are not random:
- They cluster in Lucknow early mornings, for example 8 hours on 27 Jan 2026 and 7 on 17 Dec 2025.
- 51% of missing hours had a Model B fog warning, against 26% of scored hours.
- In the neighbouring observed hours, 28% were foggy, against a 12% base rate.

So the missing reports are mildly fog-associated. Worst-case bounds (every missing hour foggy, or every missing hour clear):

| Model B | Reported | Bounds |
|---|---|---|
| fog recall | 78.4% | 75.8–78.4% |
| fog precision | 36.9% | 36.0–38.4% |
| dense recall | 88.1% | 66.7–88.1% (only if all 92 missing hours were dense fog, which is implausible) |

**No conclusion changes.**

## 1.2 The precision inconsistency

- The repository's documents never claimed 30% for false alarms. "30%" appears in the repo only as **Model A's recall** (29.7%: README, FOG_DASHBOARD_REPORT).
- The statement "about 30% of Model B's fog detections are over-warnings" came from an earlier chat handover. It mixed up Model A's recall with Model B's false-alarm share.
- The correct figures:
  - Model B's fog warnings verified 36.9% of the time.
  - **63.1% did not verify** (1,184 of 1,876; the "false alarm ratio").
  - Separately, B flagged 18.6% of fog-free hours (the false-positive rate).
- **A second, real labelling problem:** the dashboard used "false alarm rate" for the false-positive rate while the KPI text described the false alarm ratio. Both now carry distinct labels ("fog-free hours flagged" vs "warnings that did not verify").

Of B's 1,184 unverified fog warnings:
- 723 were hours the airport measured 1–2 km (haze or mist, a near miss);
- 461 were 2 km or clearer.

Of B's 616 unverified *dense* warnings, 275 were fog (200 m–1 km) and only 94 were 2 km or clearer.

## 1.3 Temporal autocorrelation

Fog comes in spells. Treating hours as independent observations overstates the evidence.

| Measure | Value |
|---|---|
| Lag-1 hourly autocorrelation, observed fog | 0.83 |
| Lag-1, Model B false alarm | 0.75 |
| Lag-1, Model B miss | 0.52 |
| Night-to-night autocorrelation of "was there fog" | VIDP 0.58, VILK 0.47 |
| Independent fog spells (a run of fog hours at one station; lifts of ≤ 2 h bridged) | **134** (VIDP 73, VILK 61); median 5 h, longest 36 h |
| Independent dense-fog spells | **43** (VILK 26, VIDP 17); median 4 h |

The 883 fog hours are about 134 independent episodes, not 883 independent trials.

**Method used instead of the Wilson interval** (`src/kabniklein/resampling.py`):
- Resample station-nights (noon to noon IST), so that one night's fog never straddles a block.
- Use circular blocks of consecutive nights to keep night-to-night persistence.
- Resample separately per station.
- Use 2,000 replicates, seed 2026.
- Primary block length: 5 nights (about ∛155 nights). Sensitivity runs at 1, 3 and 7 nights.

**Design effects** (bootstrap variance ÷ i.i.d. variance, 5-night blocks):

| Rate | Hours (n) | Design effect | Effective n |
|---|---|---|---|
| A fog recall | 883 | 5.0 | 176 |
| B fog recall | 883 | 5.7 | 154 |
| A fog precision | 337 | 4.9 | 69 |
| B fog precision | 1,876 | 14.6 | 128 |
| A dense recall | 193 | 2.8 | 69 |
| B dense recall | 193 | 2.2 | 89 |
| B dense precision | 786 | 5.4 | 145 |

**Is "p < 0.001" defensible? No, for two separate reasons:**

1. **B ⊇ A by construction.**
   - Model B's raw score is `max(visibility risk, 0.85 × physics risk)`, with persistence that can only raise it.
   - So every hour A warns, B warns: 0 A-only warnings in 7,252 hours.
   - McNemar's test on "B detects more" compares 430 B-only detections against 0 A-only. That outcome was guaranteed before any data were seen. The same holds for false alarms (1,109 against 0).
2. **The test assumes independent hours.**
   - With lag-1 autocorrelation of 0.75–0.83, the effective sample is 5–15 times smaller than the hour count.

The hourly McNemar counts are still returned by the API for transparency. The dashboard no longer presents them as evidence.

**What can be said with a valid method.** Paired B − A differences, night-block bootstrap, 95% interval:

| Difference (B − A) | Estimate | 1-night blocks | 3-night | **5-night (primary)** | 7-night |
|---|---|---|---|---|---|
| Fog recall | +0.487 | 0.438 to 0.537 | 0.437 to 0.538 | **0.437 to 0.538** | 0.440 to 0.533 |
| Fog precision | −0.409 | −0.494 to −0.328 | −0.504 to −0.333 | **−0.508 to −0.326** | −0.519 to −0.325 |
| Fog F1 | +0.072 | 0.002 to 0.139 | −0.008 to 0.150 | **−0.013 to 0.155** | −0.019 to 0.156 |
| Fog FPR | +0.174 | 0.155 to 0.192 | 0.151 to 0.199 | **0.147 to 0.203** | 0.144 to 0.208 |
| Dense recall | +0.316 | 0.216 to 0.421 | 0.201 to 0.431 | **0.203 to 0.424** | 0.199 to 0.435 |
| Dense precision | −0.146 | −0.217 to −0.079 | −0.233 to −0.076 | **−0.244 to −0.074** | −0.237 to −0.074 |
| Dense F1 | −0.094 | −0.162 to −0.020 | −0.174 to −0.018 | **−0.187 to −0.016** | −0.188 to −0.009 |

- **Robust under every block length:**
  - B catches more fog and more dense fog;
  - B's warnings verify less often;
  - B flags more fog-free hours;
  - **B is worse than A on dense-fog F1**.
- **Not robust:** the fog F1 advantage. Its interval excludes zero only when nights are treated as independent (1-night blocks), and night-to-night correlation is 0.47–0.58.

**Threshold-free comparison.** Average precision is the area under the precision–recall curve. It measures how well a score ranks fog hours above others at any threshold:

| Event | A | B | B − A, 95% interval (night-block) |
|---|---|---|---|
| Fog | 0.442 | 0.557 | +0.115 (0.070 to 0.152) |
| Dense | 0.289 | 0.308 | +0.019 (−0.006 to 0.053) |

So **B's score does rank fog hours better than A's.** That is a genuine property of the score, separate from where the threshold sits. The gain is in the score; the production threshold of 45 places B at a high-recall, low-precision point on its curve. Physics alone, without forecast visibility, has AP 0.480: not distinguishable from A (+0.038, −0.020 to +0.086).

### Delhi and Lucknow separately (5-night blocks)

| | A recall | B recall | A precision | B precision | F1 B − A (95% interval) |
|---|---|---|---|---|---|
| VIDP fog | 0.28 | 0.72 | 0.84 | 0.44 | **+0.13 (0.03 to 0.22)** |
| VILK fog | 0.31 | 0.86 | 0.72 | 0.32 | +0.02 (−0.12 to 0.16) |
| VIDP dense | 0.70 | 0.90 | 0.36 | 0.20 | **−0.16 (−0.25 to −0.07)** |
| VILK dense | 0.48 | 0.87 | 0.36 | 0.23 | −0.05 (−0.18 to 0.07) |

- At Delhi, B's fog trade-off pays off on F1 and costs on dense fog.
- At Lucknow, B's extra fog warnings roughly break even.
- Lucknow is 1.4 km from the route; Delhi's airport is 16.4 km from it.

### Statistical vs practical significance

- **Recall.** A +49-point gain in fog recall is large and practically meaningful.
- **Precision.** So is the −41-point fall in precision: a driver sees about 1.7 unverified warnings for every verified one.
- **F1.** F1 weighs both equally. A driver may not, because a missed fog bank is worse than an unneeded warning. No single number settles which model is "better".
- **The honest statement:** B is a high-sensitivity, low-precision setting of a somewhat better-ranking score.

## 1.4 Confidence intervals

| | Wilson (i.i.d., old) | Night-block bootstrap (new) | Width ratio |
|---|---|---|---|
| B fog recall | 0.755–0.810 | 0.715–0.842 | 2.3× |
| B fog precision | 0.347–0.391 | 0.283–0.451 | 3.8× |
| A fog recall | 0.268–0.328 | 0.221–0.359 | 2.3× |
| A fog precision | 0.730–0.819 | 0.675–0.877 | 2.3× |
| B dense recall | 0.828–0.919 | 0.807–0.934 | 1.4× |

(Bootstrap values here are from the dashboard's 1,000-replicate run. The study's 2,000-replicate run differs by at most about 0.01.)

**The dashboard now uses the bootstrap intervals for every headline rate and every A/B difference:**
- The Wilson interval is kept in the API (`ci95`) for the small breakdowns (time of day, lead time), where it is labelled "assumes independent hours (too narrow)".
- When a station has fewer than 10 nights in the selection (for example the one-day replay), no bootstrap interval is shown, with a note that the rates are rough. With too few nights, a resampling interval is itself unreliable: the replay gave a degenerate [1.0, 1.0].

## 1.5 Claim-by-claim classification

| Claim (where it appeared) | Classification | Notes |
|---|---|---|
| B fog recall 78%, A 30% (README, dashboard report, dashboard) | **Verified with limitations** | Counts exact. Limitations: reconstructed short-lead forecasts; 2 airports as proxies for a 500 km road; interval 72–84% (B), 22–36% (A), not the narrower Wilson ones. |
| B fog precision 37%; A 78% | **Verified with limitations** | Same limitations. B's interval is 28–45%. |
| "About 30% of Model B's fog detections are over-warnings" (earlier chat handover) | **Incorrect** | 63% of B's fog warnings did not verify. |
| Wilson 95% CIs presented as the uncertainty (dashboard, FOG_DASHBOARD_REPORT, FOG_VALIDATION_METHODOLOGY) | **Incorrect** (too narrow) | Replaced by the night-block bootstrap. |
| "B detects significantly more fog, McNemar p < 0.001" (README, FOG_DASHBOARD_REPORT, FOG_VALIDATION_METHODOLOGY) | **Incorrect as evidence** | True by construction; hourly test invalid. The direction is verified (+44 to +54 points). |
| "B raises significantly more false alarms, p < 0.001" | **Incorrect as evidence** | Same reasons. The direction is verified. |
| "The physics adjustments are a trade-off, not a free improvement" (dashboard verdict) | **Verified** | Now backed by paired interval differences. |
| "Model B is better / improves fog prediction" (implicit in the B1 roadmap item marked built) | **Insufficient evidence** | Fog F1: interval spans 0. Dense F1: B worse. Fog AP: B better. |
| Visibility forecast MAE 5,988 m, bias +5,950 m, median forecast 10 km vs observed 2.1 km | **Verified with limitations** | Both sides capped at 10 km. Uncapped forecast median 10,180 m. See VISIBILITY_BIAS_ANALYSIS.md. |
| "In 193 dense-fog hours the forecast went below 200 m only 81 times" (dashboard) | **Verified** | |
| "850 of the hours under 1 km were fog, 23 smoke, 1 haze" (dashboard) | **Verified** | METAR weather codes. |
| Lead-time accuracy (any claim) | **Insufficient evidence** | The backtest has no lead times. The live archive has no settled pairs yet. |

## Reproduce

```
python analysis/fog_study.py                   # ~40 s; writes analysis/results/study_results.json
python -m unittest discover -s tests -v        # includes test_resampling.py, test_experiments.py
```

Relevant code: `src/kabniklein/resampling.py` (night clusters, block bootstrap, events, autocorrelation) and `src/kabniklein/evaluation.py` (`clustered_uncertainty`, `warning_overlap`, `independent_events`).
