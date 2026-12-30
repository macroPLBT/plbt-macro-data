# Macro data pipeline

This repository collects public US macroeconomic series and publishes `macro.json` for the PLBT Macro panel. It contains only the data pipeline; the PLBT application and local credentials are not stored here.

## GitHub Actions

The `Update PLBT macro data` workflow runs daily at 06:17 UTC and can also be started manually from the Actions tab. Add these repository Actions secrets:

- `FRED_API_KEY` (optional; FRED series are skipped when absent)
- `BEA_USER_ID` (optional; BEA series are skipped when absent)

The keyless BLS, Treasury, New York Fed, and Federal Reserve collectors continue to run without those secrets. Each run exports and validates `macro.json`, scans the repository for credential patterns, then commits the public snapshot.

## Run locally

Requires Python 3.12 or newer:

```powershell
python -m pip install -r requirements.txt
python -m tools.run_daily
python -m collectors.fed_h41
python -m tools.export_macro macro.json
python -m tools.check_macro_quality macro.json
```

Secrets may be set in the process environment. Do not commit `.env`, raw collector responses, or the SQLite database. Generated raw files and database are ignored by `.gitignore`.
