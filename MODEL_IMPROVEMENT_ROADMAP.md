# Fog model improvement roadmap

Date: 20 December 2026. Based on STATISTICAL_AUDIT_REPORT.md, VISIBILITY_BIAS_ANALYSIS.md and MODEL_ABLATION_REPORT.md.

## Where the model stands

- **Model B (production)** catches 78% of fog hours (95% interval 72–84%). Only 37% of its fog warnings verify (28–45%).
  - It catches more than Model A **by construction**: it warns whenever A does.
  - Its F1 advantage over A for fog is not established (+0.07, −0.01 to +0.16).
  - For dense fog its F1 is worse (−0.09, −0.19 to −0.02).
  - Its score ranks fog hours better than A's: average precision 0.56 vs 0.44, difference +0.12 (+0.07 to +0.15).
- **The input that limits everything is forecast visibility.** It is about four times too clear in a typical hour and never went below 1 km in Nov–Dec 2026.
- **Re-tuning thresholds or the physics weight does not transfer between winters.** No re-tuning is proposed.
- **All evidence so far is reconstructed short-lead backtest at two airports.** No prospective result exists yet.

**Model A and Model B both stay available as separate candidates.** Neither has enough evidence to retire the other.

## Priorities

Each item states its evidence level. Nothing moves into production without meeting the criteria in FORWARD_VALIDATION_PLAN.md.

### Now (before more modelling)

1. **Deploy the validation archive and let it run.**
   - It is the only route to independent evidence.
   - It costs cents a month.
   - Its request count was reduced in this phase from about 190 to about 49 per run.
   - Evidence: none yet; this produces it.
2. **Shadow-archive UK Met Office inputs** (`ukmo_seamless`) alongside `best_match`.
   - In the backtest the same formula with UKMO inputs had +9 points fog precision (+6 to +13) and +0.07 fog F1 (+0.04 to +0.10). It pointed the same way in all three periods, but cost 13 points of dense recall.
   - Status: **exploratory** (picked as the best of five sources on the same data).
   - Users see no change while it is tested.
3. **Add observation stations** within 50 km of the corridor that report reliably.
   - More stations means more independent fog spells per winter, which is what limits every interval.

### Next (needs prospective data first)

4. **Decide the operating point as a product question, not a tuning question.**
   - Same F1, very different behaviour:

     | | Recall | Precision |
     |---|---|---|
     | B (production) | 78% | 37% |
     | "A + persistence" | 38% | 73% |

   - The choice depends on how drivers treat warnings that do not verify. That needs user research, not more backtesting.
   - The dashboard's precision–recall view shows the trade-off without changing thresholds.
5. **Separate the dense-fog warning from the fog warning.**
   - Every physics component lowers dense-fog F1 at threshold 70.
   - A dense-fog band driven more by forecast visibility, with physics adding only below a stricter saturation (depression < 0.5 °C), could be tested.
   - It must be pre-registered and tested on live data, because the backtest has already been used to find this.
6. **Lead-time-aware presentation.**
   - Once the archive has 6–24 h leads, report and display how skill decays with lead. Then decide how far ahead the app should offer departures (currently 20 h).

### Later or not at all

7. **Calibrated probabilities.** Not now: fitted probabilities were about twice too high in the next season, because fog frequency differs a lot between winters. Revisit after two winters of live data.
8. **Machine learning.** Not justified: about 134 independent fog spells, and a two-parameter tweak already fails to transfer between winters.
9. **Satellite fog detection** (INSAT-3D night-time fog products) for nowcasting the first hours. Promising in principle, but no open, documented feed has been verified. Investigate access and licence before any design.

## Explicitly not doing

- Changing the 45 and 70 thresholds to improve dashboard numbers.
- Retiring Model A or Model B.
- Presenting the risk index as a probability.
- Claiming improvement from backtest results tuned on the same data.
