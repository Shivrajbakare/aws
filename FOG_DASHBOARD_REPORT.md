# Prediction Accuracy dashboard: report

This report covers what was built, what the data shows, and what it cannot show yet. The rules
behind every number are in `FOG_VALIDATION_METHODOLOGY.md`. All figures below were produced on
20 December 2026 from real Open-Meteo forecasts and real METAR reports. None are illustrative.

## What was built

| Part | Files |
|---|---|
| METAR ingestion: IEM, with aviationweather.gov as fallback; raw-report parser, quality flags, deduplication, matching | `src/kabniklein/observations.py`, `stations.py` |
| Forecast archive: immutable hourly snapshots, observation store, incremental pairing, hourly job | `src/kabniklein/archive.py` |
| Evaluation: confusion tables, Wilson intervals, visibility errors, A vs B McNemar, time-of-day and lead-time buckets, worst failures | `src/kabniklein/evaluation.py` |
| Dashboard service: three separate sources, filters, validation | `src/kabniklein/accuracy.py` |
| API: `GET /api/accuracy`, `GET /accuracy.js`; Lambda `validation_handler` | `src/kabniklein/app.py` |
| Backtest builder and its bundled dataset (252 KB gzip) | `scripts/build_backtest.py`, `src/kabniklein/data/backtest_pairs.json.gz` |
| Infrastructure: `ValidationFunction` (hourly at :20), two routes, `validation/forecasts/` expiry after 400 days | `template.yaml` |
| UI: the "Prediction accuracy" tab | `src/kabniklein/web/accuracy.js`, hooks and styles in `index.html` |
| Model version constant | `MODEL_VERSION = "risk-v2-2026-12"` in `model.py` |

### The tab, section by section

1. **KPI row** (Model B, which is what the app shows):
   - share of fog hours flagged;
   - share of dense-fog hours flagged;
   - **dense-fog hours missed**, with a red outline;
   - share of fog warnings that verified;
   - visibility forecast error;
   - hours scored.

   Each tile shows its period and sample size, and its 95% CI where it has one.
2. **Forecast against what the airport saw.** One chart in two panels on a shared time axis:
   - top: forecast and observed visibility on a log scale, with hairlines at 200 m and 1 km;
   - bottom: Model A and Model B scores, with hairlines at 45 and 70;
   - beneath both: a strip of the observed class, ▼ markers for missed fog and ○ for false alarms.

   Controls:
   - station;
   - a window of 3 days, 7 days, 30 days or the whole period;
   - Earlier and Later buttons;
   - a crosshair tooltip;
   - a table view.
3. **Hits, misses and false alarms.** The confusion matrix as counts, switchable between fog and
   dense fog and between Model A and Model B. All metrics are shown with their CIs. A note
   explains why accuracy flatters a model when most hours are clear.
4. **Baseline against the full model.** A dot plot with CI whiskers. Model A uses slot 1 (blue) and
   Model B slot 2 (orange). B is deliberately not green, which would imply "better". The plot
   comes with a table view and a verdict written from the two McNemar tests.
5. **Delhi and Lucknow separately.** A per-station table. Clicking a row filters the whole report to
   that airport.
6. **By time of day (IST).** Grouped bars of fog recall for A and B. Buckets with fewer than 10 fog
   hours are drawn pale.
7. **By lead time.** Shown only for archived live forecasts. The backtest and the replay explain
   why they have none.
8. **Where we get it wrong.** Failure totals, patterns computed from the data, and the worst cases
   with their raw METAR. Missed dense fog is listed first.

Data sources are selected with pills: Live archive, Backtest, 23 Dec 2025 replay. Dates are IST
dates and quick periods are offered. The URL keeps the state (`?mode=accuracy&source=…`).

The tab opens on the live archive when it has enough data, otherwise on the labelled backtest. The
live view then shows "Not enough validated observations yet" and explains why the history can't be
rebuilt.

## Results

### Backtest: both winters, both airports

Data: 7,344 station-hours, of which 7,252 were scored. 92 had no usable report within ±20 min and
are not counted. Period: 15 Nov 2025 – 28 Feb 2026 and 1 Nov – 17 Dec 2026 (IST).

| Fog (under 1 km) | Model A: visibility only | Model B: full |
|---|---|---|
| Fog hours caught (recall) | 30% (262/883), CI 22–36% | **78%** (692/883), CI 72–84% |
| Warnings that verified (precision) | **78%** (262/337), CI 68–88% | 37% (692/1,876), CI 28–45% |
| Fog-free hours flagged (false-positive rate) | 1.2% | 18.6% |
| F1 | 0.43 | 0.50 |

| Dense fog (under 200 m) | Model A | Model B |
|---|---|---|
| Dense hours caught | 56% (109/193), CI 44–68% | **88%** (170/193), CI 81–93% |
| Dense warnings that verified | **36%** | 22% |
| Dense hours missed | 84 | **23** |
| F1 | **0.44** | 0.35 |

Intervals are 95% night-block bootstrap intervals (see STATISTICAL_AUDIT_REPORT.md). An earlier
version of this report gave Wilson intervals, which assume independent hours and were 1.4–3.8 times
too narrow.

**A vs B (paired differences, night-block bootstrap).**
- **Disagreements.**
  - B caught 430 fog hours that A missed; A caught none that B missed. Dense fog: 61 to 0.
  - B raised 1,109 fog false alarms that A did not; A raised none that B did not.
  - This is **by construction**: Model B's score is never below Model A's.
  - The earlier "p < 0.001" McNemar results tested exactly that, and treated correlated hours as independent. They are withdrawn as evidence.
- **Differences, B − A (95% interval):**

  | | Fog | Dense |
  |---|---|---|
  | Recall | +0.49 (0.44 to 0.54) | +0.32 (0.20 to 0.42) |
  | Precision | −0.41 (−0.51 to −0.33) | −0.15 (−0.24 to −0.07) |
  | F1 | +0.07 (−0.01 to +0.16): no clear difference | **−0.09 (−0.19 to −0.02)** |
- **Verdict.** The physics adjustments are a **trade-off, not an improvement on every measure**.
  They catch much more fog and dense fog, at the cost of far more false alarms. For dense fog, F1
  is lower with B than with A.
- **Near-misses.** 723 of B's 1,184 fog false alarms were hours the airport measured 1–2 km
  (haze or mist). The other 461 were clearer than that.

**Visibility forecasts are biased far too clear.**

| | Median forecast | Median observed | MAE | Bias |
|---|---|---|---|---|
| All hours | 10 km | 2.1 km | 6.0 km | +6.0 km |
| Fog hours | 6.0 km | 600 m | | |

Only 10% of forecasts were within a factor of 2 of the measurement. In the 193 dense-fog hours,
forecast visibility went below 200 m only 81 times. This is why the visibility-only baseline misses
so much fog.

**By airport and by period.** Delhi and Lucknow are never pooled in the table below.

| Period | Airport | Hours | Fog / dense hours | B fog recall | B fog precision | B dense recall (95% CI) | Dense missed |
|---|---|---|---|---|---|---|---|
| Nov 2025 – Feb 2026 | Delhi | 2,532 | 433 / 73 | 76% | 49% | 90% (82–95%) | 7 |
| Nov 2025 – Feb 2026 | Lucknow | 2,466 | 336 / 114 | 92% | 33% | 90% (84–95%) | 11 |
| Nov – 17 Dec 2026 | Delhi | 1,127 | 43 / 0 | 33% | 14% | no dense fog observed | 0 |
| Nov – 17 Dec 2026 | Lucknow | 1,127 | 71 / 6 | 54% | 25% | 17% (3–56%), small sample | 5 |

The current winter is very different so far. There has been little fog, and Model B caught 1 of
6 dense-fog hours at Lucknow. That is too few events to judge, but it is a warning that last
winter's numbers may not carry over. Model A caught **none** of the 114 fog hours this season.

**Time of day.** Model B's fog recall by IST window, all hours scored:

| IST window | Fog hours | B recall |
|---|---|---|
| 00–03 | 133 | 89% |
| 03–06 | 173 | 94% |
| 06–09 | 270 | 89% |
| 09–12 | 202 | 62% |
| 12–15 | 34 | 18% |

The model is strongest overnight and weakest once the forecast says fog has lifted.

**Not fog.** 24 hours under 1 km were reported as smoke or haze, all at Delhi.

### Replay: 23 December 2025 (original model, road segments, one hand-picked day)

The fog event, Model B against Model A:

| | Model B | Model A |
|---|---|---|
| TP | 55 | 19 |
| FN | 11 | 47 |
| FP | 4 | 0 |
| TN | 26 | 30 |

The dense event: Model B had TP 19, FN 6 and FP 15; Model A had TP 8, FN 17 and FP 8. These match
`/api/replay`'s verification exactly, and a test checks that.

Only 4 to 7 hours separate the models on false alarms. That is too few to judge, and the dashboard
says so.

### Live archive

There is **no live archive yet**: the validation job has never been deployed, and deploying it was
not part of this task.

The job was run twice locally against a folder, on 20 Dec 2026 at 10:17 UTC, using real
Open-Meteo and IEM calls. It wrote one snapshot with 30 future hours per station and two
observation files. The second run in the same hour wrote nothing, which shows it is idempotent. No
pairs exist yet because no archived hour has settled.

**Genuine forecast-ahead validated observations so far: 0.**

## What needs AWS, and what works without it

| Works offline (`python scripts/local_server.py`) | Needs the deployed stack |
|---|---|
| The whole tab for the backtest and the replay | The hourly `ValidationFunction` filling `validation/` in S3 |
| The live view's empty state | Live accuracy and lead-time numbers |
| The archive job against a local folder (`VALIDATION_DIR`) | |

**Cost after deploying.**
- 24 short Lambda runs a day.
- About 49 S3 requests a run at steady state (about 43 reads and 6 writes), measured with a counting store. Before this phase's batching fix it was about 190, not the 50 stated here earlier.
- About 15 KB stored per hour.

This is inside the free tier and adds no new service.

## Demo script (2 minutes)

1. Open `?mode=accuracy`. The tab opens on the **backtest**, and its label says short-lead and
   retrospective.
2. Read the KPI row: 78% of fog hours and 88% of dense-fog hours flagged, but only 37% of fog
   warnings verified, and 23 dense-fog hours missed.
3. In the timeline, step back to January 2026 at Lucknow and hover over a ▼ to show a missed hour.
   The "Where we get it wrong" list shows the raw METAR for the worst cases.
4. In the comparison, point out that B is orange, not green, and say "trade-off, not a free
   improvement".
5. Click **Live archive** and show the honest empty state and the reason the past can't be
   reconstructed.
6. Click **Nov–Dec 2026** to show the current season's much weaker numbers.

## Tests

The suite has 96 new tests. The full suite is **251 tests, all passing**: 155 from the audit plus
96 new.

| Test file | What it covers |
|---|---|
| `tests/test_observations.py` | METAR parsing and units, missing and invalid reports, delayed reports, deduplication, matching, and both sources failing |
| `tests/test_archive.py` | Immutable snapshots, lead time, UTC/IST handling, missing fields, invalid timestamps, multiple stations, delayed fill-in, the end-to-end job, storage failure |
| `tests/test_evaluation.py` | Hand-calculated scores (Wilson intervals, F1, McNemar, MAE/RMSE), perfect, all-wrong, imbalanced, missing, duplicate and lead-bucket cases |
| `tests/test_accuracy_api.py` | Valid and invalid parameters, empty data, a large range with gzip, partial data, S3 failure, offline mode, the validation Lambda, and replay consistency |
| `tests/test_frontend.py` | Script parses, no hard-coded metrics, palette rules, and six headless-browser runs: render, filter, empty state, default source, API error, phone width |

## Limitations

- **No genuine day-ahead evaluation exists yet.** It starts the hour the job is deployed, and a
  meaningful winter sample needs weeks of fog season.
- **Coverage.** There are two airports, and they act as regional proxies.
- **Backtest provenance.** Forecasts are short-lead, recomputed with today's model, and
  `best_match` can change underneath it.
- **Thresholds were not tuned.** Model B's score thresholds (45 and 70) are the app's bands. The
  data suggests they over-warn, but changing them on the same data that judges them would overfit.
  That is a decision for a held-out winter.
