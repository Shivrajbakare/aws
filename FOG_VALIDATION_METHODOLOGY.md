# Fog validation methodology

How Kab Niklein checks its fog forecasts against what really happened, and the rules that keep the
numbers honest. Code: `src/kabniklein/observations.py`, `archive.py`, `evaluation.py`, `accuracy.py`.

## 1. The question, and what can answer it

> How accurately does Kab Niklein predict winter fog compared with observed weather?

A fair answer needs **what the model said before the event**, compared with **what was measured at
the time**. Three data sources exist. They are never pooled together:

| Source | What it is | What it can show | What it cannot show |
|---|---|---|---|
| **Live archive** | Forecasts saved the moment the hourly job fetched them, paired with METAR reports once the hour has passed | Genuine forecast-ahead accuracy, by lead time | Anything before the job was first deployed |
| **Backtest** | Today's model re-run on Open-Meteo's *Historical Forecast* data at each airport, for Nov 2025–Feb 2026 and Nov–mid Dec 2026 | How the current model behaves on short-lead forecasts over two winters | Day-ahead accuracy; what users actually saw |
| **Replay** | The existing 23 Dec 2025 fog-day file, scored as shipped (original model, road segments nearest each airport) | One worked example | Typical performance (the day was chosen *because* it was foggy) |

### Why past day-ahead forecasts can't be rebuilt

This was checked in December 2026 against the live services:

- Open-Meteo's **Previous Runs API** keeps what earlier model runs predicted (`*_previous_day1`, "the
  value that was predicted 24 hours before valid time"). But **visibility is not one of its
  variables**: requests for `visibility_previous_day1` came back with all 48 values null.
  Temperature, dew point and wind are available, so the physics half of the model could be
  backtested at day-ahead lead, but not the visibility half.
- The **Historical Forecast API** does have visibility, but it "stitches together the first few
  hours of each model run". That makes it a continuous series of **short-lead** forecasts.
- So a genuine day-ahead visibility backtest is impossible after the fact. The only honest route is
  to **archive forecasts when they are made**, which is what the validation job does. The backtest is
  labelled short-lead everywhere it appears.

## 2. Observations (ground truth)

**Stations.** Two airports report METAR every 30 minutes: Delhi IGI (VIDP) and Lucknow
(VILK). IEM also lists Agra (VIAG), Kanpur (VIKA) and Hindon (VIDX), but all three returned no data.

**Sources.**
- **Iowa Environmental Mesonet (IEM)** is the primary source. It keeps years of history and returns
  the raw report. Requests are throttled to about 1 per second.
- **aviationweather.gov** is the fallback for recent hours. It keeps 30 days and allows 100
  requests per minute, and returns `receiptTime`, which shows when a report arrived late.

**Visibility is parsed from the raw METAR.** IEM's `vsby` column is in rounded statute miles: a
reported "0050" (50 m) becomes 0.03 mi, which converts to 48 m. The parser reads the observation
part of the report only, never the trend (`BECMG`, `TEMPO`) or the remarks. It handles:
- the 4-digit metre group;
- `9999` and `CAVOK`, both meaning 10 km or more;
- `NDV`;
- statute miles (`1 1/2SM`, `M1/4SM`, `P6SM`);
- `COR`, `SPECI`, `AUTO`;
- negative temperatures (`M01`);
- wind in KT, MPS or KMH, converted to km/h.

**Quality flags.**

Flags that make a report unusable, so it is excluded from scoring:

| Flag | Meaning |
|---|---|
| `no_visibility` | the report has no readable visibility |
| `time_mismatch` | the report's own day and time differ from the source timestamp |
| `unparseable` | the report names another station |

Flags that are recorded but don't exclude the report:

| Flag | Meaning |
|---|---|
| `vis_ge_10km` | visibility of 10 km or more |
| `fog_reported_with_vis_ge_1km` | FG reported with visibility of 1 km or more (shallow, patchy or partial fog excepted) |
| `low_vis_without_obscuration_code` | visibility under 1 km with no obscuration code |
| `dew_point_above_temperature` | dew point above air temperature |
| `source_visibility_disagrees` | the source's own visibility field differs from the parsed value |

**Deduplication.**
- Key: (station, observation time, METAR/SPECI).
- A usable report beats an unusable one, and a `COR` correction beats the original. Otherwise the
  first archived copy stays.
- The same report arriving twice changes nothing.

**Missing data is never invented.** An hour with no usable report within ±20 minutes is
stored as `obs_status: "missing"` with no visibility value. It is reported in coverage, never
scored, and never counted as a correct "no fog".

**Airports are proxies.** An airport sensor measures one point. The dashboard states each
airport's distance to the featured route: VIDP is 16.4 km away and VILK 1.4 km. In the replay,
the forecast point is a road segment 22.5 km (Noida) or 11.2 km (Lucknow) from the airport.

## 3. Forecast snapshots

Each hourly run calls Open-Meteo (`best_match`) at both airports' coordinates. The request is
the same one the live app makes, with times in IST and starting at today's 00:00. Both stations go
through `model.build_grid` exactly as road segments are scored, so persistence and the
uncertainty floor behave the same. The snapshot keeps only hours that were still in the future
when fetched (`0 < lead ≤ 30 h`).

Each row stores:
- `valid_utc` and `valid_ist`, kept separately;
- `lead_h`;
- visibility, temperature, dew point, RH (Magnus formula) and wind;
- `vis_risk` (Model A), `physics_risk` and `risk` (Model B);
- the `uncertain` flag.

The snapshot header records the provider, the model, `retrieved_at` (UTC) and
`model_version` (`MODEL_VERSION` in `model.py`, currently `risk-v2-2026-12`).

`issue_time` is **null**. Open-Meteo doesn't say which model run it served, so lead time is
counted from retrieval, and the true lead is longer by the model's data delay. We record this
rather than guess.

**Immutability.**
- A snapshot's key is its retrieval hour: `validation/forecasts/YYYY/MM/DD/HH.json`.
- A second run in the same hour finds the file and leaves it alone, so a forecast is never
  overwritten with a later one.
- Nothing about users, trips or GPS positions is stored.

## 4. Pairing

Forecasts and observations are joined on the valid hour, in UTC:

- **Settling.** A forecast hour is paired only once it is 3 hours old, so delayed METARs can arrive.
- **Staying open.** A snapshot stays "pending" until its last hour settles. Until then each run
  re-pairs it, so a report that turns up late fills a `missing` pair. A scored pair is never
  turned back into a missing one.
- **Matching.** The pair uses the usable report closest to the valid hour within ±20 minutes. A
  routine METAR is preferred over a SPECI when they are equally close.
- **No forecast after the event.** A forecast retrieved at or after its own valid hour is never
  paired. This is checked again at pairing time as well as at snapshot time.
- **No duplicates.** Pairs are keyed by (station, valid hour, retrieval time), so rerunning
  inserts nothing.
- **Headline sample.** One pair per station-hour: the latest forecast made **at least 1 hour
  ahead**, which is what someone checking the app an hour before leaving would have seen.
- **Lead-time buckets.** 0–3, 3–6, 6–12 and 12–24 h. Within a bucket, one pair per station-hour.
  Only buckets that contain data are shown.

## 5. What counts as fog

Observed classes, by visibility measured at the airport:

| Class | Visibility | Basis |
|---|---|---|
| dense | under 200 m | IMD "dense fog" |
| fog | 200 m – 1 km | WMO fog definition |
| poor | 1–2 km | |
| clear | 2 km or more | |

METAR weather codes are a cross-check, not the definition. For hours under 1 km, the
dashboard shows the split between fog (FG), mist (BR), smoke (FU) and haze (HZ).

Each event is scored as a yes/no question:

| Event | Observed "yes" | Model "yes" |
|---|---|---|
| Fog | visibility under 1,000 m | score ≥ 45 (the app's "Fog likely" band) |
| Dense fog | visibility under 200 m | score ≥ 70 (the app's "Dense fog likely" band) |

The thresholds are the app's own bands, unchanged. We do **not** assume a score of 70 means
"under 200 m". The score is an index, and the evaluation measures how often each band is met by
the observed condition.

## 6. Models compared

| | Inputs | Score |
|---|---|---|
| **Model A** (baseline) | forecast visibility only | `visibility_risk(vis)`: no physics, persistence or floor |
| **Model B** (full, what the app shows) | visibility, dew-point depression, wind, time of day, morning persistence, uncertainty floor | `build_grid` risk |

Both are scored on **exactly the same pairs with the same thresholds**.

## 7. Metrics

- **Confusion table** per model and event: TP, FP, FN and TN, plus accuracy, precision,
  recall (POD), F1, specificity, false-alarm rate (FPR), miss rate (FNR), false-alarm ratio and CSI.
- **Uncertainty.** Every rate carries its numerator and denominator.
  - **Headline rates and all A/B differences** carry a 95% **night-block bootstrap** interval
    (`evaluation.clustered_uncertainty`):
    - station-nights (noon to noon IST) are resampled in circular blocks of 5 consecutive nights;
    - each station is resampled separately;
    - 1,000 replicates, seed 2026.
  - This is needed because fog hours are strongly autocorrelated (lag-1 0.83) and foggy nights
    cluster. The per-rate **Wilson** interval assumes independent hours: it is 1.4–3.8 times too
    narrow here. It is kept only for small breakdowns, labelled as such.
  - With fewer than 10 nights at a station, no interval is shown.
  - Fewer than 10 observed events is flagged `small_sample`.
  - Fewer than 24 scored hours means no metrics at all, only "Not enough validated observations yet".
  - The number of **independent fog spells** is reported next to hour counts.
- **A vs B.** Both models are scored on the same hours. The comparison is the paired difference
  B − A in recall, precision, F1 and false-positive rate, with the night-block interval. It is
  "unclear" when the interval spans zero.
  - Model B's score is never below Model A's, so **B warns whenever A warns**. The API reports
    this (`b_contains_a`). "B catches more" is then built in, and the question is the price paid
    in precision.
  - The hourly exact McNemar counts are still returned for transparency. They are **not used as
    evidence**: they assume independent hours. A single accuracy-based "winner" would reward
    whichever model warns less, because most hours are clear.
- **Threshold sensitivity.** Precision, recall and false-positive rate at thresholds 5–95, and
  the average precision. This is descriptive: thresholds are never changed from it.
- **Ablation.** Model B re-scored with components switched off (`experiments.py`), labelled
  exploratory.
- **Visibility error.** Forecast visibility is compared with observed visibility, both capped at
  10 km (because METAR's 9999 means "10 km or more"). The measures are MAE, RMSE, bias
  (positive means the forecast was too clear), the share within a factor of 2, and the same
  figures for fog hours alone. **No visibility error is ever derived from the risk score.**
- **Not computed.** A Brier score or reliability diagram: the 0–100 score is not a calibrated
  probability.

## 8. Integrity checklist (enforced in code and tests)

| Rule | Where |
|---|---|
| No forecast issued after the event | `make_snapshot` (lead > 0), `pair_snapshot` (retrieved < valid) |
| Valid-time matching, UTC internally, IST for display | `archive.score_stations`, `parse_utc`, `observations.match_hour` |
| One unit system: metres, °C, km/h | `observations.parse_metar` |
| Missing data never counted as correct | `evaluation.scored`, coverage `no_observation` |
| No duplicate pairs | `upsert_pairs`, `select_headline` |
| Evaluation period and sample sizes shown | API `period`, `coverage`, every rate's `num`/`den` |
| Backtest kept separate from live data | `accuracy.SOURCES`, separate files and labels |
| Airports described as proxies | `PROXY_NOTE`, distances in `stations_meta` |
| A and B evaluated identically, model version tracked | `evaluation.table`, `model_version` per pair; mixed versions → warning |
| Uncertainty, no claims from small samples | Night-block bootstrap intervals, independent spell counts, `small_sample`, no interval under 10 nights per station |
| Fixtures never in reported metrics | tests label `source: "test-fixture"`; the API test asserts it never appears |

## 9. Known limitations

- **Two stations.** Results describe the Delhi and Lucknow airports, not the 500 km of road
  between them.
- **Short lead in the backtest.** Day-ahead skill is probably lower than the backtest shows.
- **Model version.** The backtest is recomputed with the current model. It is not what users saw
  in 2025.
- **Unknown model run.** Lead time in the live archive is measured from retrieval, because
  Open-Meteo doesn't say which run it served.
- **Smoke and haze.** Delhi has smoke- and haze-driven low visibility (FU/HZ). It counts as "under
  1 km" but is not fog. The share is shown, not removed.
- **No `best_match` provenance.** Open-Meteo can change which underlying model `best_match` uses.
- **IEM quality control.** IEM states that its archive has "very little quality control". Our flags
  catch obvious inconsistencies only.
