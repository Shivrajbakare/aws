# Changelog

## Unreleased: statistical validation and fog model investigation (uncommitted)

**Corrected:**
- **A/B comparison.** The hourly McNemar "p < 0.001" claims are withdrawn as evidence:
  - Model B warns whenever Model A does, so "B detects more" holds by construction;
  - fog hours are autocorrelated (lag-1 0.83).

  The comparison now uses paired B − A differences with night-block bootstrap intervals. On that basis:
  - fog F1: no clear difference;
  - dense-fog F1: B is lower.
- **Intervals.** Wilson intervals on headline rates were 1.4–3.8 times too narrow. They are replaced by night-block bootstrap intervals (README, FOG_DASHBOARD_REPORT, FOG_VALIDATION_METHODOLOGY, dashboard).
- **"False alarm" labels.** The false-positive rate and the share of warnings that did not verify now carry distinct labels.
- **S3 request estimate.** The validation job made about 190 S3 requests per run at steady state, not about 50.

**Changed:**
- **`archive.run`** reads each observation file once per run and upserts pairs once per run. Output is identical (tested); requests fall to about 49 per run.
- **`evaluation.evaluate`** adds `uncertainty` (night-block bootstrap), `independent_events`, `sensitivity` (thresholds 5–95 and average precision) and `ablation`. `comparison` gains `b_contains_a` and a note on the hourly test.
- **Dashboard:**
  - a source badge (archived / reconstructed / replay);
  - spell counts;
  - bootstrap intervals;
  - a B − A difference table;
  - a rewritten verdict;
  - "If the warning threshold were different" (precision–recall curves);
  - "What each part of Model B adds" (ablation).

**Added:**
- **`resampling.py`:** station-night clusters, block bootstrap, events, autocorrelation, design effect.
- **`experiments.py`:** component ablation that reproduces Model B exactly; threshold sweeps; average precision; chronological split; calibration helpers.
- **`analysis/`** (research code, not deployed): `fog_study.py` and `fetch_sources.py`.
- **Reports:**
  - STATISTICAL_AUDIT_REPORT.md
  - VISIBILITY_BIAS_ANALYSIS.md
  - MODEL_ABLATION_REPORT.md
  - MODEL_IMPROVEMENT_ROADMAP.md
  - FORWARD_VALIDATION_PLAN.md
  - NEXT_FEATURE_DESIGN.md
- **42 tests** (293 total).

**Not changed:**
- Model A and Model B scoring.
- The thresholds (45 and 70).
- Infrastructure.

## Unreleased: Prediction Accuracy and model validation dashboard (uncommitted)

See `FOG_VALIDATION_METHODOLOGY.md` for the rules and `FOG_DASHBOARD_REPORT.md` for the results.

### Added
- **The "Prediction accuracy" tab** (`?mode=accuracy`; `web/accuracy.js`).
  - KPIs.
  - Forecast vs observed visibility, and Model A/B risk, with misses marked.
  - The confusion matrix for fog and dense fog.
  - Baseline vs full model with 95% CIs and McNemar verdicts.
  - Each airport separately, with drill-down.
  - Time of day and lead time.
  - "Where we get it wrong".

  There are three separate data sources (live archive, backtest, replay). Every chart has a table
  view.
- **`GET /api/accuracy`** (`accuracy.py`): validated `source`, `station`, `from` and `to`; 400 on
  bad input, 503 when the archive is unreachable; cached; gzipped. **`GET /accuracy.js`** serves
  the tab's script.
- **`observations.py`.**
  - METAR from IEM, with aviationweather.gov as fallback.
  - The parser reads visibility in metres from the raw report, not IEM's rounded miles, and handles
    9999/CAVOK, NDV, SM, COR/SPECI, M temperatures and KT/MPS winds.
  - Quality flags; deduplication with COR preferred; matching to the valid hour within ±20 min.
- **`archive.py`.**
  - Immutable hourly forecast snapshots per airport, scored by the live model, with lead time,
    UTC and IST times, inputs, RH, Model A and Model B scores, and the model version.
  - An observation store and incremental, idempotent pairing; delayed reports fill missing pairs.
  - S3 or local-folder storage.
- **`evaluation.py`.** Confusion metrics with Wilson intervals; visibility MAE, RMSE, bias and
  within-×2; A vs B as two exact McNemar tests; time-of-day and lead-time buckets; worst failures;
  "Not enough validated observations yet" under 24 scored hours.
- **`stations.py`.** VIDP and VILK with their distance to the route.
- **`model.MODEL_VERSION`** (`risk-v2-2026-12`).
- **`app.validation_handler`** and **`ValidationFunction`** in `template.yaml` (hourly at :20,
  120 s, S3 read/write). Also two routes, throttling on `/api/accuracy`, and a 400-day expiry on
  `validation/forecasts/`.
- **`scripts/build_backtest.py`** and **`data/backtest_pairs.json.gz`**: 7,344 real
  station-hours (Open-Meteo historical forecast plus IEM METAR, built on 20 Dec 2026), labelled as
  a short-lead retrospective backtest.
- **Offline mode.** `VALIDATION_DIR` keeps the live archive in a local folder.
- **Tests.** 96 new tests: `test_observations.py`, `test_archive.py`, `test_evaluation.py`,
  `test_accuracy_api.py`, and new cases in `test_frontend.py`. 251 in total, all passing.

### Changed
- `index.html`: a third tab; chart colour tokens `--s1` and `--s2` for light and dark (validated
  for colour vision and contrast); dashboard styles; footer text.
- `tests/fakes.py`: `World` also resets the accuracy cache and `VALIDATION_DIR`.
- `scripts/local_server.py`: documents offline accuracy mode.
- README: accuracy results, API, run and deploy notes, limitations.

### Found while building
- Python's `urllib` sends `Connection: close`, and IEM then cuts its streamed CSV off after about
  3 s. The METAR client uses `http.client` without that header.

## Unreleased: engineering audit (branch `audit/engineering-review`, uncommitted)

See `AUDIT_REPORT.md` for the reasoning behind each change (F-numbers) and `TEST_REPORT.md` for the evidence.

### Model (`src/kabniklein/model.py`)
- **Changed:** each stretch's risk is read when the car reaches the stretch's forecast point (its middle), linearly interpolated between hourly values. Before, the code used the earlier full hour at segment entry. Replay recommendation: 10:00 → 09:30 (F3).
- **Changed:** the fog-break planner picks the least thick fog, then the *shortest* wait whose exposure is within ×1.3+10 of the best (`choose_break`). This replaces a wait penalty that almost always chose the 3 h maximum (F6). Removed `WAIT_COST_PER_HOUR`; added `BREAK_TOLERANCE` and `BREAK_MIN_SAVING_KM`.
- **Changed:** cells missing a signal are floored at 25 (patchy), never "lower risk" (F15). Named the constants `PHYSICS_WEIGHT`, `DISAGREEMENT` and `UNCERTAIN_FLOOR`.
- **Added:** `verify(grid, observations)`: hits, misses, false alarms, POD/FAR/CSI per station and pooled (F23).
- **Added:** `build_grid` rejects a forecast count that doesn't match the segments.
- **Performance:** float-hour simulation (`_Road`), legs skipped during searches, prefix reuse in the fog-break search. 4.6× faster on a 1,000 km route (F21).

### API (`src/kabniklein/app.py`)
- **Privacy:**
  - Nothing derived from a GPS position is written to S3.
  - GPS plans and `near`-biased suggestions are sent `Cache-Control: private, no-store`.
  - The 502 path doesn't log exception messages for GPS requests (F2).
- **Added:** Delhi ⇄ Lucknow searches are served from the hourly featured forecast (`route_source: "featured"`) (F5).
- **Added:** a stale featured forecast (> 3 h) is re-fetched, falling back to the stale copy (F11).
- **Added:** errors from outside services → 503 with a message naming the service; input errors → 400 (F9, F10).
- **Added:** gzip for large responses when the client accepts it (F20).
- **Added:** `/api/speak` accepts only mostly-Hindi text, and audio is cached in S3 under `audio/` (F1).
- **Added:** `generated_at` in `/api/plan`, `verification` in `/api/replay`, `radius_m` in `/api/stops`.
- **Changed:** bounded LRU memory cache (64 entries) (F12). No S3 unless `BUCKET` is set (F14).
- **Changed:** `/api/suggest` ignores an invalid `near` instead of returning 400.

### Outside services
- `errors.py` (new): `ServiceUnavailable`.
- `weather.py`:
  - 9 s timeout, one retry on 429/5xx/network errors.
  - Response validation (`validate`).
  - `ForecastUnavailable` (F7, F8).
- `routing.py`:
  - boto3 standard retries with 3 s/8 s timeouts.
  - Failure classification via `_call`.
  - Empty routes, missing geometry or position → `PlaceNotFound`.
  - `is_point()`.
  - Nearby stops sorted nearest first, malformed items skipped (F9, F10, F22).
- `voice.py`: falls back to the standard voice only when the neural voice itself is unavailable, not on throttling. Added `synthesize_hindi` and `is_hindi_advice` (F1).

### Infrastructure (`template.yaml`)
- API Gateway stage throttling: default 20 rps (burst 40); `/api/plan` and `/api/stops` 5 rps (burst 10); `/api/speak` 1 rps (burst 3) (F1).
- S3 lifecycle: `routes/` and `audio/` expire after 30 days (F13).
- IAM: `S3CrudPolicy` → `S3ReadPolicy` + `S3WritePolicy` (API) and `S3WritePolicy` (ingest).
- Description updated.

### Frontend (`src/kabniklein/web/index.html`)
- Fog-break copy: wait at a dhaba, petrol pump, wayside facility or town, **never on the highway shoulder** (English and Hindi voice). Distances labelled straight-line. A failed lookup is shown as a failure (F4).
- "Why" text names where the thick fog is and when. The fog break says when leaving later is better still.
- Replay section: "Check it against the airports", with verification cards and a small-sample caveat (F23).
- Day words ("tomorrow", Hindi "कल/परसों") in the headline, slider, share text and voice. The share text includes the fog break and "not a guarantee" (F19).
- No guarantee-like wording (F18). Uncertainty copy matches the model (F15).
- Map failures are contained (F16). Names are escaped before `innerHTML` (F17).
- "Forecast updated" time shown. Slider `aria-valuetext`. Audio object URLs revoked.

### Local development (`scripts/local_server.py`)
- No made-up bucket. Decodes base64 bodies (the Hindi audio now plays locally). Forwards all headers (gzip). Logs paths only, never query strings.

### Tests
- New: `tests/fakes.py`, `test_risk_model.py`, `test_simulation.py`, `test_corridor.py`, `test_api.py`, `test_frontend.py`. The suite grew from 18 to 155 tests.
- `test_model.py`: one expectation updated for the timing fix (15:00 → 14:00), with stronger assertions.

### Documentation
- `README.md` corrected:
  - replay numbers, with verification scores for both airports;
  - model description (physics weight, bands vs forecast visibility, timing, fog-break rule);
  - recommendation and night-driving behaviour;
  - segment length on long routes;
  - featured route, caching and privacy;
  - API errors;
  - local development without AWS;
  - limitations.
- Added `AUDIT_REPORT.md`, `TEST_REPORT.md`, `IMPROVEMENT_ROADMAP.md` and this file.
