# 🌫️ Kab Niklein? (When should we leave?)

**Fog risk by the hour and by the kilometre, for any road trip in India.**

**Live app:** https://prin83cua2.execute-api.ap-south-1.amazonaws.com/

A family drives Delhi to Lucknow in January. They leave at 5 AM to beat the traffic, which puts them on the worst stretch of the expressway at the hour of lowest visibility. Their weather app gave a district warning for the day. Their maps app gave nothing. Nobody told them that **leaving at 10 AM would have meant zero kilometres of dense fog instead of 250**.

Fog warnings in India are issued **per district, per day**. A driver's decision is **per route, per hour**. Kab Niklein closes that gap.

## What it does

Type any **From** and **To** in India (Amritsar → Patna, Chandigarh → Delhi, Agra → Varanasi…). We find the real road route with **Amazon Location Service**, cut it into 25 km stretches (longer on routes over 1,000 km, so there are at most 40), read the hourly fog forecast for every stretch, then drive your trip through it for every departure time over the next 20 hours. You get:

- **The least-fog departure time, and why**, e.g. *"Leave at 9:30 am, not 5:00 am. You'd drive 225 km in thick fog leaving at 5:00 am, mostly near Greater Noida, Jewar … Firozabad"*, also in Hindi.
- **The trip as a line through a space-time heatmap.** Rows are 25 km road segments, columns are hours. Your car moves through both, so your trip is a diagonal line. Slide the departure time and watch the line leave the red.
- **A map** coloured by the fog you'll meet *at the time you reach each stretch*.
- **Exact pickup points, like ride-hailing apps:** tap **📍 My location** to start from your phone's GPS, or type any address or landmark ("Kanpur Central Station Gate 1", "Hazratganj") and pick from live suggestions (Amazon Location Suggest, biased to where you are). Your GPS position is never put in the link, never written to S3 (neither the route nor its forecast), never logged, and plans built from it are sent with `Cache-Control: private, no-store`.
- **Fog break planner (new idea):** have to leave early anyway? We find where to wait and for how long, so the fog lifts before you reach the worst stretch: *"Drive the first 175 km, then wait near Mathura from 8:58 to 11:28 am — at a dhaba, petrol pump, wayside facility or in town, never on the highway shoulder."* Real dhabas and petrol pumps near the stop come from Amazon Location's nearby search (straight-line distance; on an expressway, check there's an exit).
- **Hindi voice advice (Amazon Polly):** tap ▶ सुनिए and hear *"सुबह 5 बजे मत निकलिए, सुबह 10 बजे निकलिए…"* ("Don't leave at 5 am, leave at 10 am…"). Drivers listen; they don't read charts.
- **Share with family:** one tap sends your departure, arrival and fog-free plan on WhatsApp.
- **A shareable link** for every trip (`?mode=live&from=Delhi&to=Jaipur`).
- **A replay of a real dense-fog morning (23 Dec 2025, Delhi ⇄ Lucknow)**, with what airport visibility sensors actually measured shown next to our risk score, and hit / miss / false-alarm counts for both airports.
- **A Prediction accuracy tab** (`?mode=accuracy`) that scores the model against what the Delhi and Lucknow airport sensors actually reported, hour by hour, with sample sizes and confidence intervals. It covers hits, misses, false alarms, the baseline compared with the full model, each airport separately, time of day and lead time, and the hours we got wrong.

## Replay: does it actually work?

On 23 Dec 2025, Delhi and Lucknow airports both recorded dense fog (48–97 m). Using only what the weather models forecast **at the time**:

| Time | Lucknow airport measured | Our risk (0–100) |
|---|---|---|
| 03:00–05:00 | 48 m | 83–100 (dense) |
| 06:00–08:00 | 97 m | 85–100 (dense) |
| 09:00 | 499 m | 80 |
| 10:00–11:00 | 804 m | 64 → 51 (falling) |
| 12:00 | 1207 m | 41 |

**Leaving Delhi at 05:00: 225 km in dense fog. Our recommendation, 09:30: 0 km in dense fog.**

That table is the good half. Scored hour by hour over both days at both airports (`/api/replay` returns this as `verification`):

| Event | Airport | Caught (POD) | False alarms (FAR) | CSI |
|---|---|---|---|---|
| Thick fog: measured < 200 m vs our score ≥ 70 | Lucknow | 89% (17/19) | 11% | 0.81 |
| | Delhi | **33% (2/6)** | **87%** | 0.11 |
| | Both | 76% (19/25) | 44% | 0.47 |
| Any fog: measured < 1 km vs our score ≥ 45 | Both | 83% (55/66) | 7% | 0.79 |

At Delhi the score saw fog but under-called its thickness at the worst hours (48–97 m measured at 05:00–08:00, scores 61–83), and most "false alarms" (13 at Delhi, 2 at Lucknow) were hours with 257–547 m measured: real fog, just not under 200 m. Two airports and two days is a small sample: this shows how the score behaved on one fog event, not that it is skilful in general.

## How accurate is it? Two winters at two airports

The **Prediction accuracy** tab answers this from real data, and it never mixes three sources.

**1. Live archive.** From the hour it is deployed, a scheduled Lambda saves each hour's forecast for
the Delhi (VIDP) and Lucknow (VILK) airports. It pairs each forecast with the airport's METAR report
once the hour has passed. This is the only genuine forecast-ahead test.

It is **empty until deployed**. Past day-ahead forecasts can't be rebuilt, because Open-Meteo's
archive of earlier model runs has no visibility.

**2. Backtest.** Today's model is re-run on Open-Meteo's historical forecasts for Nov 2025 – Feb
2026 and Nov – mid Dec 2026, giving 7,252 scored airport-hours. These are **short-lead**
forecasts (the first hours of each model run), so day-ahead skill will be lower.

| Backtest, both airports | Model A: forecast visibility only | Model B: full model (what the app shows) |
|---|---|---|
| Fog hours (< 1 km) caught | 30% (262/883) | **78%** (692/883) |
| Fog warnings that verified | **78%** | 37% |
| Dense-fog hours (< 200 m) caught | 56% (109/193) | **88%** (170/193) |
| Dense-fog hours missed | 84 | **23** |

What the backtest shows:
- **A trade-off, not a proven improvement.** Model B warns whenever Model A does, so catching more
  fog is built in. The price is warnings: 63% of Model B's fog warnings did not verify, against 22%
  for Model A. Fog hours come in spells (883 hours, 134 separate spells), so the intervals resample
  whole nights:
  - B − A fog recall: +49 points (95% interval +44 to +54).
  - Precision: −41 points (−51 to −33).
  - F1: +0.07 (−0.01 to +0.16), so no clear winner.
  - For dense fog, B's F1 is lower (−0.09, −0.19 to −0.02).

  B's score does rank foggy hours better (area under the precision–recall curve 0.56 vs 0.44).
  An earlier version of this README quoted hourly McNemar tests (p < 0.001). Those treated
  correlated hours as independent and tested a difference that was true by construction, so they
  are withdrawn. See [STATISTICAL_AUDIT_REPORT.md](STATISTICAL_AUDIT_REPORT.md).
- **Visibility forecasts run too clear.** The median forecast was 10 km while the airports measured
  a median of 2.1 km.
- **This winter is weaker so far.** Nov–Dec 2026 has had little fog, and the model caught 1 of 6
  dense-fog hours at Lucknow. That is too few to judge.

**3. Replay.** The 23 Dec 2025 day above, kept as a single, hand-picked example.

Method and rules: [FOG_VALIDATION_METHODOLOGY.md](FOG_VALIDATION_METHODOLOGY.md). Full results:
[FOG_DASHBOARD_REPORT.md](FOG_DASHBOARD_REPORT.md).

The statistical audit, the forecast-bias study, the component ablation and the plan for
prospective validation:
- [STATISTICAL_AUDIT_REPORT.md](STATISTICAL_AUDIT_REPORT.md)
- [VISIBILITY_BIAS_ANALYSIS.md](VISIBILITY_BIAS_ANALYSIS.md)
- [MODEL_ABLATION_REPORT.md](MODEL_ABLATION_REPORT.md)
- [FORWARD_VALIDATION_PLAN.md](FORWARD_VALIDATION_PLAN.md)
- [MODEL_IMPROVEMENT_ROADMAP.md](MODEL_IMPROVEMENT_ROADMAP.md)

## What makes it different

1. **Space and time together.** Weather apps show fog *here, now*. We simulate *your trip*: where you'll be, at what hour, and how fog slows you down, which keeps you in the fog longer.
2. **A fix for the deadliest failure, the "false clear".** On the replay day the raw forecast said Delhi was at 13 km visibility at 10:00, while the airport measured 354 m. Real fog lingers after models say it has burned off, so our model only lets risk fall by 20% per hour during the morning burn-off window (06:00–14:00).
3. **Honest uncertainty.** When forecast visibility and fog physics (dew-point spread, wind, time of night) disagree, or one of them is missing, the cell is hatched and **never shown as lower risk**.
4. **No false promises.** This is a *visibility risk index*, not a crash predictor. India does not publish geolocated crash records, so no one can honestly claim a per-road crash probability. We say so on the page.
5. **We never say "safe".** Lower risk is shown as "lower risk (not a guarantee)", always next to fog-driving advice, so a green result doesn't encourage speeding.

## Architecture

```mermaid
flowchart LR
    U[Browser: From / To] --> APIGW[API Gateway<br/>HTTP API] --> API[Lambda: advisor]
    API -- geocode + road route + town names --> LOC[Amazon Location Service]
    API -- forecast for every segment --> OM[Open-Meteo]
    API <-- route + hourly forecast cache --> S3[(S3)]
    EB[EventBridge Scheduler<br/>hourly] --> IN[Lambda: ingest] --> S3
    EB2[EventBridge Scheduler<br/>hourly at :20] --> VAL[Lambda: validation] --> S3
    VAL -- airport forecasts --> OM
    VAL -- METAR reports --> IEM[IEM / aviationweather.gov]
```

| AWS service | Role |
|---|---|
| **Amazon Location Service** | Type-ahead for addresses and landmarks (Suggest), finds places (Geocode), names your GPS position and the town at each stretch (ReverseGeocode), calculates the road route (Routes), finds dhabas and petrol pumps for a fog break (SearchNearby) |
| **Amazon Polly** | Reads the advice aloud in Hindi (Kajal neural voice, hi-IN) |
| **EventBridge Scheduler** | Refreshes the featured Delhi–Lucknow corridor every hour. A search for Delhi → Lucknow (the page's default) or Lucknow → Delhi is served from this forecast, with no per-visit Amazon Location or Open-Meteo call. Each hourly forecast is also kept for 30 days (not yet used for calibration) |
| **Lambda** (Python 3.12, arm64) | Cuts routes into segments, scores the fog forecast, simulates every departure time, serves the page. A third function archives each hour's airport forecast and METAR reports and pairs them for the accuracy tab |
| **S3** | Caches routes (30 days; a repeat search skips Amazon Location), each route's hourly forecast (2 days) and Hindi audio (30 days); keeps forecast history. Under `validation/` it keeps the accuracy archive: immutable forecast snapshots (400 days), METAR reports and forecast–observation pairs. Only airport data goes there. Nothing from a GPS position is written to S3 |
| **API Gateway (HTTP API)** | Public endpoint for the page and the JSON API, with stage throttling (tighter on `/api/plan`, `/api/stops` and `/api/speak`, which call paid services). Large JSON responses are gzipped by the Lambda |
| **AWS SAM** | Whole stack as code, deployed with `sam deploy` |

## The model

For each segment and hour:

- **Visibility risk:** forecast visibility mapped to 0–100 (≤200 m = 100, 500 m = 75, 1 km = 50, 2 km = 25, 5 km = 5, ≥8 km = 0).
- **Physics risk:** radiation-fog ingredients: saturation (temperature minus dew point), calm wind, and time of night. It counts at 85%, as a weaker signal than a visibility forecast.
- **Risk** = the higher of the two, then the **persistence buffer** during 06:00–14:00, then the **disagreement flag** (signals 45+ points apart, or one missing). A flagged cell is never scored below 25.
- Bands: **≥70 dense**, **45–70 fog**, **25–45 patchy**, **<25 lower risk**. On the forecast-visibility scale that is ≤600 m, 0.6–1.2 km, 1.2–2 km and >2 km. The bands are deliberately cautious because model visibility runs high in fog (on the replay day, forecasts of 400–1,700 m came with 48–97 m measured). The labels ("under ~200 m" and so on) describe what drivers may meet, not the forecast value.

**Trip simulation:** base speed from Amazon Location's travel time (40–90 km/h; 80 km/h on the featured corridor), slowed by up to 50% in fog. Each stretch's risk is read at the moment the car reaches the stretch's forecast point (its middle), interpolated between the hourly forecast values. For each departure (every 30 minutes), we count km per band and total fog exposure. Departures whose trip would run past the 3-day forecast are left out.

**Fog break:** for a fixed departure, try every stop point at least 15% (and 50 km) along the route and every wait from 30 minutes to 3 hours. Pick the plan with the least thick fog; among those, the shortest wait whose overall fog exposure is close to the best (×1.3 + 10). Only suggest it if it saves at least 25 km of thick fog. The stop is a point on the route; the page tells drivers to wait at a dhaba, petrol pump, wayside facility or town, never on the shoulder.

**Recommendation:** the least dense-fog km first; among those, the earliest departure with fog exposure close to the best available, so we don't hold people back for hours to shave off a few km. Dense fog always comes first: if the only way to avoid it is a night departure, that is what we recommend. Night driving has its own risks that the score doesn't model.

## API

| Endpoint | Returns |
|---|---|
| `GET /` | The web app |
| `GET /api/suggest?q=kanpur central&near=lat,lon` | Address and landmark suggestions |
| `GET /api/stops?lat=&lon=` | Dhabas and petrol pumps within 8 km (straight line) of a fog-break point, nearest first |
| `GET /api/speak?text=` | Hindi MP3 of the advice (Amazon Polly). Only mostly-Hindi text of up to 400 characters is accepted |
| `GET /api/plan?from=Delhi&to=Jaipur` (or `from=28.61,77.21` for GPS) | Any route in India (up to 2,500 km): segments, fog grid, every departure option for the next 20 h, recommendation, `generated_at` of the forecast |
| `GET /api/forecast?direction=forward\|reverse` | The featured Delhi–Lucknow corridor (refreshed hourly; re-fetched if the stored forecast is over 3 h old) |
| `GET /api/replay?direction=forward\|reverse` | The 23 Dec 2025 replay with airport observations and `verification` scores |
| `GET /api/accuracy?source=live\|backtest\|replay&station=all\|VIDP\|VILK&from=YYYY-MM-DD&to=YYYY-MM-DD` | The accuracy report: coverage, confusion tables with 95% intervals, Model A against Model B, visibility errors, per airport, time of day, lead time, worst failures, hourly series. Dates are IST and the range is at most 400 days. Says "Not enough validated observations yet" when there is too little data |

Errors: `400` for a problem with the input (unknown place, outside India, too close, too long, no road route, or a bad accuracy parameter), `503` when Amazon Location, Polly, Open-Meteo or the accuracy archive is unavailable (the message says which), `502` for anything unexpected.

## Run it

```bash
python -m unittest discover -s tests -v      # 251 tests, no AWS or network needed (browser tests use Edge/Chrome if installed)
python scripts/local_server.py               # http://localhost:8000
```

Without AWS credentials the local server runs the page, the replay and the featured Delhi ⇄ Lucknow trip (live forecast straight from Open-Meteo). Other routes, suggestions, nearby stops and the Hindi voice need Amazon Location and Polly: install `boto3` and configure AWS credentials (region ap-south-1) for those. Nothing is cached in S3 unless you set `BUCKET` to a bucket you own.

On the Prediction accuracy tab, the backtest and replay work offline. To fill a live archive
without AWS, point `VALIDATION_DIR` at a folder and run the hourly job yourself. It calls
Open-Meteo and IEM:

```bash
VALIDATION_DIR=./validation-data PYTHONPATH=src python -c "from kabniklein import app; print(app.validation_handler({}, None))"
```

Deploy (AWS CLI + SAM CLI configured, region ap-south-1):

```bash
sam build
sam deploy --stack-name kab-niklein --region ap-south-1 --resolve-s3 --capabilities CAPABILITY_IAM
aws lambda invoke --function-name <IngestFunctionName output> out.json   # store the first forecast
```

After deploying, the `ValidationFunction` runs every hour by itself. Live accuracy numbers appear
once 24 airport-hours have been scored: forecasts are paired 3 hours after their hour, so with
both airports reporting that is roughly 15 hours after the first run.

Rebuild the data:

```bash
python scripts/build_corridor.py route.json src/kabniklein/data/corridor.json   # see the script for the OSRM URL
python scripts/build_replay.py 2025-12-23
python scripts/build_backtest.py        # backtest dataset: Open-Meteo historical forecast + IEM METAR, about 3 minutes
```

## Limitations (stated honestly)

- **It predicts visibility, not crashes.** Any claim about crash reduction would be unsupported.
- **Forecast resolution:** the weather models are coarser than a 25 km segment, and fog is very local. That's why we flag disagreement instead of hiding it.
- **Satellite data isn't used yet:** INSAT-3D's 4 km / 30 min fog product (MOSDAC) is the natural next data layer, and it needs registration.
- **Ground truth is sparse:** only Delhi and Lucknow airports publish METAR on this corridor.
- **Route speed** comes from Amazon Location's travel time (clamped to 40–90 km/h), slowed by fog in our simulation; real trucks are slower. Long trips are simulated as non-stop driving.
- **Forecast horizon:** 3 days. On very long routes, late departures can run past it and are left out.
- **The score is not calibrated:**
  - The band thresholds were set by hand.
  - The two-winter backtest shows they catch most fog but over-warn: only 37% of fog warnings verified.
  - Re-tuning them on the same data would overfit. It needs a held-out winter, which the live archive will provide.
- **Accuracy is measured at two airports:** they stand in for the region, not for every stretch of road. The backtest uses short-lead forecasts. Genuine day-ahead accuracy starts with the live archive.
- **Abuse limits are stage-wide:** API Gateway throttling caps the cost of a scripted attack but is not per client. HTTP APIs can't use AWS WAF; per-client limits need CloudFront + WAF in front.

## What's next

- INSAT-3D fog product for "fog now" nowcasting.
- **Fleet mode:** dispatch recommendations for bus and truck operators.
- An alert the night before a saved trip (EventBridge Scheduler + SNS/WhatsApp).

## Data and credits

- Weather: [Open-Meteo](https://open-meteo.com/) forecast and historical-forecast APIs (CC BY 4.0)
- Route: © OpenStreetMap contributors (ODbL), routed with OSRM
- Airport visibility: METAR via the Iowa Environmental Mesonet (aviationweather.gov as fallback)
- Built for **WeMakeDevs × AWS Winter Hacks 2026** by team **Nexora**

## AI tools used

Claude Code (Anthropic) helped with code, tests and documentation.
