# 🌫️ Kab Niklein? (When should we leave?)

**Fog risk by the hour and by the kilometre, for any road trip in India.**

**Live app:** https://prin83cua2.execute-api.ap-south-1.amazonaws.com/

A family drives Delhi to Lucknow in January. They leave at 5 AM to beat the traffic, which puts them on the worst stretch of the expressway at the hour of lowest visibility. Their weather app gave a district warning for the day. Their maps app gave nothing. Nobody told them that **leaving at 10 AM would have meant zero kilometres of dense fog instead of 250**.

Fog warnings in India are issued **per district, per day**. A driver's decision is **per route, per hour**. Kab Niklein closes that gap.

## What it does

Type any **From** and **To** in India (Amritsar → Patna, Chandigarh → Delhi, Agra → Varanasi…). We find the real road route with **Amazon Location Service**, cut it into 25 km stretches, read the hourly fog forecast for every stretch, then drive your trip through it for every departure time over the next 20 hours. You get:

- **The least-fog departure time**, e.g. *"Leave at 10:00 instead of 05:00: dense-fog driving drops from 250 km to 0 km"*, also in Hindi.
- **The trip as a line through a space-time heatmap.** Rows are 25 km road segments, columns are hours. Your car moves through both, so your trip is a diagonal line. Slide the departure time and watch the line leave the red.
- **A map** coloured by the fog you'll meet *at the time you reach each stretch*.
- **Exact pickup points, like ride-hailing apps:** tap **📍 My location** to start from your phone's GPS, or type any address or landmark ("Kanpur Central Station Gate 1", "Hazratganj") and pick from live suggestions (Amazon Location Suggest, biased to where you are). Your GPS position is never put in the link or cached in S3.
- **Fog break planner (new idea):** have to leave early anyway? We find where to pull over and for how long, so the fog lifts before you reach the worst stretch: *"Drive the first 100 km, stop near Tappal 7:06–10:06 am, skip 75 km of thick fog."* Real dhabas and petrol pumps near the stop come from Amazon Location's nearby search.
- **Hindi voice advice (Amazon Polly):** tap ▶ सुनिए and hear *"सुबह 5 बजे मत निकलिए, सुबह 10 बजे निकलिए…"* ("Don't leave at 5 am, leave at 10 am…"). Drivers listen; they don't read charts.
- **Share with family:** one tap sends your departure, arrival and fog-free plan on WhatsApp.
- **A shareable link** for every trip (`?mode=live&from=Delhi&to=Jaipur`).
- **A replay of a real dense-fog morning (23 Dec 2025, Delhi ⇄ Lucknow)**, with what airport visibility sensors actually measured shown next to our risk score.

## Replay: does it actually work?

On 23 Dec 2025, Delhi and Lucknow airports both recorded dense fog (48–97 m). Using only what the weather models forecast **at the time**:

| Time | Lucknow airport measured | Our risk (0–100) |
|---|---|---|
| 03:00–05:00 | 48 m | 83–100 (dense) |
| 06:00–08:00 | 97 m | 85–100 (dense) |
| 09:00 | 499 m | 80 |
| 10:00–11:00 | 804 m | 64 → 51 (falling) |
| 12:00 | 1207 m | 41 |

**Leaving Delhi at 05:00: 250 km in dense fog. Our recommendation, 10:00: 0 km in dense fog.**

## What makes it different

1. **Space and time together.** Weather apps show fog *here, now*. We simulate *your trip*: where you'll be, at what hour, and how fog slows you down, which keeps you in the fog longer.
2. **A fix for the deadliest failure, the "false clear".** On the replay day the raw forecast said Delhi was at 10 km visibility at 10:00, while the airport measured 354 m. Real fog lingers after models say it has burned off, so our model only lets risk fall by 20% per hour during the morning burn-off window.
3. **Honest uncertainty.** When forecast visibility and fog physics (dew-point spread, wind, time of night) disagree, the cell is hatched and **treated as risky, never as clear**.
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
```

| AWS service | Role |
|---|---|
| **Amazon Location Service** | Type-ahead for addresses and landmarks (Suggest), finds places (Geocode), names your GPS position and the town at each stretch (ReverseGeocode), calculates the road route (Routes), finds dhabas and petrol pumps for a fog break (SearchNearby) |
| **Amazon Polly** | Reads the advice aloud in Hindi (Kajal neural voice, hi-IN) |
| **EventBridge Scheduler** | Refreshes the featured Delhi–Lucknow corridor every hour (30-day forecast history for calibration) |
| **Lambda** (Python 3.12, arm64) | Cuts routes into segments, scores the fog forecast, simulates every departure time, serves the page |
| **S3** | Caches routes (a repeat search skips Amazon Location) and each route's hourly forecast; keeps forecast history |
| **API Gateway (HTTP API)** | Public endpoint for the page and the JSON API |
| **AWS SAM** | Whole stack as code, deployed with `sam deploy` |

## The model

For each segment and hour:

- **Visibility risk:** forecast visibility mapped to 0–100 (≤200 m = 100, 500 m = 75, 1 km = 50, 2 km = 25, ≥8 km = 0).
- **Physics risk:** radiation-fog ingredients: saturation (temperature minus dew point), calm wind, and time of night.
- **Risk** = the higher of the two, then the **persistence buffer** during 06:00–14:00, then the **disagreement flag**.
- Bands: **≥70 dense**, **45–70 fog**, **25–45 patchy**, **<25 lower risk**.

**Trip simulation:** 80 km/h base speed, slowed by up to 50% in fog. For each departure (every 30 minutes), we count km per band and total fog exposure.

**Fog break:** for a fixed departure, try every stop point at least 15% (and 50 km) along the route and every wait from 30 minutes to 3 hours. Pick the plan with the least thick fog, with each hour parked counted as about 8 km of fog. Only suggest it if it saves at least 25 km of thick fog.

**Recommendation:** the earliest departure with the least dense-fog km and fog exposure close to the best available. We don't push people into late-night driving to shave off a few km.

## API

| Endpoint | Returns |
|---|---|
| `GET /` | The web app |
| `GET /api/suggest?q=kanpur central&near=lat,lon` | Address and landmark suggestions |
| `GET /api/stops?lat=&lon=` | Dhabas and petrol pumps within 8 km of a fog-break point |
| `GET /api/speak?text=` | Hindi MP3 of the advice (Amazon Polly) |
| `GET /api/plan?from=Delhi&to=Jaipur` (or `from=28.61,77.21` for GPS) | Any route in India (up to 2,500 km): segments, fog grid, every departure option for the next 20 h, recommendation |
| `GET /api/forecast?direction=forward\|reverse` | The featured Delhi–Lucknow corridor (refreshed hourly) |
| `GET /api/replay?direction=forward\|reverse` | The 23 Dec 2025 replay with airport observations |

## Run it

```bash
python -m unittest discover -s tests -v      # model + API tests, no AWS needed
python scripts/local_server.py               # http://localhost:8000
```

Deploy (AWS CLI + SAM CLI configured, region ap-south-1):

```bash
sam build
sam deploy --stack-name kab-niklein --region ap-south-1 --resolve-s3 --capabilities CAPABILITY_IAM
aws lambda invoke --function-name <IngestFunctionName output> out.json   # store the first forecast
```

Rebuild the data:

```bash
python scripts/build_corridor.py route.json src/kabniklein/data/corridor.json   # see the script for the OSRM URL
python scripts/build_replay.py 2025-12-23
```

## Limitations (stated honestly)

- **It predicts visibility, not crashes.** Any claim about crash reduction would be unsupported.
- **Forecast resolution:** the weather models are coarser than a 25 km segment, and fog is very local. That's why we flag disagreement instead of hiding it.
- **Satellite data isn't used yet:** INSAT-3D's 4 km / 30 min fog product (MOSDAC) is the natural next data layer, and it needs registration.
- **Ground truth is sparse:** only Delhi and Lucknow airports publish METAR on this corridor.
- **Route speed** comes from Amazon Location's travel time (clamped to 40–90 km/h), slowed by fog in our simulation; real trucks are slower.

## What's next

- INSAT-3D fog product for "fog now" nowcasting.
- **Fleet mode:** dispatch recommendations for bus and truck operators.
- An alert the night before a saved trip (EventBridge Scheduler + SNS/WhatsApp).

## Data and credits

- Weather: [Open-Meteo](https://open-meteo.com/) forecast and historical-forecast APIs (CC BY 4.0)
- Route: © OpenStreetMap contributors (ODbL), routed with OSRM
- Airport visibility: METAR via the Iowa Environmental Mesonet
- Built for **WeMakeDevs × AWS Winter Hacks 2026** by team **Nexora**

## AI tools used

Claude Code (Anthropic) helped with code, tests and documentation.
