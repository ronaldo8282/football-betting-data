# football-betting-data

Private GitHub Actions jobs that sync football data into Google Drive folders under `Football_Betting_Data`.

## Sync football data

Downloads historical football CSVs from [football-data.co.uk](https://www.football-data.co.uk/) and overwrite-uploads them to the existing Google Drive folders under `Football_Betting_Data`.

This workflow covers six domestic leagues (E0, E1, SP1, D1, I1, F1) and the last three seasons (2627, 2526, 2425). It runs at 14:00 HKT on Mondays and Thursdays (`cron: "0 6 * * 1,4"` in UTC) and can also be started manually with **Run workflow**. The Tencent `football-sync.timer` was disabled on 2026-11-21 after a successful proof run; service units and rclone.conf remain on the server for rollback.

### Manual run

1. Confirm the repository secret `GOOGLE_SERVICE_ACCOUNT_JSON` is set (never commit this file).
2. Open [Actions](https://github.com/ronaldo8282/football-betting-data/actions/workflows/sync.yml) and run **Sync football data**.
3. Check the log for per-file row counts and last `Date`. Do not expect tokens in the log.

## Sync HKJC odds (manual only)

A second workflow, **Sync HKJC odds**, fetches live HKJC football odds (HDC, HAD, HHA, HIL) from the unofficial GraphQL endpoint `https://info.cld.hkjc.com/graphql/base/` and **appends** those rows to the history spreadsheet [`HKJC_Odds_History`](https://docs.google.com/spreadsheets/d/1ib79ZHnA9IdrGVpCtTQ0YV2HKsYjJesjxCg9ZyADKvU/edit) in [`HKJC_Odds`](https://drive.google.com/drive/folders/1oDNN5N8gYEUZeQLIRqjHPwScGzF60EFM). Each run adds a new snapshot (with `fetched_at_hkt`); previous rows are kept. The job does not upload or create Drive CSV files.

Only odds from the five major leagues (EPL, SFL, GSL, ISA, FFL) plus UEFA Champions League and UEFA Europa League are kept. The job still fetches the full HKJC pages, then filters before writing local CSVs and appending to the Sheet. English Championship, other divisions, and UEFA Europa Conference League are excluded. If a run has no allow-list matches, it exits successfully without appending.

This workflow is **manual only** (`workflow_dispatch`). It has no schedule until a successful proof run. The football-data.co.uk Monday/Thursday 14:00 HKT schedule is unchanged. It reuses the same repository secret `GOOGLE_SERVICE_ACCOUNT_JSON`.

### Manual run

1. Confirm the repository secret `GOOGLE_SERVICE_ACCOUNT_JSON` is set (never commit this file).
2. Open [Actions](https://github.com/ronaldo8282/football-betting-data/actions/workflows/hkjc-odds.yml) and run **Sync HKJC odds**.
3. Check the log for match and row counts, and that the Sheet append succeeded. Then confirm new rows in [`HKJC_Odds_History`](https://docs.google.com/spreadsheets/d/1ib79ZHnA9IdrGVpCtTQ0YV2HKsYjJesjxCg9ZyADKvU/edit). Do not expect tokens in the log.

The HKJC endpoint is unofficial and may change; a fetch or append failure exits non-zero.

## Sync Club Elo (manual only)

A third workflow, **Sync Club Elo**, downloads [Club Elo](http://api.clubelo.com/) ratings for today's date in HKT (`http://api.clubelo.com/YYYY-MM-DD`) and overwrite-uploads a single UTF-8 file `club_elo_latest.csv` to [`Club_Elo`](https://drive.google.com/drive/folders/1Jv2XnNSKNH6lVGSg9Nsm9ljCwG38FbgE).

This workflow is **manual only** (`workflow_dispatch`). The intended schedule is daily 13:00 HKT (`cron: "0 5 * * *"` in UTC) after a successful proof run. The football-data.co.uk Monday/Thursday 14:00 HKT schedule and the manual-only HKJC odds workflow are unchanged. It reuses the same repository secret `GOOGLE_SERVICE_ACCOUNT_JSON`.

### Manual run

1. Confirm the repository secret `GOOGLE_SERVICE_ACCOUNT_JSON` is set (never commit this file).
2. Open [Actions](https://github.com/ronaldo8282/football-betting-data/actions/workflows/club-elo.yml) and run **Sync Club Elo**.
3. Check the log for the HKT date, club count, and whether the file was updated or created. Do not expect tokens in the log.

## Out of scope for now

- UEFA competitions (no Asian-handicap CSVs on football-data.co.uk)
