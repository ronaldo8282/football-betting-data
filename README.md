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

- Friday 19:00–Saturday 06:30 HKT, Saturday 19:00–Sunday 06:30 HKT, and Sunday 19:00–Monday 06:30 HKT, every 30 minutes (`cron: "*/30 11-22 * * 5,6,0"` in UTC). Hours 11–22 stay on the UTC weekday; 22:30 UTC is 06:30 HKT the next morning.
- Wednesday, Thursday, and Friday 01:00–06:30 HKT, every 30 minutes, for UCL/Europa (`cron: "*/30 17-22 * * 2,3,4"` in UTC). 01:00 HKT is 17:00 UTC the previous day, so the cron weekdays are Tuesday–Thursday.
- Monday–Friday 12:00 and 18:00 HKT (`cron: "0 4,10 * * 1-5"` in UTC, same calendar day)

It can also be started manually with **Run workflow**. GitHub Actions cron can be delayed or skip a slot. Weekly compression into [`HKJC_Odds_2627_Archive`](https://docs.google.com/spreadsheets/d/11uu6aOUAHLM7gMDNLVYLqzGpF3Q5SYRf3DfCKAZkh5o/edit) is not enabled yet. It reuses the same repository secret `GOOGLE_SERVICE_ACCOUNT_JSON`.

### Manual run

1. Confirm the repository secret `GOOGLE_SERVICE_ACCOUNT_JSON` is set (never commit this file).
2. Open [Actions](https://github.com/ronaldo8282/football-betting-data/actions/workflows/hkjc-odds.yml) and run **Sync HKJC odds**.
3. Check the log for match and row counts, and that the Sheet append succeeded. Then confirm new rows in [`HKJC_Odds_History`](https://docs.google.com/spreadsheets/d/1ib79ZHnA9IdrGVpCtTQ0YV2HKsYjJesjxCg9ZyADKvU/edit). Do not expect tokens in the log.

The HKJC endpoint is unofficial and may change; a fetch or append failure exits non-zero.

## Sync Polymarket spreads

**Sync Polymarket spreads** reads soccer spread (讓球) quotes from the public gamma API `https://gamma-api.polymarket.com` and **appends** them to [`Polymarket 足球推介追蹤資料庫 (Polymarket Betting Tracker)`](https://docs.google.com/spreadsheets/d/1ltKtdutd5CQa6rOISUM7ogYFAKM9TFewG--NyQsE-gA/edit), tab `盤口快照 (Odds Snapshots)`. Each run adds a new snapshot. Earlier rows stay. The job does not write `投注追蹤記錄 (Betting Log)` or `策略績效總覽 (Performance Summary)`, and it does not touch the HKJC tracker or `HKJC_Odds_History`.

The call is read-only. It does not log in and does not place Polymarket orders.

Leagues match the HKJC odds allow-list: English Premier League, Spanish La Liga, German Bundesliga, Italian Serie A, French Ligue 1, UEFA Champions League, and UEFA Europa League. UEFA Conference League is excluded. Polymarket series ids are 10188, 10193, 10194, 10203, 10195, 10204, and 10209. Spread lines are taken from the `<event-slug>-more-markets` event (`sportsMarketType` `spreads`). First-half spreads and totals are not stored. The quote link is `https://polymarket.com/event/<slug>-more-markets`.

For each match the job keeps the one full-match spread with the best liquidity, and the second-best only when its liquidity is at least **50%** of the best (`SECOND_BEST_LIQUIDITY_RATIO = 0.50` in `scripts/fetch_polymarket_spreads.py`). At most two lines. Liquidity is Polymarket's own figure: `liquidityNum`, or the `liquidity` string when that number is missing. If both are missing, non-numeric, or not positive, the fallback is traded volume (`volumeNum`, then `volume`). Order-book depth is not queried. The log records which field was used.

A line is not a quote when it has no best bid. On those markets gamma's displayed price is the midpoint of 0 and the ask. That midpoint clusters around **46–47 cents** (treated as 45.0–49.0 cents) when the only ask is near 94 cents, usually with only a few dollars of liquidity. Those placeholders are dropped even if the liquidity number is large. Any other no-bid line is dropped too. A line under **$200** of liquidity (`MIN_REAL_LIQUIDITY`) is treated as almost no liquidity. If a match has no spread line left, the job stores nothing for that match. A real two-sided price near 46 cents (a bid and a tight ask) is eligible.

`換算歐洲賠率` is `1 / price`, with price in dollars, rounded half up to 2 decimal places (20.5¢ = 0.205 → 4.88). `Polymarket 報價 (¢)`, `買入價`, and `賣出價` are all in cents. Matches that kicked off more than 6 hours ago are skipped.

The schedule is the same as **Sync HKJC odds** (`hkjc-odds.yml` is unchanged):

- Friday 19:00–Saturday 06:30 HKT, Saturday 19:00–Sunday 06:30 HKT, and Sunday 19:00–Monday 06:30 HKT, every 30 minutes (`cron: "*/30 11-22 * * 5,6,0"` in UTC). The 22:30 UTC run is 06:30 HKT the next morning.
- Wednesday, Thursday, and Friday 01:00–06:30 HKT, every 30 minutes (`cron: "*/30 17-22 * * 2,3,4"` in UTC). Those UTC weekdays are the previous calendar day.
- Monday–Friday 12:00 and 18:00 HKT (`cron: "0 4,10 * * 1-5"` in UTC).

It can also be started manually with **Run workflow**. It reuses `GOOGLE_SERVICE_ACCOUNT_JSON`. The job does not share the spreadsheet. If that service account cannot edit the tracker, the append fails and no other tab is written.

### Manual run

1. Confirm the repository secret `GOOGLE_SERVICE_ACCOUNT_JSON` is set (never commit this file) and that the service account can edit the tracker.
2. A dry run prints the selected rows and does not write the Sheet: `python scripts/fetch_polymarket_spreads.py --dry-run`.
3. Open [Actions](https://github.com/ronaldo8282/football-betting-data/actions/workflows/polymarket-spreads.yml) and run **Sync Polymarket spreads** only when the sheet write is intended.
4. Check the log for match lines, liquidity source, and the Sheet append. Then confirm new rows on `盤口快照 (Odds Snapshots)`. Do not expect tokens in the log.

## Sync Club Elo (canceled)

**Sync Club Elo** is present but **canceled**. The public Club Elo API (`http://api.clubelo.com/{YYYY-MM-DD}`) has been returning 500/502 since September 2026 and may now require authentication that is not open. Do not enable a daily schedule for this workflow. A header-only `club_elo_latest.csv` remains in [`Club_Elo`](https://drive.google.com/drive/folders/1Jv2XnNSKNH6lVGSg9Nsm9ljCwG38FbgE). This repo stays focused on **Sync football data**, **Sync HKJC odds**, and **Sync Polymarket spreads**.

## Sync predictions.json

**Sync predictions.json** regenerates `web/predictions.json` from the Google Sheets betting tracker and commits it when the file changed. The schedule is Hong Kong time (HKT, UTC+8). GitHub cron uses UTC days, and the weekend window crosses midnight UTC, so the 08:10 HKT slot is a separate cron on the next UTC day:

- Friday, Saturday, and Sunday nights, hourly from 19:10 through 08:10 the next morning (`cron: "10 11-23 * * 5,6,0"` and `cron: "10 0 * * 6,0,1"` in UTC)
- Weekdays at 03:10 HKT. Monday 03:10 HKT is the Sunday-night 03:10 slot (Sunday 19:10 UTC), so the weekday cron is Tuesday–Friday only (`cron: "10 19 * * 1,2,3,4"` in UTC)
- Every day at 06:40, 08:30, 12:00, and 18:00 HKT (`cron: "40 22 * * *"`, `cron: "30 0 * * *"`, and `cron: "0 4,10 * * *"` in UTC)

It can also be started manually with **Run workflow**. About 320 scheduled runs per month. Recent runs finish in under a minute, so each bills 1 Actions minute, about 320 of the 2,000 free minutes on a private repo.

## Out of scope for now

- UEFA competitions (no Asian-handicap CSVs on football-data.co.uk)
