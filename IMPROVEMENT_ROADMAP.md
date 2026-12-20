# Improvement roadmap

The core idea (simulate *your trip* through a space-time fog forecast) is sound and unusual. The biggest gap is not features: it is **evidence that the score is right**, and **a way to plan the trip people actually have** (tomorrow morning, arriving by a deadline). Everything below is judged by whether it makes a departure recommendation more correct, more trustworthy, or more usable for the winter-fog problem.

## Do before submission (not features, but they decide the demo)

1. **Deploy this branch and smoke-test it live.** Plan, replay, suggest, stops and speak; check that the throttling limits don't bite during judging.
2. **AWS Budgets alarm** on the account (e.g. USD 10) with an email action. API Gateway throttling caps the cost of abuse, but it is stage-wide.
3. **Lead the demo with the replay verification card**, Delhi misses included. Judges trust a team that shows its misses.

## A. High impact, quick (≤ 1 day each)

### A1. "Leave after / arrive by" window ⭐
- **Problem:** The window is always "now + 20 h". Someone planning tomorrow's 5 am drive at 9 pm tonight can't ask about it, and nobody can say "I must arrive by 2 pm".
- **How:**
  - `/api/plan` accepts `after=` and `arrive_by=` (IST).
  - Options outside the window are dropped.
  - `recommend()` runs on the rest.
  - The grid already covers 3 days.
- **Data / services:** none new.
- **Risk:** Trips must stay inside the 72 h forecast; report "too far ahead" clearly.
- **Impact:** High. It turns a demo into a planning tool.
- **Judge angle:** Shows product thinking about the real decision.

### A2. "Fog right now" from live airport reports ⭐
- **Problem:** Forecasts miss fog that is already there (the Delhi misses in the replay).
- **How:**
  - The hourly ingest Lambda fetches the latest METAR for Indian airports from the Iowa Environmental Mesonet. This is already used by `scripts/build_replay.py`.
  - It stores them in S3.
  - When an airport within ~30 km of a segment reports < 500 m in the current hour, that segment's first hours are raised to at least "fog" and the stretch is labelled "observed now".
- **Data / services:** IEM ASOS/METAR (free; poll politely), EventBridge, Lambda, S3.
- **Risk:** Airports are sparse and away from highways; observations only help the next few hours.
- **Impact:** Directly attacks the "false clear" failure.
- **Judge angle:** Real-time ground truth fused with forecasts.

### A3. Confidence badge for the recommendation
- **Problem:** A recommendation built on hatched (disagreeing) cells looks as certain as one built on clean data.
- **How:**
  - Share of the recommended trip's km on uncertain cells: low, medium or high confidence.
  - Plus the "second-best" departure and how close it is.
  - Pure frontend, from data the API already returns.
- **Impact:** Medium. Honest-uncertainty messaging, cheaply.

### A4. Truck / bus speed profile
- **Problem:** 80 km/h underestimates trip time for heavy vehicles, which shifts when they reach the fog.
- **How:** a `vehicle=car|bus|truck` parameter sets the base-speed cap (e.g. 60 km/h for trucks). Amazon Location also supports Truck travel mode.
- **Impact:** Medium. It opens the fleet use case.

## B. Strong differentiators, moderate work (2–4 days)

### B1. Rolling verification scorecard ⭐: **built** (see `FOG_DASHBOARD_REPORT.md`)

> **Status, December 2026.** This shipped as the Prediction accuracy tab. It has an hourly
> `ValidationFunction`, immutable forecast snapshots per airport, METAR pairing, lead-time buckets
> and a two-winter backtest.
>
> **Next step:** once a held-out winter has been archived, re-tune the 45/70 thresholds.
> The backtest shows only 37% of fog warnings verify. Do not tune on the backtest itself.

- **Problem:** "Does it work?" rests on one replayed morning.
- **How:**
  - The ingest already writes `forecast/history/*.json` every hour.
  - A nightly Lambda (EventBridge) pairs each stored forecast hour with METAR at Delhi and Lucknow.
  - It computes POD/FAR/CSI for "thick fog" and "fog" at lead times of 0–6 h, 6–12 h and 12–24 h, and writes `verification/latest.json`.
  - The page shows "last 30 nights".
- **Data / services:** S3 history (already there), IEM METAR, EventBridge, Lambda.
- **Risk:** Only two stations on the featured corridor. Calibrate thresholds only after enough fog nights (a few weeks).
- **Impact:** High credibility. It also lays the groundwork for calibrating the band thresholds, which are currently hand-set.
- **Judge angle:** A model that grades itself every night.

### B2. Night-before alert for a saved trip ⭐
- **Problem:** Forecasts change. A plan made at 6 pm can be wrong by 4 am.
- **How:**
  - "Remind me" saves {route, planned departure, contact} to DynamoDB.
  - An EventBridge Scheduler one-time schedule fires at 21:00 and again 60 min before departure.
  - A Lambda re-runs `plan()`.
  - If the recommended time moves by ≥ 30 min, or thick-fog km changes by ≥ 25, it notifies via SNS (email/SMS) or Web Push.
- **Services:** DynamoDB, EventBridge Scheduler (one-time schedules, auto-delete), SNS.
- **Risk:** Contact data is personal data: store minimal fields, apply a TTL, and never store GPS. SMS to India needs DLT sender registration; use email or Web Push for the hackathon.
- **Impact:** High. It makes the product proactive.
- **Judge angle:** Natural, well-justified AWS use.

### B3. Multi-model agreement
- **Problem:** One forecast model's visibility is the main signal, and it runs high in fog.
- **How:**
  - Request two or three models from Open-Meteo's `models=` parameter.
  - Score each, and report agreement ("2 of 3 models show thick fog near Etawah 5–7 am").
  - Recommend the departure that is best in the worst case across models.
- **Risk:** Check which models actually carry `visibility` for India before building. The parameter multiplies Open-Meteo usage, so cache it (the featured corridor is already cached hourly).
- **Impact:** Medium-high. It replaces a hand-tuned disagreement flag with a real ensemble spread.

### B4. Fleet mode (bus and truck operators)
- **Problem:** Operators schedule many departures on a few corridors.
- **How:**
  - Upload a CSV of {route, scheduled departure}.
  - Get back, for each trip, the thick-fog km and the best shift within ±2 h.
  - The featured-corridor cache makes repeated routes cheap.
- **Impact:** A clear B2B story. Build after A1 and A4.

## C. Future: not worth it during the hackathon

| Idea | Why not now |
|---|---|
| INSAT-3D night-time fog product (MOSDAC) | Needs MOSDAC registration and data-access approval, format handling, and an image-to-segment pipeline. Valuable later for "fog now" at 4 km resolution |
| ML post-processing of visibility | Needs months of paired forecast/observation data (B1 collects it). Doing it now would be AI for its own sake |
| Crash-risk score | No geolocated crash data in India. Claiming it would be dishonest (the README already says so) |
| Per-client rate limiting with CloudFront + WAF | The right production fix for abuse, but more infrastructure than a demo needs. Stage throttling plus a budget alarm is enough for now |
| WhatsApp bot | Needs WhatsApp Business API onboarding |
| Real dhaba / wayside-amenity dataset for expressways | Would make fog-break stops verifiably safe and reachable, but needs data collection (NHAI wayside amenities) |

## Recommended order

1. Hardening (deploy, budget alarm). **Half a day.**
2. **A1** leave-after/arrive-by window. **1 day.**
3. **A2** live METAR "fog now". **1 day.**
4. **B1** rolling verification: **done**. Deploy early: the live archive needs nights of data to show anything.
5. **B2** night-before alert. **2–3 days.**

Leave A3, A4, B3 and B4 for after the submission unless time remains. Don't start anything in C.
