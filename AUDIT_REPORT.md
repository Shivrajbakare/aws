# Engineering audit: Kab Niklein?

Audit of `main` at `f81d57b`, December 2026. All changes are on the local branch `audit/engineering-review`, uncommitted. Nothing was deployed, and no AWS resources were created.

## 1. Architecture as built

```
Browser (index.html, Leaflet from CDN)
   │  GET / , /api/plan, /api/replay, /api/suggest, /api/stops, /api/speak
   ▼
API Gateway HTTP API ──► ApiFunction (Python 3.12, arm64, 512 MB, 30 s)
                            ├─ Amazon Location (geo-places: Geocode, ReverseGeocode, Suggest, SearchNearby;
                            │                   geo-routes: CalculateRoutes)
                            ├─ Open-Meteo forecast API (one multi-point request per route)
                            ├─ Amazon Polly (Kajal neural, hi-IN; Aditi standard fallback)
                            └─ S3: routes/, weather/, audio/, forecast/latest.json
EventBridge Scheduler (rate 1 h) ──► IngestFunction ──► Open-Meteo ──► S3 forecast/latest.json + history/
```

| Module | Role |
|---|---|
| `model.py` | Pure functions: risk index, grid, trip simulation, departure options, recommendation, fog break, verification |
| `corridor.py` | Cuts a `[lon, lat]` polyline into ~25 km segments (at most ~40), forecast point at each segment's middle |
| `routing.py` | Amazon Location calls, GPS parsing |
| `weather.py` | Open-Meteo client and response validation |
| `voice.py` | Polly |
| `app.py` | Lambda handlers, caching, HTTP routing, error mapping |
| `web/index.html` | The whole frontend (one file, no build step) |

### How the README's claims hold up

| # | Claim | Verdict |
|---|---|---|
| 1 | Any From/To in India | ✅ Via Amazon Location; GPS check is a bounding box, so it also admits parts of neighbouring countries |
| 2 | Amazon Location road route | ✅ `routing.route` |
| 3 | ~25 km segments | ⚠️ 25 km up to 1,000 km, then longer (e.g. 45 km at 1,800 km). README now says so |
| 4 | Hourly Open-Meteo per segment | ✅ One multi-location request |
| 5 | Visibility + physics risk | ⚠️ Physics counts at 85%, not "the higher of the two". README corrected |
| 6 | 20 h, every 30 min | ✅ 41 options. **But** before this audit each 30-min departure used the previous full hour's value, so 05:00 and 05:30 often saw identical weather (fixed) |
| 7 | Least-dense-fog recommendation | ✅ "Avoids late-night driving" holds only among options with equal dense km. README corrected |
| 8 | Time-space heatmap | ✅ |
| 9 | Map coloured at arrival time | ✅ |
| 10 | GPS + type-ahead | ✅ |
| 11 | Fog-break planner | ⚠️ Worked, but almost always chose the 3 h maximum wait (fixed). Wording told drivers to "pull over" at a raw highway point (fixed) |
| 12 | Nearby dhabas/pumps | ✅ A failed lookup was shown as "no places exist" (fixed) |
| 13 | Hindi voice (Polly) | ✅ Endpoint read **any** text aloud, with no throttling: a cost-abuse vector (fixed) |
| 14 | WhatsApp/share link | ✅ Share text lacked the day ("tomorrow") (fixed) |
| 15 | 23 Dec 2025 replay | ⚠️ The README table showed only Lucknow. Delhi caught 2 of 6 thick-fog hours. Verification scores are now computed and shown |
| — | "GPS never cached in S3" | ❌ The weather grid for a GPS route was written to S3, keyed by a hash of the coordinates (fixed) |
| — | "Local mode works without AWS" | ❌ The default page (Delhi → Lucknow via `/api/plan`) returned 502 without AWS (fixed) |
| — | EventBridge refresh | ⚠️ It fed `/api/forecast`, which the page never called. It now serves the default Delhi ⇄ Lucknow search |

## 2. Overall code health

The baseline was small, readable and well factored: pure model code, lazy AWS clients, and honest copy about limits. It had 18 passing tests. The weaknesses were all at the edges:
- Outside-service failures all collapsed into a generic 502.
- A public, unthrottled API called paid services.
- A few privacy and safety-copy gaps.
- Time sampling coarse enough to change recommendations.
- Untested failure paths.

## 3. Findings

Severity: **P0** critical or safety, **P1** major, **P2** edge case, reliability or UX, **P3** minor.

### P1

**F1. `/api/speak` was a free, unthrottled text-to-speech service (cost abuse).**
`app.py` (`GET /api/speak`), `template.yaml`. Any 1–400 character text went to Polly neural, which bills per character, and the HTTP API had no throttling at all. A script calling it continuously could run up a bill of hundreds to thousands of USD per day. The same applied, less sharply, to `/api/plan`: ~25–45 Amazon Location calls per uncached route.
*Fix:*
- Only mostly-Devanagari text is accepted (`voice.is_hindi_advice`).
- Synthesised audio is cached in S3 by hash (`app.speak`), so the same advice costs one Polly call.
- Stage throttling was added (`template.yaml` `DefaultRouteSettings`/`RouteSettings`): speak 1 rps (burst 3), plan and stops 5 rps (burst 10), others 20 rps (burst 40).
- Polly no longer retries throttling with a second voice (`voice._FALLBACK_CODES`).

*Remaining:* limits are stage-wide, not per client. HTTP APIs can't use AWS WAF. Add an AWS Budgets alarm, and put CloudFront + WAF in front for per-IP limits.

**F2. Weather grid for GPS routes was written to S3, contradicting the README's privacy claim.**
`app.plan` → `_cached("weather/{sha1(origin|destination)}/…")` ran for GPS routes too. The key hash covers ~10¹¹ possible 4-decimal points in India, so it is brute-forceable by anyone who can read the bucket. GPS plan responses were also sent `Cache-Control: public`.
*Fix:*
- GPS routes use memory-only caching (`persist = not uses_gps`, `app.py:254`).
- GPS plans and `near`-biased suggestions are sent `private, no-store`.
- The generic 502 handler no longer logs exception messages for requests containing a GPS point (`app.py:415`).
- The local server logs paths only, not query strings.

*Regression tests:* `PrivacyTest` in `tests/test_api.py`. The log test was confirmed to fail without the fix.

**F3. Departure-time sampling used the earlier full hour at segment entry.** `model.simulate_trip`, `model._risk_at`.
- Open-Meteo values are instantaneous at the top of the hour. The code floored the time, so a car at 05:59 got the 05:00 value.
- It also read risk at segment *entry*, while the forecast point is the segment's *middle* (18–37 minutes later).
- The bias was up to ~1.5 h during morning burn-off, exactly when risk changes fastest.

The 30-min departure steps were partly illusory, and the recommendation shifted. In the replay it is 09:30, not 10:00; leaving at 05:00 means 225 km of thick fog, not 250.
*Fix:* risk is read at the estimated time the car reaches each segment's middle, linearly interpolated between hours. *Tests:* `TimingTest` in `tests/test_simulation.py`.

**F4. The fog break suggested pulling over at a raw highway point.**
`index.html` (`drawBreak`, `hindiAdvice`). The text said "pull over near X", and the map marker sat on the expressway centreline. Stationary vehicles on expressway shoulders are a known cause of fog pile-ups.
*Fix:*
- The copy now says "wait … at a dhaba, petrol pump, wayside facility or in town, never on the highway shoulder", in English and in the Hindi voice ("सड़क किनारे नहीं").
- Nearby-place distances are labelled straight-line, with an expressway-exit caveat.
- A failed lookup now says so, instead of implying no places exist.

**F5. Default page broken in local development; EventBridge pipeline unused by the UI.**
The page's default request, `/api/plan?from=Delhi&to=Lucknow`, needed Amazon Location, so it returned 502 locally. Meanwhile the hourly ingest only fed `/api/forecast`, which the page never calls.
*Fix:* `app.plan` routes Delhi ⇄ Lucknow (with aliases such as "New Delhi") to the featured corridor, served from the hourly forecast (`FEATURED`, `app.py:41`). Effects:
- Zero Amazon Location and zero Open-Meteo calls per visit.
- Works without AWS.
- Latency: 1.97 s cold, 0.12 s warm locally.

### P2

| # | Finding | Location | Fix |
|---|---|---|---|
| F6 | Fog break almost always waited the 3 h maximum. The 8-units/hour wait penalty was smaller than the gain from letting *moderate* fog fade (baseline replay: 35 of 38 proposed breaks were 180 min) | `model.fog_break` | `model.choose_break`: least thick fog, then the shortest wait within ×1.3+10 of the best exposure (the same rule as `recommend`). Replay waits now range 30–180 min |
| F7 | Open-Meteo timeout (30 s) equalled the Lambda timeout, so a slow Open-Meteo caused a Lambda timeout instead of an error message. No retry, no 429 handling | `weather._get` | 9 s timeout, one retry on 429/5xx/network errors, clear `ForecastUnavailable` → 503 |
| F8 | Open-Meteo response not validated. A short or ragged answer would attach weather to the wrong segment or crash with IndexError | `weather.validate`, `model.build_grid` | Location count, fields and series lengths are checked |
| F9 | Empty route / no geometry / missing `Position` → IndexError or KeyError → 502 | `routing.route`, `routing.geocode` | → 400 "Couldn't find a road route…" |
| F10 | Every outside failure → 502 "Could not build the forecast" (wrong message for suggest, speak, stops) | `app.api_handler` | `ServiceUnavailable` → 503 naming the service. Amazon Location `ValidationException` → 400. boto3 standard retries + 3 s/8 s timeouts |
| F11 | Stale S3 forecast served forever if the scheduler stopped. All options then fell outside the grid, and users saw "No departure fits…" | `app.latest_forecast` | Older than 3 h → re-fetch, falling back to the stale copy if Open-Meteo is down |
| F12 | Unbounded in-memory plan cache in warm Lambdas | `app._plan_cache` | LRU, 64 entries |
| F13 | `routes/` (and the new `audio/`) S3 prefixes never expired | `template.yaml` | 30-day lifecycle rules |
| F14 | Local server set `BUCKET=local-no-bucket`. With AWS credentials present, it would write route and forecast data to that name, which may belong to someone else | `scripts/local_server.py`, `app.bucket()` | No bucket → no S3 |
| F15 | A cell missing one signal could score "lower risk" while the UI said "we counted those as foggy" | `model.build_grid` | Flagged cells are floored at 25 (patchy). The UI copy now matches |
| F16 | If the Leaflet CDN failed, `drawMap` threw inside `render()`, and the whole result was replaced by an error | `index.html` | Map wrapped in try/catch with a message |
| F17 | Segment and station names (from Amazon Location) went into SVG `innerHTML` unescaped | `index.html` `drawHeat` | `esc()` |
| F18 | "That start keeps you out of the fog for the whole drive" read as a guarantee | `index.html` | "Little thick fog is forecast … It's a forecast, not a guarantee." |
| F19 | Day labels: only "(next day)" relative to the first option. Hindi times and the share text had no day at all | `index.html` | "tomorrow" / "the day after tomorrow" relative to IST today. Hindi "कल/परसों". Share text includes the day, the fog break, and "not a guarantee" |
| F20 | API responses 100–400 KB uncompressed (HTTP APIs don't gzip) | `app._compress` | gzip when accepted: plan 177 → 18.5 KB, replay 139 → 15.4 KB |
| F21 | Advisor CPU time (2.2 s for a 1,000 km route on a laptop; several times that on a 512 MB arm64 Lambda) | `model.simulate_trip`, `fog_break` | Float-hour simulation, a shared `_Road`, and prefix reuse in the fog-break search: **0.48 s** (4.6×). Equivalence with brute force is property-tested |
| F22 | `/api/suggest` returned 400 if `near` was outside India; `/api/stops` crashed on items missing `Position` | `app._route`, `routing.nearby_stops` | `near` is ignored if invalid; bad items are skipped; results sorted nearest first |
| F23 | Replay validation was cherry-picked. The README table showed Lucknow (good) and omitted Delhi (POD 33% for thick fog). The heading said "The airports say yes" | `README.md`, `index.html` | `model.verify` computes hits, misses, false alarms and POD/FAR/CSI per station and pooled. Shown on the page and in the README with a small-sample caveat |

### P3

- Local server served Polly audio as base64 text: fixed (it now decodes `isBase64Encoded` and forwards all headers).
- IAM: `S3CrudPolicy` → `S3ReadPolicy` + `S3WritePolicy` (no delete).
- `slider` has `aria-valuetext`; object URLs for audio are revoked.
- Template description still said "Delhi-Lucknow corridor": updated.

## 4. Not changed, deliberately

- **Band labels vs. the visibility mapping.** Score 70 ("dense, under ~200 m") corresponds to forecast visibility ≈ 600 m. This is a defensible conservative calibration, because NWP visibility runs high in fog: 400–1,700 m was forecast while 48–97 m was measured. Changing it without more ground truth would be guesswork. It is now documented in the README.
- **Disagreement threshold** uses raw physics risk while the score uses physics at 85%. Harmless (a disagreeing cell always scores ≥ 38) and left as is.
- **Geo IAM `Resource: "*"`.** The `geo-places`/`geo-routes` provider ARNs could be scoped, but this can't be verified without deploying. Polly can't be scoped.
- **CORS `*`** on a credential-less GET API is not a vulnerability. If the page is only ever served from the same origin, CORS can be removed entirely.
- **No `requirements.txt`.** The code relies on the Lambda runtime's bundled boto3 having `geo-places`/`geo-routes` (Nov 2024 APIs). The live deployment's forecast endpoint answered during the audit (forecast generated 12 minutes earlier), but the Location endpoints were not called on the live app, to avoid charges. Bundling boto3 would remove the dependency at the cost of package size and cold start.
- **The recommendation can choose a night departure** if that is the only way to avoid dense fog. This is a product decision (night-driving risk isn't modelled). Documented.

## 5. Remaining concerns

1. **No per-client rate limiting** (see F1). Add a Budgets alarm before the demo.
2. **Model skill is unproven.** One event, two stations. Delhi thick-fog detection was 2 of 6 hours. The 30-day forecast history is stored but unused.
3. **Forecast horizon** (3 days) limits departures on routes over ~1,500 km late in the day. Long trips are simulated as non-stop driving.
4. **GPS routes stay in a warm Lambda's memory** for up to 24 h (bounded to 64 entries, never persisted). Acceptable, but worth knowing.
5. **`sam build`/`sam validate` not run**: SAM CLI is not installed here. `cfn-lint` 1.60.1, which applies the SAM transform, passes.
6. The **Leaflet CDN** has no SRI hash.
