# Why forecast visibility is wrong: bias analysis and forecast sources

Date: 20 December 2026. Numbers come from `analysis/fog_study.py` → `analysis/results/study_results.json`
(sections `bias` and `sources`), except where stated.

## Short answer

- **The problem is the forecast visibility field, not the parser and not a few outliers.**
  - Across 7,252 hours the forecast median was **10.2 km**; the airport median was **2.1 km**.
  - The forecast was more than twice as clear as observed in **88%** of hours. It was within a factor of 2 in only 10%.
  - This holds at both airports, in every time band and in every month.
- **The haze of the Indo-Gangetic winter is the main reason.**
  - Most hours are not fog. They are 1–5 km of haze and mist (METAR codes HZ and BR), which the forecast field calls 10–15 km.
  - In fog hours the field is worse still: median forecast 10.1 km in Delhi when the airport measured 600 m.
- **The forecast humidity inputs are usable.**
  - Forecast temperature, dew point and wind are close to the airport's on average: dew-point depression bias +0.3 °C overall, +1.0 °C in fog hours.
  - The forecast dew-point depression and relative humidity separate fog hours from others well.
  - That is why the physics term helps recall, and why it also over-warns: near-saturation is common on nights that stay hazy rather than foggy.
- **A different model's inputs look better.**
  - Feeding UK Met Office (`ukmo_seamless`) inputs into the unchanged Model B formula raised fog precision from 37% to 46% (+9 points, 95% interval +6 to +13) for a small loss in recall (−3 points, −7 to +1).
  - The gain appeared in all three periods, including the held-out next winter.
  - It is the most promising lead found. It is **exploratory** (see section 5) and is not deployed.

## 2.1 Provenance of the forecasts

| Item | What is known |
|---|---|
| Endpoint | `historical-forecast-api.open-meteo.com/v1/forecast`, `models=best_match`, `timezone=Asia/Kolkata` |
| Grid point | Each airport's coordinates (VIDP 28.5667, 77.1167; VILK 26.7606, 80.8893) |
| Valid time | Each hourly value's timestamp (IST from the API, stored as UTC) |
| Issue time | **Not available.** The API does not say which model run produced an hour. |
| Lead time | **Not available.** The API joins the first hours of successive runs, so leads are short (a few hours). The exact lead per hour is unknown. |
| Underlying model | **Not known.** `best_match` picks a model per variable and location. Which one supplied visibility here is not reported. |
| Timezone | Requested in IST; converted to UTC on storage; METAR matched in UTC (±20 minutes) |

**What this backtest is:** short-lead forecasts reconstructed after the fact, scored with today's model.
**What it is not:** archived day-ahead forecasts, or what any user saw.

## 2.2 Where the bias is

**Distribution** (scored hours; forecast uncapped):

| Quantile | 5% | 25% | 50% | 75% | 95% | 99% |
|---|---|---|---|---|---|---|
| Forecast (m) | 1,920 | 6,860 | 10,180 | 14,820 | 21,920 | 24,600 |
| Observed (m) | 500 | 1,400 | 2,100 | 3,000 | 4,800 | 5,000 |

- 51% of forecast hours were 10 km or more.
- Only 0.5% of observed hours exceeded 5 km.
- The bias is not driven by a few extremes. The whole forecast distribution sits about 2 doublings (log₂ ratio +1.9) above the observed one.

**By station:**

| | Hours | Median forecast | Median observed | Forecast > 2× too clear | Mean bias |
|---|---|---|---|---|---|
| Delhi (VIDP) | 3,659 | 12,960 m | 2,100 m | 90% | +6,349 m |
| Lucknow (VILK) | 3,593 | 8,780 m | 2,000 m | 86% | +5,544 m |

**By time of day (IST)**, as median log₂(forecast ÷ observed); +2 means four times too clear:

| Band | VIDP | VILK | Observed fog share (both) |
|---|---|---|---|
| Night 21–03 | +1.84 | +1.76 | 10% |
| Early morning 03–09 | +2.05 | +2.00 | 25% |
| **Late morning 09–12** | **+2.74** | **+2.32** | 22% |
| Afternoon 12–18 | +2.00 | +1.45 | 2% |
| Evening 18–21 | +1.74 | +1.55 | 1% |

- The worst band is late morning, when fog and haze linger but the forecast clears quickly.
- In Delhi, 97% of late-morning hours were forecast more than twice too clear.

**By what the airport observed:**

| Observed class | VIDP: hours / median forecast / median observed | VILK: hours / median forecast / median observed |
|---|---|---|
| Dense < 200 m | 73 / **180 m** / 100 m | 120 / 820 m / 100 m |
| Fog 200 m–1 km | 403 / **10,120 m** / 600 m | 287 / 5,300 m / 600 m |
| Poor 1–2 km | 1,153 / 11,700 m / 1,500 m | 957 / 7,600 m / 1,500 m |
| Haze 2–5 km | 1,870 / 14,120 m / 2,700 m | 2,026 / 10,140 m / 3,000 m |
| 5 km or more | 160 / 23,040 m / 5,000 m | 203 / 18,120 m / 5,000 m |

**When dense fog is forecast, it tends to be right; most fog is not forecast at all.** By forecast visibility bin, the share of hours the airport saw under 1 km:

| Forecast | < 200 m | 200–600 m | 600 m–1.2 km | 1.2–2 km | 2–5 km | 5–10 km | ≥ 10 km |
|---|---|---|---|---|---|---|---|
| Hours | 222 | 76 | 39 | 30 | 335 | 2,849 | 3,701 |
| Observed fog share | 78% | 83% | 64% | 57% | 34% | 8.5% | 6.7% |

The forecast field almost never goes low (367 of 7,252 hours under 2 km). Fog in the 5–10 km and ≥ 10 km bins accounts for most of Model A's misses.

**By month**, as the median forecast in fog hours:

| | Nov 2025 | Dec 2025 | Jan 2026 | Feb 2026 | Nov 2026 | Dec 2026 (to 17th) |
|---|---|---|---|---|---|---|
| Fog hours | 27 | 437 | 250 | 55 | 67 | 47 |
| Forecast < 1 km in those fog hours | 0 | 140 | 92 | 24 | **0** | **0** |
| Lowest forecast in the month | 4,440 m | 60 m | 60 m | 80 m | 1,920 m | 1,040 m |

- In the early-season months (Nov 2025, Nov–Dec 2026) the forecast never went below 1 km, even in fog. **Model A therefore detected nothing** in Nov–Dec 2026 (0 of 114 fog hours).
- Whether that reflects the season (shallower early-season fog) or a change in what `best_match` serves cannot be told from this data.
- Either way it is a non-stationarity that any tuning must survive (MODEL_ABLATION_REPORT.md, section 4).

**By lead time:** **not possible** with this backtest, which has no lead times. The live archive records lead (0–30 h) for every hour and will answer this once pairs accumulate.

**METAR weather codes by observed class:**

| Observed class | Codes |
|---|---|
| < 200 m | FG 191 |
| 200 m–1 km | FG 659, FU (smoke) 23 |
| 1–2 km | BR 1,454, HZ 470, FU 143 |
| 2–5 km | HZ 2,236, BR 1,572, FU 74 |

The parser is reading genuine reports. Winter haze at 1–5 km is real and is the regime the forecast misjudges most often.

## 2.3 Weather inputs against the airport (association, not causation)

**Forecast inputs minus METAR**, same hours:

| | All hours (mean / median) | Fog hours (mean / median) |
|---|---|---|
| Temperature | +0.11 / 0.0 °C | +0.85 / +0.5 °C |
| Dew point | −0.20 / −0.3 °C | −0.14 / −0.1 °C |
| Dew-point depression | +0.32 / +0.4 °C | +0.99 / +0.5 °C |
| Wind | −1.2 / −1.0 km/h | −1.0 / −1.1 km/h |

**Observed fog frequency by forecast input** (base rate 12.2%):

| Forecast dew-point depression | < 0.5 °C | 0.5–1 | 1–1.5 | 1.5–2.5 | 2.5–4 | 4–6 | ≥ 6 |
|---|---|---|---|---|---|---|---|
| Hours | 441 | 337 | 402 | 856 | 1,066 | 1,154 | 2,996 |
| Fog share | 68% | 39% | 20% | 15% | 8.5% | 6.3% | 2.5% |
| Dense share | 30% | 11% | 2.5% | 0.5% | 0.7% | 0.2% | 0.03% |

| Forecast RH | < 80% | 80–90% | 90–95% | ≥ 95% |
|---|---|---|---|---|
| Fog share | 3.9% | 12% | 21% | 61% |

| Forecast wind | < 3 km/h | 3–5 | 5–10 | 10–15 | ≥ 15 |
|---|---|---|---|---|---|
| Fog share | 20% | 15% | 9.3% | 2.5% | 5.3% (57 hours) |

| 3-hour temperature change | cooling > 2 °C | cooling 0.5–2 | steady | warming 0.5–2 | warming > 2 |
|---|---|---|---|---|---|
| Fog share | 4.4% | 14% | 20% | 19% | 14% |

**Reading:**
- Near-saturation is strongly associated with fog. That is why the dew-point term raises recall.
- Even at a depression under 0.5 °C, 32% of hours were not fog. That is why it also raises false alarms.
- Rapid cooling, typical of early evening, is associated with *less* fog than steady temperatures, which are typical of the small hours.
- These are associations in two winters at two airports. They do not show that any input causes fog, and they do not justify adding a new factor without a held-out test.

## 2.4 Alternative forecast sources

What was checked (live API calls, Delhi and Lucknow, 20 Dec 2026):

| Source (Open-Meteo `models=`) | Visibility? | What the field looks like |
|---|---|---|
| `best_match` (current) | Yes | 1,094 distinct values; minimum 60 m |
| `ukmo_seamless` | Yes | 822 distinct values; minimum 40 m; median 13.7 km |
| `kma_seamless` | Yes, but **only for winter 2025–26** in the historical API | Minimum 40 m; median 23.6 km |
| `gfs_seamless` | Yes, but **degenerate**: 38 distinct values, never below 4.2 km, usually 24.1 km | Useless for fog |
| `cma_grapes_global` | Yes, but **degenerate**: 24 values, usually 30 km | Useless for fog |
| `ecmwf_ifs025`, `icon_seamless` | **No** visibility (temperature, dew point and wind only) | Physics inputs only |
| `ecmwf_aifs025_single`, `jma`, `gem`, `meteofrance` | No visibility | Not tested further |
| `gfs_graphcast025`, `bom_access_global` | No data returned | |

Other sources considered and **not** verified here:
- IMD fog products: no open, documented point API was found.
- Commercial APIs: they would need keys and a licence review. None was added.

The Open-Meteo data used carries CC BY 4.0 attribution. Open-Meteo's free API is for non-commercial use. **Check the licence of any upstream model** (for example the Met Office data) before production use.

## 2.5 Source comparison on identical hours

- **Setup.**
  - Same 7,192 scored hours for every source in the common set. 60 hours lack CMA data; KMA is excluded because its next-winter data are missing.
  - Same Model B formula, same thresholds (45 and 70).
  - Nothing tuned.
- **Interval method.** The paired 95% interval against production (`best_match`) Model B uses the night-block bootstrap: 5-night blocks, 2,000 replicates.

| Inputs | Fog recall | Fog precision | Fog F1 | Fog AP | Dense recall | Dense precision | Dense F1 |
|---|---|---|---|---|---|---|---|
| **best_match (production)** | 0.785 | 0.369 | 0.502 | 0.557 | 0.880 | 0.217 | 0.348 |
| **ukmo_seamless** | 0.751 | **0.462** | **0.572** | **0.596** | 0.750 | 0.256 | 0.382 |
| best_match, physics only | 0.659 | 0.357 | 0.463 | 0.479 | 0.854 | 0.223 | 0.354 |
| ukmo, physics only | 0.657 | 0.462 | 0.542 | 0.531 | 0.729 | 0.257 | 0.380 |
| ecmwf_ifs025, physics only | 0.673 | 0.348 | 0.459 | 0.469 | 0.833 | 0.199 | 0.322 |
| icon_seamless, physics only | 0.795 | 0.274 | 0.408 | 0.437 | 0.885 | 0.130 | 0.227 |
| gfs_seamless | 0.002 | 0.083 | 0.005 | 0.130 | 0 | 0 | 0 |
| cma_grapes_global | 0.017 | 0.206 | 0.032 | 0.220 | 0.016 | 0.214 | 0.029 |

**UKMO inputs minus production, paired** (95% interval):

| | Fog | Dense |
|---|---|---|
| Recall | −0.034 (−0.072 to +0.011) | −0.130 (−0.213 to −0.058) |
| Precision | **+0.093 (+0.059 to +0.128)** | +0.040 (+0.005 to +0.078) |
| F1 | **+0.070 (+0.040 to +0.102)** | +0.034 (−0.009 to +0.078) |

**Fog, by period:**

| Period | Production B (recall / precision / F1) | UKMO B (recall / precision / F1) |
|---|---|---|
| Development (15 Nov 2025 – 15 Jan 2026) | 0.83 / 0.45 / 0.58 | 0.74 / 0.59 / 0.66 |
| Late winter (16 Jan – 28 Feb 2026) | 0.87 / 0.27 / 0.42 | 0.85 / 0.45 / 0.59 |
| Next winter (1 Nov – 17 Dec 2026) | 0.46 / 0.22 / 0.29 | 0.69 / 0.22 / 0.34 |

**How much to trust this:**

- **For it:**
  - No parameter was tuned.
  - The precision gain is paired, is clear of zero under the night-block bootstrap, and points the same way in all three periods.
  - UKMO's physics-only variant shows the same precision gain, so the improvement comes from its temperature and dew-point fields, not only its visibility.
- **Against it:**
  - It is the best of five candidate sources picked on this data. That selection alone favours the winner.
  - It costs dense-fog recall (−13 points), which is the costliest miss for a driver.
  - The historical API gives short-lead forecasts; UKMO's day-ahead skill is not tested.
  - Next winter's gain is small and comes from recall, not precision.
- **Status:** a candidate for prospective testing, not a result. FORWARD_VALIDATION_PLAN.md describes how to test it alongside production without changing what users see.

## Reproduce

```
python analysis/fetch_sources.py    # a few minutes; downloads alternative-model forecasts (no keys) to analysis/data/
python analysis/fog_study.py        # bias + source sections
```
