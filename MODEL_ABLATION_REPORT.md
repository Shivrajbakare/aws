# What each part of Model B does: ablation, thresholds and calibration

Date: 20 December 2026. Source: `analysis/fog_study.py` → `analysis/results/study_results.json`
(`ablation`, `thresholds`, `calibration`).

**Status of every result in this file:**
- Sections 1–3 are **exploratory**: they use the same 7,252 hours on which Model B was built and judged.
- Section 4 is the only **held-out** evidence. Even there, the test periods are short and the next-winter period has only 2 dense-fog spells.
- Production Model A and Model B are unchanged. Model B's thresholds are unchanged.

## How the variants were made

`src/kabniklein/experiments.py` re-scores every stored hour from its stored inputs: forecast visibility, temperature, dew point, wind, and IST hour.
- Components are switched on or off exactly as `model.build_grid` combines them.
- The full variant reproduces production Model B's stored risk in **all 7,344 hours (0 mismatches)**, and Model A's in all hours. That equality is a unit test (`tests/test_experiments.py`).
- Thresholds stay at 45 (fog) and 70 (dense) throughout.

| Component | In Model B |
|---|---|
| Visibility risk | interpolated from forecast visibility (Model A) |
| Saturation | physics factor from dew-point depression |
| Calm | physics factor from wind (× saturation) |
| Time of day | physics factor by IST hour (× saturation) |
| Physics weight | physics counts at 0.85 against visibility risk; raw = max(visibility, 0.85 × physics) |
| Persistence | 06–14 IST: risk may fall by at most 20% an hour |
| Uncertainty floor | disagreeing signals floored at 25. **No effect at either threshold** (25 < 45). |

## 1. Results: fog (observed < 1 km, risk ≥ 45)

Differences use a night-block bootstrap: 5-night blocks, 2,000 replicates, paired on the same hours.

| Variant | TP | FP | Recall | Precision | F1 | FPR | AP |
|---|---|---|---|---|---|---|---|
| A: visibility only | 262 | 75 | 0.297 | 0.777 | 0.430 | 0.012 | 0.442 |
| A + dew point | 621 | 1,237 | 0.703 | 0.334 | 0.453 | 0.194 | 0.508 |
| A + dew point × wind | 601 | 1,138 | 0.681 | 0.346 | 0.458 | 0.179 | 0.511 |
| A + dew point × time of day | 600 | 1,137 | 0.680 | 0.345 | 0.458 | 0.179 | 0.507 |
| A + full physics (no persistence) | 584 | 1,047 | 0.661 | 0.358 | 0.465 | 0.164 | 0.512 |
| A + persistence (no physics) | 337 | 128 | 0.382 | 0.725 | 0.500 | 0.020 | 0.511 |
| B without wind | 712 | 1,295 | 0.806 | 0.355 | 0.493 | 0.203 | 0.549 |
| B without time of day | 703 | 1,266 | 0.796 | 0.357 | 0.493 | 0.199 | 0.552 |
| B without persistence | 585 | 1,059 | 0.663 | 0.356 | 0.463 | 0.166 | 0.510 |
| **B (production)** | **692** | **1,184** | **0.784** | **0.369** | **0.502** | **0.186** | **0.557** |
| Physics only (no visibility) | 582 | 1,047 | 0.659 | 0.357 | 0.463 | 0.164 | 0.480 |

**Adding one component to A** (variant − A, 95% interval):

| Added | Recall | Precision | F1 |
|---|---|---|---|
| Dew point | +0.41 (0.35 to 0.46) | −0.44 (−0.54 to −0.36) | +0.02 (−0.06 to 0.10) |
| Full physics | +0.36 (0.31 to 0.41) | −0.42 (−0.52 to −0.33) | +0.04 (−0.04 to 0.11) |
| Persistence | +0.085 (0.063 to 0.105) | −0.053 (−0.076 to −0.027) | **+0.071 (0.047 to 0.094)** |

**Removing one component from B** (B − variant, 95% interval; positive = the component helps):

| Removed | Recall | Precision | F1 |
|---|---|---|---|
| Wind | −0.023 (−0.037 to −0.011) | +0.014 (0.007 to 0.021) | +0.009 (0.001 to 0.018) |
| Time of day | −0.013 (−0.023 to −0.003) | +0.012 (0.006 to 0.017) | +0.009 (0.001 to 0.015) |
| Persistence | **+0.121 (0.104 to 0.141)** | +0.013 (0.004 to 0.023) | **+0.039 (0.026 to 0.052)** |

## 2. Results: dense fog (observed < 200 m, risk ≥ 70)

| Variant | TP | FP | Recall | Precision | F1 | AP |
|---|---|---|---|---|---|---|
| A | 109 | 192 | 0.565 | 0.362 | **0.441** | 0.289 |
| A + dew point | 175 | 839 | 0.907 | 0.173 | 0.290 | 0.300 |
| A + full physics | 168 | 586 | 0.870 | 0.223 | 0.355 | 0.306 |
| A + persistence | 113 | 229 | 0.585 | 0.330 | 0.422 | 0.282 |
| B without wind | 173 | 732 | 0.896 | 0.191 | 0.315 | 0.308 |
| B without time of day | 173 | 712 | 0.896 | 0.195 | 0.321 | 0.303 |
| B without persistence | 169 | 590 | 0.876 | 0.223 | 0.355 | 0.305 |
| **B** | **170** | **616** | **0.881** | **0.216** | **0.347** | **0.308** |
| Physics only | 165 | 575 | 0.855 | 0.223 | 0.354 | 0.266 |

- Every variant that adds physics has a **lower dense-fog F1 than A**. For B: −0.094, 95% interval −0.187 to −0.016.
- Removing wind or time of day from B would make dense F1 worse: B − variant = +0.032 (0.018 to 0.050) and +0.026 (0.012 to 0.040).
- Persistence slightly lowers dense F1: B − (B without persistence) = −0.008 (−0.012 to −0.002).

## 3. Answers

**Which components improve detection?**
- **Dew-point saturation**, by far: +41 points of fog recall on its own.
- **Persistence** adds 12 points of fog recall to B.

**Which add false alarms?**
- **Dew-point saturation.** Fog false alarms rise from 75 to 1,237 when it is added to A.
- Persistence adds a few (fog false-positive rate +0.8 points on A; +2.0 points within B).

**Which add genuine value?**
- **Persistence** improves fog F1 in both directions of the test:
  - added to A, +0.071 (0.047 to 0.094);
  - removed from B, −0.039.
  - It is the only component whose fog F1 gain is clear of zero by a wide margin.
- **Wind and time of day** each pay for themselves, slightly. They remove more false alarms than detections: about +0.01 fog F1, +0.03 dense F1.
- **Dew point** has the largest effect on what the model does. Its net F1 effect at the current threshold is indistinguishable from zero for fog and negative for dense fog.
  - Its value lies in **ranking**: fog average precision rises from 0.44 to 0.51.
  - The threshold of 45 then turns that better ranking into many low-confidence warnings.

**An observation, not a recommendation:**
- "A + persistence" reaches the same fog F1 as B (0.50 vs 0.50) at 73% precision instead of 37%, with 38% recall instead of 78%.
- It also matches B's AP (0.511 vs 0.557: B's ranking is still better).
- It is a very different operating point. Which is preferable depends on the cost of a missed fog bank against an ignored warning. That is a product decision, not a statistical one.

## 4. Threshold sensitivity and the held-out test

### 4.1 The exploratory curve (full data)

| Fog threshold | 35 | 40 | **45 (current)** | 50 | 55 | 60 | 65 | 70 | 75 | 80 |
|---|---|---|---|---|---|---|---|---|---|---|
| B recall | 0.88 | 0.84 | **0.78** | 0.73 | 0.67 | 0.63 | 0.56 | 0.50 | 0.45 | 0.41 |
| B precision | 0.32 | 0.34 | **0.37** | 0.40 | 0.43 | 0.47 | 0.52 | 0.57 | 0.61 | 0.67 |
| B F1 | 0.46 | 0.49 | **0.50** | 0.51 | 0.52 | 0.54 | 0.54 | 0.53 | 0.52 | 0.51 |

- A's curve is nearly flat: its precision stays at 0.76–0.80 from threshold 25 up. A's score is mostly 0 or very high, because forecast visibility is rarely in between.
- This table is descriptive. **A threshold read off it is tuned on the data it is judged on.** The dashboard shows the curve (section "If the warning threshold were different") and explicitly does not change thresholds from it.

### 4.2 Chronological split, fixed before tuning

| Part | Nights | Hours | Fog spells | Dense spells |
|---|---|---|---|---|
| Development | 15 Nov 2025 – 15 Jan 2026 | 2,915 | 72 | 30 |
| Test: late winter | 16 Jan – 28 Feb 2026 | 2,059 | 30 | 11 |
| Test: next winter | 1 Nov – 17 Dec 2026 | 2,230 | 32 | 2 |

- The split is by station-night, so no fog night is split.
- Overlapping periods raise an error (`experiments.split_by_night`, tested).
- No random split was used anywhere.

**Tuning rules, fixed in advance and applied on development only:**
- (a) the threshold maximising F1;
- (b) the threshold with the highest precision subject to recall ≥ 0.60.

**Families:**
- A (threshold);
- B (threshold);
- B with physics weight ∈ {0.5, 0.6, 0.7, 0.85} plus a threshold.

**Chosen on development:**

| Fog | Rule (a) | Rule (b) |
|---|---|---|
| A | threshold 6 | none reaches recall ≥ 0.6 |
| B | threshold 62 | threshold 66 |
| B, weight | weight 0.5, threshold 42 | weight 0.5, threshold 43 |

### 4.3 Held-out results, fog (95% intervals, night-block bootstrap)

| | Late winter: recall / precision / F1 | Next winter: recall / precision / F1 |
|---|---|---|
| **Production A (45)** | 0.36 / 0.74 / 0.49 | **0.00** / – / 0.00 |
| **Production B (45)** | 0.86 / 0.28 (0.15–0.38) / 0.42 | **0.46** / 0.22 / **0.29** (0.19–0.39) |
| A, threshold 6 | 0.42 / 0.70 / 0.52 | 0.39 / 0.23 / 0.29 |
| B, threshold 62 | 0.72 / **0.42** (0.24–0.54) / 0.53 | 0.18 / 0.23 / 0.20 (0.08–0.29) |
| B, threshold 66 | 0.64 / 0.46 / 0.53 | 0.15 / 0.24 / 0.18 |
| B, weight 0.5, threshold 42 | 0.63 / 0.50 / 0.56 | 0.07 / 0.19 / 0.10 (0.02–0.17) |
| B, weight 0.5, threshold 43 | 0.62 / 0.51 / 0.56 | 0.07 / 0.21 / 0.10 |

**Dense fog, late winter** (next winter has 6 dense hours in 2 spells: nothing can be concluded):

| | Recall / precision / F1 |
|---|---|
| Production A (70) | 0.65 / 0.50 / 0.56 |
| Production B (70) | 0.93 / 0.27 / 0.42 |
| B, threshold 81 | 0.88 / 0.40 / 0.55 |
| B, threshold 85 | 0.82 / 0.48 / 0.61 |

**Conclusion: there is no defensible precision improvement from re-tuning thresholds or weights.**
- Every tuned setting improved precision in the late-winter test.
- Every one collapsed in the next-winter test:
  - the best tuned variant kept 18% of fog hours;
  - production B kept 46%.
- The development data come from the same winter as the first test period. The second winter behaves differently: the forecast visibility never went below 1 km in Nov–Dec 2026 (VISIBILITY_BIAS_ANALYSIS.md).
- A tuning that only survives within one winter is overfitting to that winter. **Thresholds stay at 45 and 70.**

## 5. Calibration: can the score be read as a probability?

- **Method.** Histogram binning, in 10-point score bins, fitted on development and applied unchanged to both test periods pooled (4,289 hours, fog base rate 6.6%).
- **Brier scores are computed only for these fitted probabilities**, never for the raw 0–100 score.

| Fog | Brier | Brier, development climatology (20.6%) | Brier, test's own base rate (oracle) | ECE |
|---|---|---|---|---|
| A, calibrated | 0.068 | 0.081 | 0.062 | 0.100 |
| B, calibrated | 0.051 | 0.081 | 0.062 | 0.040 |

**Reliability of B on the test periods:**

| B score bin | 0–10 | 10–20 | 20–30 | 30–40 | 40–50 | 50–60 | 60–70 | 70–80 | 80–90 | 90–100 |
|---|---|---|---|---|---|---|---|---|---|---|
| Probability fitted on development | 0.007 | 0.030 | 0.096 | 0.129 | 0.246 | 0.263 | 0.301 | 0.469 | 0.593 | 0.801 |
| Observed frequency in test | 0.001 | 0.014 | 0.050 | 0.086 | 0.124 | 0.143 | 0.253 | 0.173 | 0.457 | 0.743 |
| Test hours | 1,894 | 631 | 462 | 370 | 290 | 223 | 170 | 98 | 81 | 70 |

**Reading:**
- B's score is **monotone and informative**: fog frequency rises from 0.1% to 74% across the bins.
- After calibration it beats a forecast of the test period's own base rate (Brier 0.051 vs 0.062). Calibrated A does not (0.068).
- But the development-fitted probabilities are **too high in every bin of the test**, roughly double in the middle bins. Fog was three times as common in development (20.6%) as in the test periods (6.6%). The probability of fog given a score is not stable across seasons.
- **The risk score must not be presented as a probability.** Nothing in the app does so.
- Any recalibration is equivalent to changing thresholds, which section 4 showed does not transfer between winters. Calibration is not implemented.

Dense fog: test base rate 1.5%. Calibrated B Brier 0.0106 vs 0.0154 for development climatology; ECE 0.007. There are too few dense hours in the test periods (63) to judge reliability by bin.

## Was machine learning tried?

No. The useful signal is a handful of physical inputs, already combined. And section 4 shows that even a two-parameter adjustment does not survive a change of winter. A learned model with more parameters would overfit faster, and there are only about 134 independent fog spells to learn from. A forecast-source change (VISIBILITY_BIAS_ANALYSIS.md, section 2.5) is a better next experiment than a more complex score.
