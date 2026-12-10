#!/usr/bin/env python3
"""
Fetch Polymarket soccer spread quotes and append a snapshot to the
Polymarket tracker sheet.

Read-only. This script calls the public gamma API only. It does not
place orders or call a trading endpoint.

For each match, keep the full-match spread with the best Polymarket
liquidity, plus the second-best only when its liquidity is at least
SECOND_BEST_LIQUIDITY_RATIO (50%) of the best. At most two lines.

Lines with no bid are not quotes. Gamma's displayed price on those
markets is the midpoint of 0 and the ask, which clusters around 46–47
cents when the only ask is near 94 cents. Those placeholders are
dropped even if the liquidity figure is large. A match with no spread
that has real liquidity produces no rows.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

import requests

GAMMA_API_BASE = "https://gamma-api.polymarket.com"
EVENT_URL_BASE = "https://polymarket.com/event/"
HKT = timezone(timedelta(hours=8))

# Same spreadsheet the tracker already uses. Append only to the snapshot tab.
SHEETS_SPREADSHEET_ID = "1ltKtdutd5CQa6rOISUM7ogYFAKM9TFewG--NyQsE-gA"
SHEETS_TAB = "盤口快照 (Odds Snapshots)"
# Never write these tabs, and never write the HKJC odds workbook.
FORBIDDEN_TABS = (
    "投注追蹤記錄 (Betting Log)",
    "策略績效總覽 (Performance Summary)",
)
HKJC_SPREADSHEET_ID = "1ib79ZHnA9IdrGVpCtTQ0YV2HKsYjJesjxCg9ZyADKvU"
SHEETS_SCOPES = ("https://www.googleapis.com/auth/spreadsheets",)

# Header row already on the snapshot tab. Keep this order stable.
SHEET_COLUMNS = (
    "抓取時間(HKT)",
    "開賽時間(HKT)",
    "聯賽",
    "對賽組合 (主 vs 客)",
    "盤口類型",
    "讓球線",
    "Polymarket 報價 (¢)",
    "買入價",
    "賣出價",
    "成交量",
    "流動性",
    "流動性排名(1/2)",
    "換算歐洲賠率",
    "Polymarket 報價頁",
)

# HKJC allow-list competitions, in the same order as fetch_hkjc_odds.py:
# EPL, La Liga, Bundesliga, Serie A, Ligue 1, UCL, Europa League.
# Series ids are Polymarket's /sports ids for those leagues.
# UEFA Conference League is not included.
LEAGUES: tuple[tuple[str, str], ...] = (
    ("10188", "English Premier League"),
    ("10193", "Spanish La Liga"),
    ("10194", "German Bundesliga"),
    ("10203", "Italian Serie A"),
    ("10195", "French Ligue 1"),
    ("10204", "UEFA Champions League"),
    ("10209", "UEFA Europa League"),
)

SPREAD_MARKET_TYPE = "spreads"
MARKET_TYPE_LABEL = "讓球"
# Full-match spreads only. first_half_spreads and totals stay out.

# Second line is kept only when its liquidity is at least this fraction of the best.
SECOND_BEST_LIQUIDITY_RATIO = Decimal("0.50")
MAX_LINES_PER_MATCH = 2

# Gamma prints a fake midpoint near 46–47 cents when bestBid is missing and
# the only ask sits around 92–95 cents. The band is that cluster, with a
# small margin (45.0–49.0 cents). A real 46 cent quote that has a bid is
# not a placeholder.
PLACEHOLDER_PRICE_MIN = Decimal("0.45")
PLACEHOLDER_PRICE_MAX = Decimal("0.49")

# Books under this are "almost no liquidity". Observed placeholders sit
# around $2–$70. Two-sided spread books in these leagues are in the thousands.
MIN_REAL_LIQUIDITY = Decimal("200")

# Keep a match that kicked off recently (in-play, extra time). Older open
# events are leftovers, not a live quote.
KICKOFF_LOOKBACK = timedelta(hours=6)

# Gamma rejects limit >= 60 with HTTP 406. 50 is the largest page that works.
PAGE_LIMIT = 50
MAX_PAGES = 20

SECRET_NEEDLES = (
    "access_token",
    "refresh_token",
    "client_secret",
    "private_key",
    "Authorization",
    "GOOGLE_SERVICE_ACCOUNT_JSON",
)

DEFAULT_HEADERS = {
    "Accept": "application/json",
    "User-Agent": "football-betting-data/polymarket-spreads",
}


def log(msg: str) -> None:
    print(msg, flush=True)


def redact(err: str) -> str:
    lower = err.lower()
    if any(needle.lower() in lower for needle in SECRET_NEEDLES):
        return "[redacted error]"
    return err


def parse_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not number.is_finite():
        return None
    return number


def parse_json_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return []
        if isinstance(parsed, list):
            return parsed
    return []


def format_hkt(moment: datetime) -> str:
    """Format an aware datetime as HKT. UTC evening times roll onto the next HKT date."""
    if moment.tzinfo is None:
        raise ValueError("datetime must be timezone-aware")
    return moment.astimezone(HKT).strftime("%Y-%m-%d %H:%M:%S+08:00")


def parse_kickoff(value: Any) -> datetime | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    text = text.replace("Z", "+00:00")
    if " " in text and "T" not in text:
        text = text.replace(" ", "T", 1)
    # "2026-12-12T15:00:00+00" is not accepted by fromisoformat.
    if len(text) >= 3 and text[-3] in "+-" and text[-2:].isdigit():
        text += ":00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def format_cents(price: Decimal) -> str:
    cents = (price * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return format(cents, "f")


def format_decimal_odds(price: Decimal) -> str:
    """European odds = 1 / price, price in dollars. 0.205 → 4.88."""
    if price <= 0:
        raise ValueError("price must be positive")
    odds = (Decimal("1") / price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return format(odds, "f")


def format_amount(value: Decimal) -> str:
    amount = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return format(amount, "f")


def quote_price(market: dict[str, Any]) -> Decimal | None:
    """Price of the spread side (first outcome), in dollars."""
    prices = parse_json_list(market.get("outcomePrices"))
    if not prices:
        return None
    return parse_decimal(prices[0])


def is_placeholder_quote(price: Decimal | None, best_bid: Decimal | None) -> bool:
    """True for a no-bid line whose displayed price sits around 46–47 cents."""
    if price is None:
        return False
    no_bid = best_bid is None or best_bid <= 0
    return no_bid and PLACEHOLDER_PRICE_MIN <= price <= PLACEHOLDER_PRICE_MAX


def liquidity_figure(market: dict[str, Any]) -> tuple[Decimal, str]:
    """Polymarket liquidity, then volume if that figure is missing or not positive.

    Primary: liquidityNum, then the liquidity string (the same figure).
    Fallback: volumeNum, then volume. Order-book depth is not requested.
    """
    for key in ("liquidityNum", "liquidity"):
        number = parse_decimal(market.get(key))
        if number is not None and number > 0:
            return number, key
    for key in ("volumeNum", "volume"):
        number = parse_decimal(market.get(key))
        if number is not None and number > 0:
            return number, key
    return Decimal("0"), "none"


def volume_figure(market: dict[str, Any]) -> Decimal | None:
    for key in ("volumeNum", "volume"):
        number = parse_decimal(market.get(key))
        if number is not None and number >= 0:
            return number
    return None


def format_line(value: Any) -> str:
    number = parse_decimal(value)
    if number is None:
        return "" if value is None else str(value).strip()
    text = format(number.normalize(), "f")
    if text in ("-0", "0", "0.0"):
        return "0"
    return text


def line_label(market: dict[str, Any]) -> str:
    title = str(market.get("groupItemTitle") or "").strip()
    if title:
        return title
    outcomes = parse_json_list(market.get("outcomes"))
    team = str(outcomes[0]).strip() if outcomes else ""
    line = format_line(market.get("line"))
    if team and line:
        return f"{team} ({line})"
    return team or line or str(market.get("question") or "").strip()


def classify_market(market: dict[str, Any]) -> str:
    """Return 'keep', 'ignore' (not a full-match spread), or a rejection code."""
    if str(market.get("sportsMarketType") or "") != SPREAD_MARKET_TYPE:
        return "ignore"
    if market.get("closed") is True:
        return "closed"
    if market.get("active") is False:
        return "inactive"
    if market.get("acceptingOrders") is False:
        return "not_accepting"
    price = quote_price(market)
    if price is None or price <= 0 or price >= 1:
        return "bad_price"
    bid = parse_decimal(market.get("bestBid"))
    if is_placeholder_quote(price, bid):
        return "placeholder"
    if bid is None or bid <= 0:
        return "no_bid"
    liquidity, _source = liquidity_figure(market)
    if liquidity < MIN_REAL_LIQUIDITY:
        return "thin_liquidity"
    return "keep"


def second_line_is_close(best: Decimal, second: Decimal) -> bool:
    """True when the second line's liquidity is at least 50% of the best."""
    if best <= 0:
        return False
    return second >= best * SECOND_BEST_LIQUIDITY_RATIO


def select_match_lines(markets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pick at most two full-match spreads for one match.

    Rank by Polymarket liquidity (volume only when liquidity is missing or
    not positive). Keep rank 1. Keep rank 2 only when it is close to rank 1.
    """
    chosen: list[dict[str, Any]] = []
    for market in markets:
        if classify_market(market) != "keep":
            continue
        price = quote_price(market)
        bid = parse_decimal(market.get("bestBid"))
        if price is None or bid is None:
            continue
        liquidity, source = liquidity_figure(market)
        chosen.append(
            {
                "market": market,
                "price": price,
                "bid": bid,
                "ask": parse_decimal(market.get("bestAsk")),
                "liquidity_value": liquidity,
                "liquidity_source": source,
                "volume_value": volume_figure(market),
                "label": line_label(market),
            }
        )
    chosen.sort(
        key=lambda item: (
            -item["liquidity_value"],
            -(item["volume_value"] if item["volume_value"] is not None else Decimal("0")),
            item["label"],
        )
    )
    if not chosen:
        return []
    kept = [chosen[0]]
    if len(chosen) > 1 and second_line_is_close(
        chosen[0]["liquidity_value"], chosen[1]["liquidity_value"]
    ):
        kept.append(chosen[1])
    kept = kept[:MAX_LINES_PER_MATCH]
    for rank, item in enumerate(kept, start=1):
        item["liquidity_rank"] = str(rank)
    return kept


def more_markets_url(slug: str) -> str:
    text = (slug or "").strip().strip("/")
    if not text:
        return ""
    if not text.endswith("-more-markets"):
        text = f"{text}-more-markets"
    return EVENT_URL_BASE + text


def matchup_label(event: dict[str, Any]) -> str:
    home = ""
    away = ""
    for team in event.get("teams") or []:
        if not isinstance(team, dict):
            continue
        ordering = str(team.get("ordering") or "").lower()
        name = str(team.get("name") or "").strip()
        if ordering == "home":
            home = name
        elif ordering == "away":
            away = name
    if home and away:
        return f"{home} vs {away}"
    title = str(event.get("title") or "")
    title = title.split(" - ")[0].strip().replace(" vs. ", " vs ")
    return title


def event_kickoff(event: dict[str, Any]) -> datetime | None:
    for key in ("startTime", "startDate"):
        parsed = parse_kickoff(event.get(key))
        if parsed is not None:
            return parsed
    for market in event.get("markets") or []:
        if not isinstance(market, dict):
            continue
        parsed = parse_kickoff(market.get("gameStartTime"))
        if parsed is not None:
            return parsed
    return None


def kickoff_in_snapshot_window(kickoff: datetime, now: datetime) -> bool:
    return kickoff >= now.astimezone(timezone.utc) - KICKOFF_LOOKBACK


def build_sheet_row(
    event: dict[str, Any],
    chosen: dict[str, Any],
    fetched_at: str,
) -> dict[str, str]:
    kickoff = event_kickoff(event)
    price: Decimal = chosen["price"]
    bid: Decimal = chosen["bid"]
    ask: Decimal | None = chosen["ask"]
    volume: Decimal | None = chosen["volume_value"]
    row = {
        "抓取時間(HKT)": fetched_at,
        "開賽時間(HKT)": format_hkt(kickoff) if kickoff is not None else "",
        "聯賽": str(event.get("_league") or ""),
        "對賽組合 (主 vs 客)": matchup_label(event),
        "盤口類型": MARKET_TYPE_LABEL,
        "讓球線": chosen["label"],
        "Polymarket 報價 (¢)": format_cents(price),
        "買入價": format_cents(bid),
        "賣出價": format_cents(ask) if ask is not None and ask > 0 else "",
        "成交量": format_amount(volume) if volume is not None else "",
        "流動性": format_amount(chosen["liquidity_value"]),
        "流動性排名(1/2)": chosen["liquidity_rank"],
        "換算歐洲賠率": format_decimal_odds(price),
        "Polymarket 報價頁": more_markets_url(str(event.get("slug") or "")),
    }
    return {column: row[column] for column in SHEET_COLUMNS}


def is_more_markets_event(event: dict[str, Any]) -> bool:
    return str(event.get("slug") or "").endswith("-more-markets")


def collect_snapshot_rows(
    events: list[dict[str, Any]],
    fetched_at: str,
    now: datetime,
) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    reasons: Counter[str] = Counter()
    sources: Counter[str] = Counter()
    more_markets = 0
    in_window = 0
    skipped_empty = 0
    for event in events:
        if event.get("closed") is True or not is_more_markets_event(event):
            continue
        more_markets += 1
        kickoff = event_kickoff(event)
        if kickoff is None or not kickoff_in_snapshot_window(kickoff, now):
            reasons["outside_window"] += 1
            continue
        in_window += 1
        markets = [m for m in (event.get("markets") or []) if isinstance(m, dict)]
        for market in markets:
            kind = classify_market(market)
            if kind != "ignore":
                reasons[kind] += 1
        chosen = select_match_lines(markets)
        if not chosen:
            skipped_empty += 1
            log(
                f"[SKIP] {event.get('_league') or '?'} | {matchup_label(event)} | "
                "no spread line with real liquidity"
            )
            continue
        parts: list[str] = []
        for item in chosen:
            sources[item["liquidity_source"]] += 1
            parts.append(
                f"{item['label']}#{item['liquidity_rank']} "
                f"liq={format_amount(item['liquidity_value'])} "
                f"source={item['liquidity_source']}"
            )
            rows.append(build_sheet_row(event, item, fetched_at))
        log(
            f"[MATCH] {event.get('_league') or '?'} | {matchup_label(event)} | "
            + "; ".join(parts)
        )
    rows.sort(
        key=lambda row: (
            row["開賽時間(HKT)"],
            row["聯賽"],
            row["對賽組合 (主 vs 客)"],
            row["流動性排名(1/2)"],
        )
    )
    log(
        f"[SELECT] more_markets={more_markets} in_window={in_window} "
        f"rows={len(rows)} empty_matches={skipped_empty} "
        f"by_status={dict(reasons)} liquidity_source={dict(sources)}"
    )
    return rows


def gamma_get(path: str, params: dict[str, Any], retries: int, timeout: int = 45) -> Any:
    url = GAMMA_API_BASE + path
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.get(url, params=params, headers=DEFAULT_HEADERS, timeout=timeout)
            if resp.status_code != 200:
                body = (resp.text or "").strip().replace("\n", " ")
                if len(body) > 300:
                    body = body[:300] + "..."
                raise RuntimeError(f"Polymarket gamma HTTP {resp.status_code}: {redact(body)}")
            return resp.json()
        except Exception as exc:
            last_err = exc
            log(f"[Attempt {attempt}/{retries}] {redact(str(exc))}")
            if attempt < retries:
                time.sleep(2 * attempt)
    raise RuntimeError(
        f"Failed to fetch Polymarket gamma after {retries} attempts: {redact(str(last_err))}"
    )


def fetch_series_events(series_id: str, league: str, retries: int) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    seen: set[str] = set()
    offset = 0
    for page in range(MAX_PAGES):
        batch = gamma_get(
            "/events",
            {
                "series_id": series_id,
                "closed": "false",
                "active": "true",
                "limit": PAGE_LIMIT,
                "offset": offset,
            },
            retries=retries,
        )
        if not isinstance(batch, list):
            raise RuntimeError(f"Polymarket gamma returned a non-list for series {series_id}")
        if not batch:
            break
        for event in batch:
            if not isinstance(event, dict):
                continue
            event_id = str(event.get("id") or "")
            if event_id and event_id in seen:
                continue
            if event_id:
                seen.add(event_id)
            event["_league"] = league
            event["_series_id"] = series_id
            events.append(event)
        log(f"[OK] {league} page={page + 1} batch={len(batch)} total={len(events)}")
        if len(batch) < PAGE_LIMIT:
            break
        if page == MAX_PAGES - 1:
            raise RuntimeError(
                f"Polymarket series {series_id} ({league}) still has events after {MAX_PAGES} pages"
            )
        offset += PAGE_LIMIT
    return events


def fetch_all_events(retries: int, pause: float = 0.25) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for index, (series_id, league) in enumerate(LEAGUES):
        if index and pause > 0:
            time.sleep(pause)
        fetched = fetch_series_events(series_id, league, retries=retries)
        more = sum(1 for event in fetched if is_more_markets_event(event))
        log(f"[OK] {league} series={series_id} events={len(fetched)} more_markets={more}")
        events.extend(fetched)
    return events


def write_csv(rows: list[dict[str, str]], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(SHEET_COLUMNS))
        writer.writeheader()
        writer.writerows(rows)


def sheets_service():
    from google.oauth2 import service_account
    from googleapiclient.discovery import build

    raw = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if not raw:
        raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON is missing")
    try:
        info = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON is not valid JSON") from exc
    creds = service_account.Credentials.from_service_account_info(info, scopes=SHEETS_SCOPES)
    return build("sheets", "v4", credentials=creds, cache_discovery=False)


def normalize_header(values: list[Any]) -> list[str]:
    cells = [str(cell).strip() for cell in values]
    while cells and cells[-1] == "":
        cells.pop()
    return cells


def append_rows_to_sheet(service, rows: list[dict[str, str]]) -> int:
    if SHEETS_SPREADSHEET_ID == HKJC_SPREADSHEET_ID:
        raise RuntimeError("Refusing to write the HKJC odds sheet")
    if SHEETS_TAB in FORBIDDEN_TABS:
        raise RuntimeError(f"Refusing to write tab {SHEETS_TAB!r}")

    try:
        meta = (
            service.spreadsheets()
            .get(
                spreadsheetId=SHEETS_SPREADSHEET_ID,
                fields="spreadsheetId,properties.title,sheets.properties(title)",
            )
            .execute()
        )
    except Exception as exc:
        raise RuntimeError(
            "Polymarket tracker sheet is missing or not writable by the service account. "
            "This job does not share the spreadsheet. "
            f"{redact(str(exc))}"
        ) from exc

    titles = [sheet.get("properties", {}).get("title") for sheet in (meta.get("sheets") or [])]
    if SHEETS_TAB not in titles:
        raise RuntimeError(f"Tab {SHEETS_TAB!r} is missing from the Polymarket tracker")
    for forbidden in FORBIDDEN_TABS:
        if forbidden == SHEETS_TAB:
            raise RuntimeError(f"Refusing to write tab {forbidden!r}")

    tab_range = f"'{SHEETS_TAB}'!A1:N1"
    try:
        existing = (
            service.spreadsheets()
            .values()
            .get(spreadsheetId=SHEETS_SPREADSHEET_ID, range=tab_range)
            .execute()
        )
    except Exception as exc:
        raise RuntimeError(
            f"Failed to read the Polymarket snapshot header: {redact(str(exc))}"
        ) from exc

    first = (existing.get("values") or [[]])[0] if existing.get("values") else []
    header = list(SHEET_COLUMNS)
    payload: list[list[str]] = []
    if not normalize_header(first):
        payload.append(header)
    elif normalize_header(first) != header:
        raise RuntimeError(
            "Polymarket snapshot header does not match the expected spread columns"
        )

    for row in rows:
        payload.append([row.get(column, "") for column in SHEET_COLUMNS])

    if not payload:
        log("[APPEND] sheet reachable; no new rows to append")
        return 0

    try:
        result = (
            service.spreadsheets()
            .values()
            .append(
                spreadsheetId=SHEETS_SPREADSHEET_ID,
                range=f"'{SHEETS_TAB}'!A1",
                valueInputOption="RAW",
                insertDataOption="INSERT_ROWS",
                body={"values": payload},
            )
            .execute()
        )
    except Exception as exc:
        raise RuntimeError(
            "Failed to append rows to the Polymarket snapshot tab. "
            "This job does not share the spreadsheet. "
            f"{redact(str(exc))}"
        ) from exc

    updated = int((result.get("updates") or {}).get("updatedRows") or 0)
    updated_range = (result.get("updates") or {}).get("updatedRange", "")
    log(f"[APPEND] rows={updated} range={updated_range} -> {SHEETS_TAB}")
    return updated


def print_rows(rows: list[dict[str, str]]) -> None:
    for row in rows:
        log("[ROW] " + " | ".join(f"{column}={row[column]}" for column in SHEET_COLUMNS))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Fetch Polymarket soccer spread quotes (read-only) and append "
            "the top one or two lines per match to the tracker sheet."
        )
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch and print the selected rows. Do not write a CSV or the Sheet.",
    )
    parser.add_argument(
        "--skip-upload",
        action="store_true",
        help="Write local CSVs only; do not append to the Sheet.",
    )
    parser.add_argument(
        "--out-dir",
        default="./polymarket_spreads_output",
        help="Directory for the local CSV (default: ./polymarket_spreads_output).",
    )
    parser.add_argument("--retries", type=int, default=3, help="Retries per gamma request.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    now = datetime.now(HKT)
    fetched_at = format_hkt(now)
    try:
        events = fetch_all_events(retries=args.retries)
        rows = collect_snapshot_rows(events, fetched_at, now)
    except Exception as exc:
        log(f"[ABORT] {redact(str(exc))}")
        return 1

    log(f"[{fetched_at}] selected {len(rows)} spread rows from {len(events)} events")

    if args.dry_run:
        print_rows(rows)
        log(f"[DRY-RUN] rows={len(rows)} sheet write skipped")
        return 0

    out_dir = Path(args.out_dir)
    stamp = now.strftime("%Y%m%d_%H%M")
    archive_path = out_dir / f"polymarket_spreads_{stamp}.csv"
    latest_path = out_dir / "polymarket_spreads_latest.csv"
    try:
        write_csv(rows, archive_path)
        write_csv(rows, latest_path)
    except Exception as exc:
        log(f"[ABORT] Failed to write CSVs: {redact(str(exc))}")
        return 2

    if args.skip_upload:
        log("[SKIP] Sheet append skipped")
        return 0

    if not rows:
        log("[SYNC SUCCESS] no spread rows; Sheet append skipped")
        return 0

    try:
        service = sheets_service()
        appended = append_rows_to_sheet(service, rows)
    except Exception as exc:
        log(f"[ABORT] {redact(str(exc))}")
        return 2

    log(f"[SYNC SUCCESS] {fetched_at} events={len(events)} rows={len(rows)} appended={appended}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
