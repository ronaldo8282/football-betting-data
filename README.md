# football-betting-data

Private GitHub Actions job that downloads historical football CSVs from [football-data.co.uk](https://www.football-data.co.uk/) and overwrite-uploads them to the existing Google Drive folders under `Football_Betting_Data`.

This first workflow covers six domestic leagues (E0, E1, SP1, D1, I1, F1) and the last three seasons (2627, 2526, 2425). It is manual only (`workflow_dispatch`) until a successful run is proven and the Tencent `football-sync.timer` is disabled. Do not add a schedule before that, to avoid dual writes.

## Run a proof

1. Confirm the repository secret `GOOGLE_SERVICE_ACCOUNT_JSON` is set (never commit this file).
2. Open [Actions](https://github.com/ronaldo8282/football-betting-data/actions) and run **Sync football data**.
3. Check the log for per-file row counts and last `Date`. Do not expect tokens in the log.

## Out of scope for now

- HKJC live odds (later workflow)
- UEFA competitions (no Asian-handicap CSVs on football-data.co.uk)
- Changing the Tencent timer from this repo
