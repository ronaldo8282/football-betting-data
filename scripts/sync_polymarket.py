#!/usr/bin/env python3
"""Sync web/polymarket.json from the Polymarket betting log.

Reads tab 投注追蹤記錄 (Betting Log) on spreadsheet
1ltKtdutd5CQa6rOISUM7ogYFAKM9TFewG--NyQsE-gA. The HKJC tracker is not
read. Tab 盤口快照 (Odds Snapshots) is not read: those rows are
append-only odds history, not recommendations.

Watch-only rows stay in the Sheet. A row is omitted when its status is
觀望不計 or its 推薦方向 starts with 觀望.

Column U (Polymarket 報價頁) is copied when it is an https URL on
polymarket.com or polymarket.us. Other values are dropped. This script
does not invent an event slug.

Display text uses the same rewrite as scripts/sync_predictions.py.
SofaScore is kept. 馬會 is removed.

Usage in GitHub Actions: python scripts/sync_polymarket.py
Local test only: --log-json reads a gws-style export ({"values": [...]})
instead of calling the Sheets API.
"""
from __future__ import annotations

import argparse
import json
import os
import re
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlparse

import sync_predictions as hkjc

SPREADSHEET_ID = "1ltKtdutd5CQa6rOISUM7ogYFAKM9TFewG--NyQsE-gA"
# HKJC tracker. Never pass this id to the Sheets API from this script.
HKJC_SPREADSHEET_ID = "1AZ97sWjCTJcFssnRZVnFC8xHOwns7MXs0GfzNoOaz94"
LOG_RANGE = "'投注追蹤記錄 (Betting Log)'!A1:Z"
SHEETS_SCOPES = ("https://www.googleapis.com/auth/spreadsheets.readonly",)

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_PATH = REPO_ROOT / "web" / "polymarket.json"

QUOTE_HOSTS = {
    "polymarket.com": "polymarket.com",
    "www.polymarket.com": "polymarket.com",
    "polymarket.us": "polymarket.us",
    "www.polymarket.us": "polymarket.us",
}
EVENT_SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,180}$")
STAR_LABEL = re.compile(r"^(\d+(?:\.\d+)?)[★星]$")
PHRASE = "根據預測模型"
# Home/away split such as 1.78/0.75 stays one value. The following comma is
# kept, so 「總λ=2.45，3.5細」 does not become 「2.453.5細」.
LAMBDA_EXPR = re.compile(
    r"總?\s*λ\s*=\s*"
    r"(?:"
    r"\(([^)]+)\)"
    r"|"
    r"([0-9]+(?:\.[0-9]+)?(?:\s*/\s*[0-9]+(?:\.[0-9]+)?)?)"
    r")"
)
BARE_LAMBDA = re.compile(r"總?\s*λ")
REPEAT_PHRASE = re.compile(rf"(?:{PHRASE}){{2,}}")
TAG_THEN_PHRASE = re.compile(rf"【{PHRASE}】\s*{PHRASE}")
# Longer method names first, so 70/30泊松 becomes the phrase once.
POLY_DISPLAY_RULES = (
    ("Elo勝率", "勝率模型"),
    ("ClubElo", "球會評分"),
    ("Club Elo", "球會評分"),
    ("Elo 1X2", "勝率模型"),
    ("Elo1X2", "勝率模型"),
    ("Elo", "勝率模型"),
    ("1X2", ""),
    ("馬會", ""),
    ("70/30泊松模型", PHRASE),
    ("100/0泊松模型", PHRASE),
    ("70/30泊松", PHRASE),
    ("100/0泊松", PHRASE),
    ("泊松算出", PHRASE + "算出"),
    ("Poisson", PHRASE),
    ("poisson", PHRASE),
    ("泊松", PHRASE),
    ("根據模型", PHRASE),
    ("70/30", PHRASE),
    ("100/0", PHRASE),
    ("HxG", "主場預期入球"),
    ("xG", "預期入球"),
    ("EV", "期望值"),
    ("ATS", "讓球往績"),
)

HEADER_NAMES = (
    "日期",
    "開賽時間(HKT)",
    "聯賽/組別",
    "對賽組合 (主 vs 客)",
    "推薦方向",
    "盤口",
    "參考賠率 (歐洲賠率)",
    "盤口隱含勝率",
    "綜合評估勝率",
    "信心評級",
    "建議注碼(單位)",
    "賽果比分",
    "盤路結果 (贏/輸/取消50-50)",
    "淨盈虧(單位)",
    "狀態",
    "核心依據備註",
    "更新時間 (HKT)",
    "AI 模型",
    "賽果結算備註",
    "Polymarket 報價頁",
)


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
    creds = service_account.Credentials.from_service_account_info(
        info, scopes=SHEETS_SCOPES)
    return build("sheets", "v4", credentials=creds, cache_discovery=False)


def fetch_values(service) -> list[list[str]]:
    if SPREADSHEET_ID == HKJC_SPREADSHEET_ID:
        raise RuntimeError("Polymarket sync must not read the HKJC tracker")
    try:
        result = (service.spreadsheets().values()
                  .get(spreadsheetId=SPREADSHEET_ID, range=LOG_RANGE)
                  .execute())
    except Exception as exc:
        raise RuntimeError(
            f"Failed to read {LOG_RANGE}: {hkjc.redact(str(exc))}") from exc
    return result.get("values", [])


def canonical_quote_url(raw: str) -> str:
    """Return a stored Polymarket quote URL, or "" when it is not one.

    Event pages on polymarket.com stay on /event/<slug>, so a stored
    more-markets URL is unchanged. polymarket.us links stay on that host.
    Anything else is dropped instead of being rewritten into a new slug.
    """
    text = str(raw or "").strip()
    if not text:
        return ""
    parsed = urlparse(text)
    if parsed.scheme != "https" or parsed.username or parsed.password:
        return ""
    host = (parsed.hostname or "").lower()
    apex = QUOTE_HOSTS.get(host)
    if not apex:
        return ""
    parts = [part for part in parsed.path.split("/") if part]
    if not parts:
        return ""
    if apex == "polymarket.com" and len(parts) == 2 and parts[0] == "event":
        if not EVENT_SLUG.fullmatch(parts[1]):
            return ""
        return "https://polymarket.com/event/" + parts[1]
    return "https://" + apex + "/" + "/".join(parts)


def display_reasoning(text: str, row_id: int):
    """Plain wording for the Polymarket page.

    Same bans as the HKJC feed: method names become ordinary words, 馬會 is
    removed, SofaScore is left as written. A method mentioned once stays one
    「根據預測模型」, and a lambda keeps the comma before the next number.
    """
    changes = []
    out = text or ""
    tag = hkjc.LEADING_TAG.match(out)
    if tag and PHRASE not in tag.group(0):
        out = f"【{PHRASE}】" + out[tag.end():]
        changes.append(f"leading tag {tag.group(0)!r} -> 【{PHRASE}】")

    def _lambda_repl(match):
        value = match.group(1) or match.group(2)
        return f"預期入球總數={value}"

    rewritten = LAMBDA_EXPR.sub(_lambda_repl, out)
    if rewritten != out:
        changes.append("λ=... -> 預期入球總數=... (comma kept)")
        out = rewritten
    if "λ" in out:
        out = BARE_LAMBDA.sub("預期入球總數", out)
        changes.append("λ -> 預期入球總數")
    for old, new in POLY_DISPLAY_RULES:
        if old in out:
            out = out.replace(old, new)
            changes.append(f"{old!r} -> {new!r}")
    bare = hkjc.BARE_MODEL.sub(PHRASE, out)
    if bare != out:
        changes.append("bare 模型 -> 根據預測模型")
        out = bare
    collapsed = REPEAT_PHRASE.sub(PHRASE, out)
    collapsed = TAG_THEN_PHRASE.sub(f"【{PHRASE}】", collapsed)
    if collapsed != out:
        changes.append("collapsed repeated 根據預測模型")
        out = collapsed
    out = re.sub(r"\s{2,}", " ", out).strip()
    hkjc.check_display(out, row_id)
    return out, changes


def is_watch(status: str, pick: str) -> bool:
    if status == "觀望不計":
        return True
    return pick.startswith("觀望")


def confidence_stars(label: str):
    match = STAR_LABEL.fullmatch(label)
    if not match:
        return None
    value = float(match.group(1))
    if value.is_integer():
        return int(value)
    return value


def market_of(pick: str, handicap: str) -> str:
    blob = f"{pick} {handicap}"
    if any(token in blob for token in ("細", "大", "Over", "Under", "over", "under")):
        return "over_under"
    return "asian_handicap"


def split_fixture(fixture: str) -> tuple[str, str]:
    home, sep, away = fixture.partition(" vs ")
    if not sep:
        return fixture, ""
    return home.strip(), away.strip()


def header_index(header: list[str]) -> dict[str, int]:
    found = {name.strip(): i for i, name in enumerate(header)}
    missing = [name for name in HEADER_NAMES if name not in found]
    if missing:
        raise RuntimeError("Betting log is missing columns: " + ", ".join(missing))
    return found


def cell(row: list[str], idx: dict[str, int], name: str) -> str:
    pos = idx[name]
    if pos >= len(row):
        return ""
    return str(row[pos]).strip()


def build_data(log: list[list[str]]) -> OrderedDict:
    if not log:
        raise RuntimeError("Betting log is empty")
    idx = header_index([str(name).strip() for name in log[0]])
    bets = []
    display_log = []
    excluded = 0
    latest_row_ts = None

    for sheet_row, row in enumerate(log[1:], start=2):
        padded = [str(value) for value in row]
        if not any(value.strip() for value in padded):
            continue
        status = cell(padded, idx, "狀態")
        pick = cell(padded, idx, "推薦方向")
        if is_watch(status, pick):
            excluded += 1
            continue
        date = cell(padded, idx, "日期")
        fixture = cell(padded, idx, "對賽組合 (主 vs 客)")
        home, away = split_fixture(fixture)
        league = cell(padded, idx, "聯賽/組別")
        handicap = cell(padded, idx, "盤口")
        reasoning = cell(padded, idx, "核心依據備註")
        updated_at = cell(padded, idx, "更新時間 (HKT)")
        score = cell(padded, idx, "賽果比分")
        result = cell(padded, idx, "盤路結果 (贏/輸/取消50-50)")
        settlement = cell(padded, idx, "賽果結算備註")
        model = cell(padded, idx, "AI 模型")
        quote = canonical_quote_url(cell(padded, idx, "Polymarket 報價頁"))
        row_ts = hkjc.parse_hkt(updated_at)
        if row_ts and (latest_row_ts is None or row_ts > latest_row_ts):
            latest_row_ts = row_ts
        disp, changes = display_reasoning(reasoning, f"{date}-{sheet_row:02d}")
        if changes:
            display_log.append({
                "id": f"{date}-{sheet_row:02d}",
                "fixture": fixture,
                "changes": changes,
            })
        is_settled = status == "已結算"
        bets.append(OrderedDict([
            ("id", f"{date}-{sheet_row:02d}"),
            ("sheet_row", sheet_row),
            ("date", date),
            ("kickoff_hkt", hkjc.norm_time(cell(padded, idx, "開賽時間(HKT)") or "0:00")),
            ("league", league),
            ("league_group", hkjc_league_group(league)),
            ("home", home),
            ("away", away),
            ("fixture", fixture),
            ("pick", pick),
            ("market", market_of(pick, handicap)),
            ("handicap", handicap),
            ("handicap_raw", handicap),
            ("odds", hkjc.num(cell(padded, idx, "參考賠率 (歐洲賠率)")) or 0),
            ("implied_probability_pct", hkjc.pct(cell(padded, idx, "盤口隱含勝率"))),
            ("assessed_probability_pct", hkjc.pct(cell(padded, idx, "綜合評估勝率"))),
            ("confidence", cell(padded, idx, "信心評級")),
            ("confidence_stars", confidence_stars(cell(padded, idx, "信心評級"))),
            ("stake_units", hkjc.num(cell(padded, idx, "建議注碼(單位)")) or 0),
            ("score", None if score in ("", "-") else score),
            ("result", None if result in ("", "-") else result),
            ("profit_units", hkjc.num(cell(padded, idx, "淨盈虧(單位)")) if is_settled else None),
            ("status", "settled" if is_settled else "pending"),
            ("reasoning", reasoning),
            ("reasoning_display", disp),
            ("settlement_note", settlement or None),
            ("updated_at", updated_at or None),
            ("model", model or None),
            ("polymarket_url", quote),
        ]))

    stats = hkjc.compute_stats(bets)
    months = []
    for month in sorted({bet["date"][:7] for bet in bets if bet["date"]}):
        month_bets = [bet for bet in bets if bet["date"][:7] == month]
        months.append(OrderedDict([
            ("month", month),
            ("stats", hkjc.compute_stats(month_bets)),
            ("bets", month_bets),
        ]))
    dates = sorted({bet["date"] for bet in bets if bet["date"]})
    hkjc.log(f"[FILTER] shown={len(bets)} omitted_watch={excluded}")
    notes = [
        "Recommendations are copied from Polymarket tracker tab "
        "投注追蹤記錄 (Betting Log). Tab 盤口快照 (Odds Snapshots) is "
        "append-only spread history and is not part of this file. The HKJC "
        "tracker is not read.",
        "Rows with status 觀望不計, or whose 推薦方向 starts with 觀望, "
        "stay in the Sheet only and are omitted from this file.",
        "reasoning_display uses the Polymarket wording pass in "
        "scripts/sync_polymarket.py. Method names become ordinary words, "
        "馬會 is removed, and SofaScore is kept. The phrase 根據預測模型 is "
        "not repeated, and a lambda keeps the comma before the next number.",
        "polymarket_url is column Polymarket 報價頁 when that cell is an "
        "https polymarket.com or polymarket.us URL. A stored more-markets "
        "event URL is kept. A stored league listing page is also kept. "
        "This file does not invent a match quote URL.",
    ]
    return OrderedDict([
        ("schema_version", 1),
        ("title", "Polymarket"),
        ("source", "Google Sheets tracker: Polymarket 足球推介追蹤資料庫 (Polymarket Betting Tracker)"),
        ("source_spreadsheet_id", SPREADSHEET_ID),
        ("last_updated", hkjc.fmt_hkt(latest_row_ts) if latest_row_ts else None),
        ("date_range", f"{dates[0]} to {dates[-1]}" if dates else None),
        ("month", dates[-1][:7] if dates else None),
        ("months", months),
        ("stats", stats),
        ("bets", bets),
        ("data_quality_notes", notes),
        ("display_sanitisation_log", display_log),
        ("feed", OrderedDict([
            ("wired", True),
            ("storage", "投注追蹤記錄 (Betting Log) on the Polymarket tracker. "
                        "觀望 rows are omitted. 盤口快照 is not shown on the page."),
            ("page", "web/polymarket.html reads only this file."),
        ])),
    ])


def hkjc_league_group(league: str) -> str:
    group = re.sub(r"\s+第\d+輪.*$", "", league)
    return re.sub(r"\s+[A-Z]\d+組$", "", group)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sync web/polymarket.json from the Polymarket betting log.")
    parser.add_argument("--log-json", default=None,
                        help="Local test only: JSON export of the betting log.")
    parser.add_argument("--out", default=str(OUT_PATH),
                        help="Output path (default: web/polymarket.json).")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        if args.log_json:
            hkjc.log("[TEST] reading local JSON export, no Sheets API call")
            log_values = hkjc.load_json_export(args.log_json)
        else:
            service = sheets_service()
            log_values = fetch_values(service)
        hkjc.log(f"[READ] polymarket betting log rows={max(len(log_values) - 1, 0)}")
        data = build_data(log_values)
    except Exception as exc:
        hkjc.log(f"[ABORT] {hkjc.redact(str(exc))}")
        return 2

    new_bytes = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    out_path = Path(args.out)
    if out_path.is_file() and out_path.read_bytes() == new_bytes:
        hkjc.log(f"[UNCHANGED] {out_path} already up to date "
                 f"(bets={data['stats']['total_bets']} "
                 f"settled={data['stats']['settled']} "
                 f"net={data['stats']['net_profit_units']})")
        return 0
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(new_bytes)
    hkjc.log(f"[CHANGED] wrote {out_path} "
             f"(bets={data['stats']['total_bets']} "
             f"settled={data['stats']['settled']} "
             f"pending={data['stats']['pending']} "
             f"wins={data['stats']['wins']} "
             f"net={data['stats']['net_profit_units']} "
             f"hit_rate={data['stats']['hit_rate_pct']}% "
             f"last_updated={data['last_updated']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
