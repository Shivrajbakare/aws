# analysis/: research code, not deployed

Nothing in this folder is packaged into the Lambda functions (template.yaml builds from `src/`)
or served by the app.

| File | What it does |
|---|---|
| `fetch_sources.py` | Downloads alternative-model forecasts (UKMO, KMA, GFS, CMA, ECMWF, ICON) from Open-Meteo's historical-forecast API for the backtest periods. No keys. Writes `data/sources.json.gz`. |
| `fog_study.py` | The statistical audit, visibility-bias analysis, ablation, threshold and split study, calibration and source comparison. Seeded. Writes `results/study_results.json`. |
| `data/`, `results/` | Outputs of the two scripts. Regenerate them rather than edit them. |

```
python analysis/fetch_sources.py   # optional; needed only for the source comparison
python analysis/fog_study.py       # about 40 s
```

The reports that quote these results:
- STATISTICAL_AUDIT_REPORT.md
- VISIBILITY_BIAS_ANALYSIS.md
- MODEL_ABLATION_REPORT.md

Every result from the full backtest is exploratory. The held-out test is described in MODEL_ABLATION_REPORT.md, section 4.
