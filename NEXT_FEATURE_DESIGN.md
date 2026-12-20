# Design: "leave after" and "arrive by"

Status: **design only, not implemented.** Nothing here changes the app yet.

## The problem

Today the app answers one question: *"If I leave in the next 20 hours, when should I go?"*
- `app.advise` simulates a departure every 30 minutes from the next half hour (`window_start`) for `WINDOW_HOURS = 20`.
- `model.recommend` picks the earliest departure with the least thick fog and near-least overall fog exposure.

Real trips have constraints:
- **"I can't leave before 4 pm"**: leave after.
- **"I must be in Lucknow by 9 am"**: arrive by.

The feature adds those constraints. It must never claim that a departure is fog-free or safe. The forecast misses fog: in the backtest, Model B missed 22% of fog hours and 63% of its warnings did not verify.

## Behaviour

### Leave after

- **Input:** earliest departure `T` (IST date and time).
- **Optional:** flexibility `F`, how much later the user could leave (default 6 h; choices 2, 4, 6, 12 h).
- **Search:** departures every 30 min from `max(T, window_start(now))` to `T + F`. The search stops where trips would run past the forecast (see horizon).
- **Recommend:** `model.recommend`, unchanged: least dense-fog km, then exposure within tolerance, then earliest.
- **If `T` is in the past:** search from now, and say so.

### Arrive by

- **Input:** latest arrival `A`.
- **Optional:** earliest acceptable departure `E` (default: `A` minus 3 × the clear-road duration).
- **Fog changes the trip duration.** The simulator slows the car in fog, to as little as half speed. So the departure must **not** be computed as `A − typical duration`.
- **Search:**
  - Simulate every 15-min departure in `[max(E, now), A − clear-road duration]`.
  - Keep only trips whose **simulated** arrival is at or before `A − buffer`. Default buffer: 30 min.
  - Arrival is not guaranteed to be monotone in departure time under a discretised fog grid, so no binary search: every candidate is enumerated. There are at most about 100 per request, each about 1 ms with `detail=False`.
- **Recommend among feasible trips:**
  1. least dense-fog km;
  2. exposure within the existing tolerance (`≤ best × 1.3 + 10`);
  3. **the latest departure**: less waiting, and nobody is sent out earlier than needed;
  4. tie: the larger arrival buffer.
- **If no trip is feasible:** say so. Show the trip with the earliest arrival and by how much it would be late. Never quietly relax the deadline.

### Both modes

- **Show the alternatives:** the full option list stays, as now, so the user can see the trade-off. Departures outside the constraint are greyed out, not hidden.
- **Fog break:** `model.fog_break` (stop and wait) is offered as today. For arrive-by, only if the break still meets `A − buffer`.

## Edge cases

| Case | Handling |
|---|---|
| Crossing midnight | All times are full IST datetimes, never bare clock times. "Arrive by 08:00" entered at 22:00 means tomorrow 08:00. The UI shows the date whenever it is not today. |
| Departure in the small hours | Flag every option departing between 22:00 and 05:00 as night driving, a separate risk from fog. Do not prefer it on fog grounds alone. A user preference can exclude it (below). |
| Forecast horizon | The forecast grid holds 72 h, but performance beyond 30 h ahead is unvalidated: the archive keeps leads only up to 30 h. **Search no further than 24 h ahead.** If `A` or `T + F` is beyond that, reply: "The forecast doesn't reach that far yet; check again after HH:MM", meaning when the horizon will cover it. |
| Trip runs past the forecast | Excluded, as `departure_options` does now (`km_by_band.unknown > 0`). If all are excluded, the horizon message applies. |
| Missing weather for a segment | Counted as unknown and excluded, as now. If more than 10% of the corridor is unknown, say the forecast is incomplete rather than recommend. |
| Deadline already impossible | E.g. the clear-road duration exceeds `A − now`. Say so immediately, before any fog simulation. |
| Daylight saving | None in IST. |
| Very long flexibility | Capped at the 24 h horizon. |
| Reverse direction (Lucknow → Delhi) | Same logic with `direction="reverse"`. |
| User's own route (GPS or typed) | Same privacy rule as now: nothing derived from GPS is persisted. Constraint times are not personal data, but are not logged with routes either. |

## Preferences (phase 2)

- **Avoid night driving (22:00–05:00):** a hard filter; default off.
- **Maximum wait in a fog break:** caps `BREAK_WAITS`.
- **Arrival buffer:** 0, 15, 30 or 60 min; default 30.

Stored only in the browser (localStorage), never on the server.

## API

Extend the existing `GET /api/plan` and the featured-route live call. No new route.

```
GET /api/plan?from=...&to=...&constraint=leave_after&time=2026-12-21T16:00&flex_h=6
GET /api/plan?from=...&to=...&constraint=arrive_by&time=2026-12-22T09:00&buffer_min=30
```

- `time` is IST local time, `YYYY-MM-DDTHH:MM`. Validate as for the accuracy dates; reject anything more than 7 days away with a 400.
- Response: the current `options` and `recommended`, plus:

```json
"constraint": {
  "type": "arrive_by", "time": "2026-12-22T09:00", "buffer_min": 30,
  "feasible": true, "searched": ["2026-12-21T22:00", "2026-12-22T06:15"],
  "beyond_horizon": false, "message": null
},
"options": [{ "...": "...", "meets_constraint": true, "night_driving": false, "buffer_min": 42 }]
```

## Backend changes

| File | Change |
|---|---|
| `model.py` | Add `arrive_by_options(corridor, grid, deadline, earliest, step=15, direction, buffer)`, built on `simulate_trip(detail=False)`, re-run with detail for the chosen trips. Add `recommend_arrive_by(options)` with the ordering above. `departure_options` and `recommend` unchanged. |
| `app.py` | Parse and validate `constraint`, `time`, `flex_h` and `buffer_min`. Set the search window from them instead of `window_start` + `WINDOW_HOURS`. Pass the constraint block through. |
| `web/index.html` | A three-way control (Leave now / Leave after / Arrive by) and a date-time input above the result. The recommendation sentence adapts ("Leave at 06:15 to arrive around 08:20"). Infeasible options are greyed. |

## Wording rules

- Say: "least forecast fog on the way", "lower fog risk", "the forecast can miss fog".
- Never say: "fog-free", "safe", "guaranteed", "you will arrive by".
- Arrival times are "around HH:MM (forecast)". The simulator's fog slowdown is a model, not a measurement.
- Next to every recommendation, link to the accuracy tab and give one honest line, for example "In past winters this model missed about 1 in 5 foggy hours."

## Tests

- **Leave after:**
  - no option departs before `T`;
  - `T` in the past starts at now;
  - flexibility caps the window.
- **Arrive by:**
  - every recommended trip's simulated arrival ≤ `A − buffer`;
  - the infeasible case names the shortfall;
  - fog slowdown makes a nominally feasible departure infeasible (fixture with dense fog on the route).
- **Ordering:** arrive-by prefers the latest feasible departure among equally foggy ones.
- **Midnight:** "arrive by 08:00" entered at 22:00 resolves to tomorrow; a search window spanning midnight.
- **Horizon:** a deadline 30 h away gives the horizon message, not a recommendation.
- **Night-driving flag:** set exactly for 22:00–05:00 departures.
- **Validation:** malformed time, an out-of-range `flex_h` or a negative buffer each give a 400 with a message.
- **Wording:** no "safe" or "fog-free" in responses or `index.html` (extend the existing wording test).
- **Browser:** the control renders; arrive-by shows the deadline; infeasible options are greyed.

## AWS impact

- No new resources.
- Arrive-by simulates up to about 100 departures (15-min steps over up to 24 h) instead of 40. That is a few milliseconds more Lambda time per request, inside the existing 30 s timeout and throttles.
- Caching keys are unchanged: the forecast grid is cached; constraint results are cheap to recompute.

## Effort estimate

| Work | Estimate |
|---|---|
| Backend: model and API | 1 day |
| Frontend | 1 day |
| Tests | 0.5 day |
| Wording review | 0.5 day |

Risk is low: the simulator and recommendation logic already exist; this adds search windows and an ordering.
