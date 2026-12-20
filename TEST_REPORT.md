# Test report

Environment: Windows 11, Python 3.10.0 (stdlib only: boto3 is **not** installed), Node 22.17.0, Microsoft Edge (headless). No AWS credentials were used. Open-Meteo, Amazon Location, Polly and S3 are replaced by fakes in `tests/fakes.py`. Every count below comes from an actual run.

## Commands

```bash
python -m unittest discover -s tests -v
```

Static checks, run in a throwaway virtualenv outside the repo:

```bash
pip install cfn-lint pyflakes
cfn-lint template.yaml --regions ap-south-1
python -m pyflakes src scripts tests
python -m compileall -q src scripts tests
```

## Before vs after

| | Baseline (`main`, unmodified) | After the audit |
|---|---|---|
| Unit/integration tests | **18 run, 18 passed** | **155 run, 155 passed, 0 failed, 0 skipped** (7.1 s) |
| `python scripts/local_server.py`, no AWS | `/` 200, `/api/replay` 200, `/api/forecast` 200; **`/api/plan?from=Delhi&to=Lucknow` (the page's default) 502**; `/api/suggest`, `/api/stops`, `/api/speak` 502 | `/`, `/api/replay`, `/api/forecast` 200; **default plan 200** (1.97 s cold, 0.12 s warm); other routes, suggest, stops and speak **503 with an explanatory message** |
| cfn-lint 1.60.1 on `template.yaml` | pass | pass |
| pyflakes | not run | 1 intentional finding: an availability probe `import boto3` in `tests/test_api.py` |
| JS syntax (`node --check`) | not run | pass |
| Headless browser (Edge) | not run | 3/3 pass |

### Baseline tests changed

One existing assertion was changed, deliberately. `test_model.AdvisorTest.test_recommends_waiting_for_fog_to_lift` expected `15:00`; it now expects `14:00`.

The cause is the timing fix (AUDIT F3): risk is now read when the car reaches each stretch's midpoint, interpolated between hours. Leaving at 14:00, the car meets risks of about 21, 13, 3 and 0. The old code applied the 14:00 value (26, "patchy") to the whole first stretch.

The test is now *stronger*: it also asserts that every leg of the recommended trip is "lower risk" and that the 13:30 trip is not. The other 17 baseline tests are unchanged and pass.

## Test inventory (155)

| File | Tests | What it covers |
|---|---|---|
| `test_model.py` (original) | 18 | Original model, advisor, corridor and API tests |
| `test_risk_model.py` | 28 | Visibility anchors and interpolation; monotonicity; band boundaries 24.99/25/44.99/45/69.99/70; physics bounds (sweep over temp × spread × wind × hour); supersaturation; wind and dryness monotonicity; extreme low visibility; high wind; missing visibility / dew point / all; disagreement never "lower"; inconsistent data; random-data bounds; mismatched forecast count; persistence (20%/h, never raises, not at night, ends after 14:00) |
| `test_simulation.py` | 32 | Clear and dense speeds; midnight departure and crossing the date; enter times; interpolation; 30-min departures differ; midpoint timing; past the forecast horizon; before the forecast start; missing forecast hours; slow road; uneven segment lengths; band totals add up; reverse direction; recommendation rules (empty, thick fog first, ties, tolerance both ways, member of options); **optimised fog-break search equals brute force on 25 random corridors × 2 directions**; fog-break placement, reverse stop coordinates, minimum distance, no improvement, clear route, fog outlasting the longest wait, small savings, shortest useful wait, time added ≤ wait, forecast horizon, `choose_break` rule |
| `test_corridor.py` | 14 | Haversine against known distances; ~25 km segments with no gaps or overlaps; tail folding; lat/lon order and direction of travel; forecast point at segment middle; path continuity; long routes (≤ 40 segments); duplicate points; empty or single-point geometry; namer fallback; GPS parsing; outside-India rejection |
| `test_api.py` | 54 | **Journeys:** Delhi→Lucknow (featured, no Location calls), Lucknow→Delhi (reverse), Kanpur→Delhi, Delhi⇄Kanpur, Chandigarh→Delhi, Amritsar→Patna (long), Delhi→Ghaziabad (short), Chennai→Guwahati (~1,950 km), Jammu→Kanyakumari (over 2,500 km, rejected), morning-fog scenario. **Input:** empty/missing, same place, invalid and foreign coordinates, unknown place, HTML/SQL/Hindi/bad-escape text, 10,000-char address, GPS start, 404, suggest, stops, speak validation and caching. **Failures:** Location throttled/down/validation error, no route, no geometry, reverse-geocode failure, no boto3, Polly down vs neural-only failure, S3 down, Open-Meteo down. **Open-Meteo client (mocked `urlopen`):** timeout (retried once), 502 then success, 429, 400 not retried, connection reset, invalid JSON, empty list, empty object, partial, missing field, uneven hours, no hours, error object. **Privacy:** GPS plans never touch S3, private cache headers, GPS never logged. **Cache:** LRU bound, repeat plans make no outside calls (memory and S3), old cache format, no bucket. **Featured forecast:** fresh, stale → refresh, stale fallback, none → 503, ingest writes. **Responses:** gzip round-trip, page served, frontend/backend contract, replay verification |
| `test_frontend.py` | 9 | JS parses; pure helpers (`clock`, `band`, `esc`, `hours`, `ms`) in Node; frontend and backend band thresholds match; no "safe" without a negation; no unescaped names in `innerHTML`; fog-break "never on the shoulder" wording (English + Hindi); **headless Edge** renders a plan (headline, 41-step slider, heatmap, "why" text, forecast time), the replay (verification cards), and an error for an unknown place |

### Mapping to the requested scenarios

| Scenario | Covered by |
|---|---|
| 1 Normal journeys | `JourneyTest` (all seven requested, with fakes) |
| 2 Weather | `GridTest`, `PhysicsRiskTest`, `PersistenceTest`, `TimingTest` (fog everywhere, nowhere, some segments, increasing/decreasing, after sunrise, persisting, missing visibility/dew point, extremely low visibility, high wind, inconsistent data) |
| 3 User input | `InputTest` |
| 4 Journey timing | `TimingTest` (midnight, before sunrise, peak fog, horizon, next calendar day, missing hours, slow road) |
| 5 Third-party failures | `FailureTest`, `OpenMeteoClientTest` |
| 6 Fog-break planner | `FogBreakTest` |
| 7 Frontend | `test_frontend.py` |

## Regression tests for fixed defects

| Defect (AUDIT_REPORT) | Test | Fails without the fix? |
|---|---|---|
| F2 GPS in S3 / logs | `PrivacyTest.*` | Log test: yes, verified by disabling the fix. S3 test: yes by construction (baseline wrote `weather/` for GPS) |
| F3 Time sampling | `TimingTest.test_half_hour_departures_see_different_weather`, `test_risk_is_read_when_the_car_reaches_the_middle_of_the_stretch`, `test_risk_is_interpolated_between_forecast_hours` | Yes (the baseline had no interpolation) |
| F5 Featured route offline | `FailureTest.test_without_aws_the_featured_route_and_replay_still_work` | Yes (baseline 502) |
| F6 Max-wait bias | `FogBreakTest.test_shortest_useful_wait_is_chosen` | Yes: before the fix it failed (the planner chose the 180 min maximum) |
| F7/F8 Open-Meteo | `OpenMeteoClientTest.*` | Yes (the baseline had no validation and no retry) |
| F9/F10 Error mapping | `FailureTest.*`, `InputTest.*` | Yes (baseline 502s) |
| F11 Stale forecast | `FeaturedForecastTest.*` | Yes |
| F12 LRU | `CacheTest.test_memory_cache_is_bounded` | n/a (new class) |
| F1 Speak abuse | `InputTest.test_speak_accepts_only_hindi_advice`, `FailureTest.test_polly_down_is_not_retried_with_another_voice` | Yes |
| F21 Performance | `FogBreakTest.test_optimised_search_matches_brute_force` | Guards equivalence |

## Skipped tests

None skipped in this run. Tests that *can* skip on other machines:
- `FailureTest.test_without_aws_the_featured_route_and_replay_still_work`: skipped if boto3 is installed, because it would then call real AWS.
- `ScriptTest.*`: need Node.js.
- `BrowserTest.*`: need Chrome, Edge or Chromium. They load Leaflet and fonts from public CDNs if online; data comes from the in-process fakes.

## Measurements

| | Before | After |
|---|---|---|
| `advise()` for 300 / 530 / 1,000 / 1,800 km synthetic routes (this laptop) | 0.17 / 0.59 / 2.19 / 1.34 s | 0.04 / 0.14 / 0.48 / 0.29 s |
| Default plan (Delhi→Lucknow), local, no AWS | 502 | 1.97 s first (live Open-Meteo), 0.12 s repeat |
| Plan payload over the wire | 177 KB | 18.5 KB with gzip |
| Replay payload over the wire | 139 KB | 15.4 KB with gzip |
| Test suite runtime (original 18 tests) | 0.33 s | 0.06 s |

## Limitations of this testing

- **No real AWS calls.** Amazon Location request/response shapes are modelled on the API documentation and the existing code, not on recorded responses. Throttling settings, lifecycle rules and IAM policy changes were linted, not deployed.
- **`sam build` / `sam validate` not run** (SAM CLI not installed).
- **No type checker run** on the command line. The IDE reported no errors, but it may only analyse open files.
- **Model accuracy** is checked only against the one bundled fog event (two airports, 96 station-hours). Unit tests prove the code does what it says, not that the forecast is right.
- **Browser tests** cover one engine (Edge/Chromium) at desktop width. Mobile layout was checked by screenshot in a 390 px viewport, not by automated assertions.
- **Live Open-Meteo** was used only for manual local runs and screenshots, never in automated tests.

## Update: Prediction Accuracy dashboard (20 Dec 2026)

`python -m unittest discover -s tests` → **251 run, 251 passed, 0 failed, 0 skipped**. That is the
155 tests above, all still passing, plus 96 new ones.

| File | Tests | What it covers |
|---|---|---|
| `test_observations.py` | 25 | Real METAR (50 m FG); 9999/CAVOK; SM fractions; trend groups ignored; NDV, COR, SPECI, MPS, negative temperatures; missing and garbage reports; quality flags; delayed reports keep `receipt_time`; deduplication and idempotent merge; COR replaces the original; ±20 min matching with METAR preferred; IEM CSV and aviationweather JSON parsing; fallback when IEM is down; both sources down |
| `test_archive.py` | 17 | Future-only rows and lead time; UTC/IST conversion; provenance (`issue_time` null, model version); no personal data; immutable snapshot (a duplicate hour is not overwritten); missing forecast fields; invalid timestamps; observations grouped per station and month; settled-only pairing; missing never filled; a forecast retrieved after its own hour never paired; the same valid hour from two retrievals; no duplicate pairs; delayed fill-in, never reversed; end-to-end hourly job; a failing source is recorded and the run continues; S3 errors; corrupt file |
| `test_evaluation.py` | 25 | Hand-calculated confusion table (precision 0.75, recall 0.6, F1 0.667, Wilson 3/5 = [0.231, 0.882]); Wilson edges; perfect; all wrong; FP; FN; all clear; dense scored separately; thresholds equal the app's bands; MAE, RMSE and bias by hand with the 10 km cap; no visibility error from the score; McNemar p = 2/2¹⁰; too few or balanced disagreements; no records; too few hours; missing ≠ correct; imbalanced accuracy; duplicates; headline lead ≥ 1 h; only lead buckets with data; IST time of day; per station; failures ordered; no Brier score; smoke vs fog |
| `test_accuracy_api.py` | 17 | Six bad-parameter cases → 400; defaults; backtest report (labels, caveats, no lead times, no fixture data); station and date filters; empty period; large range with gzip; bundled dataset has one pair per hour, all within ±20 min; replay matches `/api/replay` exactly; live empty → insufficient; no storage → offline; local folder; partial data; S3 failure → 503; `/accuracy.js`; validation Lambda writes to the bucket; refuses to run without storage |
| `test_frontend.py` (+12) | 21 | `accuracy.js` parses; tab and script are on the page; **no metric written into the page**; Model B never in the "best" green; no `innerHTML`; honesty wording. Headless Edge: every section renders and the KPI equals the API's number; station filter; live empty state; defaults to the backtest while live is empty; API error shown; 390 px width |

**Live data checks (not unit tests, run once).**
- `scripts/build_backtest.py` against real Open-Meteo and IEM: 7,344 station-hours, 7,252
  matched to a METAR.
- `archive.run` twice against a local folder at 10:17 UTC: the first run wrote one snapshot and two
  observation files; the second wrote nothing.
- cfn-lint passes on the updated `template.yaml`.
- Screenshots of the tab were taken at 1280 px and 390 px (dark mode).

## Update: statistical validation phase (20 Dec 2026)

Command: `python -m unittest discover -s tests -v`. Result: **Ran 293 tests in 31.3 s, OK.** 0 skipped; headless Edge was available. The baseline at the start of this phase was 251 tests, OK.

`cfn-lint template.yaml`: no findings. SAM CLI is not installed, so **no SAM build was run**.

| File | Tests | What they check |
|---|---|---|
| `test_resampling.py` (new) | 15 | Noon-to-noon IST night boundary; a fog night stays in one cluster; tallies and rates by hand; bootstrap reproducible with a seed and different with another; estimate is the plain value and inside its interval; zero-width interval for a perfectly consistent difference; clustering widens intervals (design effect > 4); stratified by station; 7-night blocks; undefined values skipped; fog spells with bridged lifts; stations kept apart; autocorrelation persistent vs alternating; gaps not treated as consecutive |
| `test_experiments.py` (new) | 13 | **Full variant equals production Model B on the real bundled backtest (7,344 hours)** and equals `build_grid` on a fixture series; each component's arithmetic; persistence only within one forecast and consecutive hours; order independence; missing inputs; sweep counts and threshold rules; average precision with ties; chronological split keeps nights whole and refuses overlaps; reliability bins; binned calibration, Brier, ECE |
| `test_evaluation.py` (+12) | 37 | Bootstrap estimates equal the plain table; reproducible; wider than Wilson for clustered nights; no interval under 10 nights; "unclear" when the interval spans 0; B ⊇ A detection; spells; sensitivity at the current threshold equals the table; ablation needs stored inputs, and its B equals production; `evaluate` carries the new blocks; insufficient data has no intervals |
| `test_archive.py` (+1) | 18 | Steady-state request budget (33 pending snapshots: ≤ 45 GET, ≤ 8 PUT per run), crossing a month boundary; the batched job writes exactly the pairs that per-snapshot pairing would |
| `test_accuracy_api.py` (+1) | 18 | **Regression on the real backtest:** 5-night blocks, 310 station-nights; B fog recall 0.784, precision 0.369; verdicts (recall B higher, precision A higher, fog F1 unclear, dense F1 A higher); bootstrap wider than Wilson; 0 A-only and 1,539 B-only warnings; 134 fog and 43 dense spells; AP 0.442 and 0.557 |
| `test_frontend.py` (changed) | 21 | The honesty test asserted the old fixed sentence "trade-off, not a free improvement". That sentence was replaced by data-dependent wording, so the test now asserts the new statements: "built in, not a finding", the trade-off sentence, the reason the hourly test is not used, and no `mcnemar_p` in the script. Two new strings were reworded to the "95% CI" form the no-hard-coded-metric test already exempts. **No assertion was removed without a stronger replacement.** |

Manual checks:
- Headless Edge screenshots at 1280 px (dark and light).
- The 390 px layout, rendered in a 390 px iframe because headless Edge enforces a minimum window width wider than 390 px.
- `node --check` on `accuracy.js`.
