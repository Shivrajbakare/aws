# Forward validation plan

**The goal:** independent evidence of how the fog warnings perform when they matter, using forecasts saved *before* the fog, scored *after* it. This replaces the reconstructed backtest as the basis for any accuracy claim.

## What exists today (verified locally, 20 Dec 2026)

`ValidationFunction` (template.yaml; hourly, at minute 20) runs `archive.run`. It was run twice against a local store (`VALIDATION_DIR`) with real Open-Meteo and METAR data:

| Check | Result |
|---|---|
| Immutable snapshots | A second run in the same UTC hour found the snapshot and did not rewrite it. File hashes unchanged. |
| Issue and valid time | `retrieved_at` and `valid_utc` stored for every row. **`issue_time` is null**, with a stated reason: Open-Meteo does not report the model run. |
| Lead time | Stored per row; 0.2–29.5 h |
| METAR collected | 73 (VIDP) and 72 (VILK) reports over 36 h; no duplicate report times |
| Matching | ±20 min; a forecast is never paired with an hour it was retrieved after (tested) |
| Missing reports | Kept as `missing` pairs, never scored; filled if a delayed report arrives, never the reverse (tested) |
| Duplicates and idempotency | Re-running is a no-op apart from status counters. Pairs are keyed by (station, valid hour, retrieval time). |
| Personal data | No origin, destination, user or device fields. Only airport coordinates are stored. |
| Settled pairs | **0 so far.** The first snapshot's first hour is 11:00 UTC on 20 Dec and pairs wait 3 h for late reports. |

**Storage requests per hourly run at steady state** (33 snapshots pending), measured with a counting store:

| Version | GET | PUT |
|---|---|---|
| Before this phase | about 155 | 35 |
| **Now** | **about 43** | **6** |

- The change: observation files are read once per run, and one combined pair upsert is made per run. It has a regression test.
- This corrects the "about 50 requests per run" figure given earlier, which was wrong for the old code. It now holds: about 49.
- At 24 runs a day that is about 31,000 GET and 4,300 PUT a month: cents per month at standard S3 request prices.

**The archive only accumulates once `ValidationFunction` is deployed.** Nothing has been deployed by this work.

## Pre-registered evaluation

These are fixed now, before any live data exist.

- **Unit:**
  - one station-hour;
  - the forecast is the latest one retrieved **at least 1 h before** the valid hour (the headline rule, `evaluation.select_headline`).
  - Lead-time buckets 0–3, 3–6, 6–12 and 12–24 h are reported separately.
- **Events and thresholds:**
  - fog: observed < 1,000 m against risk ≥ 45;
  - dense: observed < 200 m against risk ≥ 70.
  - These are the production thresholds, unchanged. If a model version changes, it is scored separately.
- **Primary metrics** (both events):
  - recall, precision, F1, false-positive rate;
  - average precision.
- **Comparison:** paired B − A differences. Each with a 95% night-block bootstrap interval (5-night blocks, or 1-night blocks while there are fewer than 15 nights per station; seed 2026).
- **Independence:** results are reported with the number of independent fog spells, not only hours.
- **Missing data:**
  - The hour is excluded and counted.
  - Bounds are reported (all missing foggy / all missing clear) whenever missing hours exceed 2%.
- **Model versioning:**
  - Every pair carries `model_version`.
  - A version change starts a new evaluation series.
  - Results are never pooled across versions.
- **Data-quality exclusions** (already flagged by `observations.make_record`): corrected or duplicate reports, unparseable visibility, and reports more than 20 min from the hour. They are counted, never silently dropped.

## How much data is needed

**Spells, not hours, set the precision.**
- In the backtest, 134 independent fog spells gave interval half-widths of about ±0.064 on B's fog recall and ±0.084 on its precision.
- Half-width scales roughly as 1/√spells.

| Goal (fog) | Spells needed |
|---|---|
| A rough first look (half-width about ±0.15 on recall) | ~25 |
| Recall and precision each to about ±0.10 | **~55 (recall), ~95 (precision)** |
| Detect a precision difference of 0.05 between two paired variants | ~250 |
| Dense fog: recall to ±0.10 | ~20 dense spells (43 gave ±0.064) |

**What the two airports supply**, from the backtest's observed fog:

| Window | Fog spells | Dense spells |
|---|---|---|
| 20 Dec – 16 Jan (4 weeks of peak season), last winter | 46 | 25 |
| 20 Dec – 14 Feb (8 weeks), last winter | 73 | 35 |
| Whole winter 15 Nov – 28 Feb, last winter | 102 | 41 |
| 1 Nov – 17 Dec 2026 (this winter so far) | 32 | **2** |

**Implications:**
- **After about 4 weeks of peak season:**
  - A first prospective look at recall and dense-fog recall (half-width around ±0.10).
  - Precision only to about ±0.14.
  - No meaningful A/B or source comparison of precision.
- **After a full winter:**
  - Recall to about ±0.07 and precision to about ±0.10.
  - A paired precision comparison could reliably detect only a difference of roughly 0.06 or more.
- **Distinguishing a 0.05 precision improvement** needs more than one winter at two airports, or more airports (see station expansion below).
- Winters differ a great deal: 41 dense spells last winter against 2 so far this winter. A conclusion from one winter must be labelled as such.

## Criteria for declaring an improvement

A new model version, threshold or forecast source replaces production only if **all** of these hold, on live archived data it was not tuned on:

1. **Statistical:** the paired night-block 95% interval for the primary metric excludes zero in the claimed direction.
2. **Dense-fog safety:** dense recall does not fall by more than 5 points. A larger fall needs an explicit product decision, recorded in the CHANGELOG.
3. **Consistency:** the effect points the same way at both airports and in each calendar month with at least 5 fog spells.
4. **Minimum size:** at least 50 independent fog spells and 15 dense spells in the evaluation.
5. **Pre-specification:** the comparison was written down before the data were scored.

## Shadow testing a candidate (proposed; not implemented)

- **What:** archive and score a second forecast alongside production, for example the `ukmo_seamless` inputs from VISIBILITY_BIAS_ANALYSIS.md.
- **How:**
  - `make_snapshot` gains an optional second provider model.
  - The snapshot stores both sets of rows under separate `provider_model` keys.
  - The evaluation scores each as its own series.
- **Cost:** one extra Open-Meteo call per run; snapshot size roughly doubles (a few KB).
- **Users see no change.**

## Station expansion

The corridor needs more observation points than Delhi (16.4 km from the route) and Lucknow (1.4 km).
- **Already tested:** Agra (VIAG), Kanpur (VIKA) and Hindon (VIDX) returned **no** reports from the IEM archive. These are military fields with sparse or unpublished METARs.
- **Steps:**
  1. Query IEM and aviationweather.gov for every ICAO station within 50 km of the corridor. Accept a station only if it reported at least 90% of hours over the last 30 days.
  2. Add accepted stations to `stations.py` with `distance_to_corridor_km`. Report them separately and pool only stations within 25 km of the route.
  3. Consider non-aviation sources (IMD automatic weather stations, state highway sensors) only where a documented, licensed feed exists. None has been verified.
- Each added station adds roughly 50 fog spells a winter if it fogs like these two. That is the fastest route to the spell counts above.

## Run it locally

```
set VALIDATION_DIR=C:\path\to\validation          (Windows; export on macOS/Linux)
python -c "import sys; sys.path.insert(0,'src'); from kabniklein import app; app.validation_handler({}, None)"
python scripts/local_server.py                    # then open /?mode=accuracy&source=live
```

Run it hourly (Task Scheduler or cron). The first pairs appear 3 h after the first snapshot's first valid hour. The dashboard shows "Not enough validated observations yet" until there are 24 scored hours, and no intervals until there are 10 nights per station.
