# football-betting-data

Private GitHub Actions jobs that sync football data into Google Drive folders under `Football_Betting_Data`.

## Sync football data

Downloads historical football CSVs from [football-data.co.uk](https://www.football-data.co.uk/) and overwrite-uploads them to the existing Google Drive folders under `Football_Betting_Data`.

This workflow covers six domestic leagues (E0, E1, SP1, D1, I1, F1) and the last three seasons (2627, 2526, 2425). It runs at 14:00 HKT on Mondays and Thursdays (`cron: "0 6 * * 1,4"` in UTC) and can also be started manually with **Run workflow**. The Tencent `football-sync.timer` was disabled on 2026-11-21 after a successful proof run; service units and rclone.conf remain on the server for rollback.

### Manual run

1. Confirm the repository secret `GOOGLE_SERVICE_ACCOUNT_JSON` is set (never commit this file).
2. Open [Actions](https://github.com/ronaldo8282/football-betting-data/actions/workflows/sync.yml) and run **Sync football data**.
3. Check the log for per-file row counts and last `Date`. Do not expect tokens in the log.

## Sync HKJC odds

A second workflow, **Sync HKJC odds**, fetches live HKJC football odds (HDC, HAD, HHA, HIL) from the unofficial GraphQL endpoint `https://info.cld.hkjc.com/graphql/base/` and **appends** those rows to the history spreadsheet [`HKJC_Odds_History`](https://docs.google.com/spreadsheets/d/1ib79ZHnA9IdrGVpCtTQ0YV2HKsYjJesjxCg9ZyADKvU/edit) in [`HKJC_Odds`](https://drive.google.com/drive/folders/1oDNN5N8gYEUZeQLIRqjHPwScGzF60EFM). Each run adds a new snapshot (with `fetched_at_hkt`); previous rows are kept. The job does not upload or create Drive CSV files.

Only odds from the five major leagues (EPL, SFL, GSL, ISA, FFL) plus UEFA Champions League (`UCL`) and UEFA Europa League (`UEC`, not `UEL`) are kept. The job still fetches the full HKJC pages, then filters before writing local CSVs and appending to the Sheet. English Championship, other divisions, and UEFA Europa Conference League are excluded. If a run has no allow-list matches, it exits successfully without appending.

The fetch schedule is live:

- Saturday 19:00–Sunday 06:30 HKT and Sunday 19:00–Monday 06:30 HKT, every 30 minutes (`cron: "*/30 11-22 * * 6,0"` in UTC)
- Wednesday, Thursday, and Friday 01:00–06:30 HKT, every 30 minutes, for UCL/Europa (`cron: "*/30 17-22 * * 2,3,4"` in UTC)
- Monday–Friday 12:00 and 18:00 HKT (`cron: "0 4,10 * * 1-5"` in UTC)

It can also be started manually with **Run workflow**. GitHub Actions cron can be delayed or skip a slot. Weekly compression into [`HKJC_Odds_2627_Archive`](https://docs.google.com/spreadsheets/d/11uu6aOUAHLM7gMDNLVYLqzGpF3Q5SYRf3DfCKAZkh5o/edit) is not enabled yet. It reuses the same repository secret `GOOGLE_SERVICE_ACCOUNT_JSON`.

### Manual run

1. Confirm the repository secret `GOOGLE_SERVICE_ACCOUNT_JSON` is set (never commit this file).
2. Open [Actions](https://github.com/ronaldo8282/football-betting-data/actions/workflows/hkjc-odds.yml) and run **Sync HKJC odds**.
3. Check the log for match and row counts, and that the Sheet append succeeded. Then confirm new rows in [`HKJC_Odds_History`](https://docs.google.com/spreadsheets/d/1ib79ZHnA9IdrGVpCtTQ0YV2HKsYjJesjxCg9ZyADKvU/edit). Do not expect tokens in the log.

The HKJC endpoint is unofficial and may change; a fetch or append failure exits non-zero.

## Sync Club Elo (canceled)

A third workflow, **Sync Club Elo**, is present but **canceled**. The public Club Elo API (`http://api.clubelo.com/{YYYY-MM-DD}`) has been returning 500/502 since September 2026 and may now require authentication that is not open. Do not enable a daily schedule for this workflow. A header-only `club_elo_latest.csv` remains in [`Club_Elo`](https://drive.google.com/drive/folders/1Jv2XnNSKNH6lVGSg9Nsm9ljCwG38FbgE). This repo stays focused on **Sync football data** and **Sync HKJC odds**.

## Sync predictions.json

**Sync predictions.json** regenerates `web/predictions.json` from the Google Sheets betting tracker and commits it when the file changed. The schedule is Hong Kong time (HKT, UTC+8). GitHub cron uses UTC days, and the weekend window crosses midnight UTC, so the 08:10 HKT slot is a separate cron on the next UTC day:

- Friday, Saturday, and Sunday nights, hourly from 19:10 through 08:10 the next morning (`cron: "10 11-23 * * 5,6,0"` and `cron: "10 0 * * 6,0,1"` in UTC)
- Weekdays at 03:10 HKT. Monday 03:10 HKT is the Sunday-night 03:10 slot (Sunday 19:10 UTC), so the weekday cron is Tuesday–Friday only (`cron: "10 19 * * 1,2,3,4"` in UTC)
- Every day at 06:40, 08:30, 12:00, and 18:00 HKT (`cron: "40 22 * * *"`, `cron: "30 0 * * *"`, and `cron: "0 4,10 * * *"` in UTC)

It can also be started manually with **Run workflow**. About 320 scheduled runs per month. Recent runs finish in under a minute, so each bills 1 Actions minute, about 320 of the 2,000 free minutes on a private repo.

## Out of scope for now

- UEFA competitions (no Asian-handicap CSVs on football-data.co.uk)
