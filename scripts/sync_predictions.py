#!/usr/bin/env python3
"""Sync web/predictions.json from the Google Sheets betting tracker.

Reads the Betting Log + Performance Summary from spreadsheet
1AZ97sWjCTJcFssnRZVnFC8xHOwns7MXs0GfzNoOaz94 using the service account in
GOOGLE_SERVICE_ACCOUNT_JSON, rebuilds web/predictions.json with the same
schema v1 and display-sanitisation rules as generate_predictions.py, and
only writes the file when its content actually changed.

Display rules (mandatory, per Daniel):
  - Frontend uses reasoning_display only, never raw reasoning.
  - Every method/tool reference in display text becomes the exact phrase
    "根據預測模型" — no 泊松/Poisson/xG/HxG/EV/ATS/λ/70/30 terms remain.
  - "ClubElo" / "Club Elo" becomes "球會評分"; "Elo勝率", "Elo 1X2", and leftover "Elo" become "勝率模型" (the "1X2" market code is dropped).
  - "馬會" is removed from reasoning_display; raw value stays in `reasoning`.
  - Watch-only / No Bet rows are excluded from `bets`.
  - Hull vs Brighton: sheet handicap cell "0.6666666667" is not a valid
    handicap; display handicap is "+1.25" per the row's own reasoning,
    raw value kept in handicap_raw.
  - last_updated = the later of the Performance Summary header timestamp
    and the latest row updated_at (the summary timestamp goes stale when
    a row is edited after it, e.g. a Starting XI re-check).
  - date_range / month are derived from the bet dates, not hardcoded.
  - `months` maps every month present in the tracker to its own bets +
    per-month stats (month navigation, option A, 2026-11-29); top-level
    `stats` / `bets` stay all-time so older frontends keep working.

Usage in GitHub Actions: python scripts/sync_predictions.py
Local test only: --log-json/--perf-json read gws CLI exports
({"values": [...]}) instead of calling the Sheets API.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

SPREADSHEET_ID = "1AZ97sWjCTJcFssnRZVnFC8xHOwns7MXs0GfzNoOaz94"
LOG_RANGE = "'投注追蹤記錄 (Betting Log)'!A1:S"
PERF_RANGE = "'策略績效總覽 (Performance Summary)'!A1:F40"
SHEETS_SCOPES = ("https://www.googleapis.com/auth/spreadsheets.readonly",)

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_PATH = REPO_ROOT / "web" / "predictions.json"

SECRET_NEEDLES = ("access_token", "refresh_token", "client_secret",
                  "private_key", "Authorization", "GOOGLE_SERVICE_ACCOUNT_JSON")


def log(msg: str) -> None:
    print(msg, flush=True)


def redact(err: str) -> str:
    lower = err.lower()
    if any(needle.lower() in lower for needle in SECRET_NEEDLES):
        return "[redacted error]"
    return err


# ---------------------------------------------------------------- Sheets fetch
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


def fetch_values(service, range_: str) -> list[list[str]]:
    try:
        result = (service.spreadsheets().values()
                  .get(spreadsheetId=SPREADSHEET_ID, range=range_)
                  .execute())
    except Exception as exc:
        raise RuntimeError(f"Failed to read {range_}: {redact(str(exc))}") from exc
    return result.get("values", [])


def load_json_export(path: str) -> list[list[str]]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)["values"]


# ---------------------------------------------------------------- helpers
def num(x):
    if x in ("", "-", None):
        return None
    try:
        return float(x)
    except (ValueError, TypeError):
        return None


def pct(x):
    if x in ("", "-", None):
        return None
    return float(str(x).replace("%", ""))


def norm_time(t):
    parts = str(t).split(":")
    return f"{int(parts[0]):02d}:{int(parts[1]):02d}"


def parse_hkt(text: str):
    """'2026-11-22 07:45 HKT' -> datetime, or None."""
    if not text:
        return None
    m = re.search(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2})", str(text))
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def fmt_hkt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M HKT")


# ------------------------------------------------------- display sanitisation
DISPLAY_RULES = [
    ("Elo勝率", "勝率模型"),
    ("ClubElo", "球會評分"),
    ("Club Elo", "球會評分"),
    ("Elo 1X2", "勝率模型"),
    ("Elo1X2", "勝率模型"),
    ("Elo", "勝率模型"),
    ("1X2", ""),  # drop leftover 1X2 market code, e.g. "Elo隱含1X2" -> "勝率模型隱含"
    ("馬會", ""),
    ("【Football-Data實盤回測】", "【根據預測模型】"),
    ("70/30泊松模型", "根據預測模型"),
    ("100/0泊松", "根據預測模型"),
    ("泊松算出", "根據預測模型算出"),
    ("泊松", "根據預測模型"),
    ("根據模型", "根據預測模型"),
    ("70/30", "根據預測模型"),
    ("100/0", "根據預測模型"),
    ("HxG", "主場預期入球"),
    ("xG", "預期入球"),
    ("EV", "期望值"),
    ("ATS", "讓球往績"),
    ("SofaScore", "根據預測模型"),
]
LEADING_TAG = re.compile(r"^【[^】]*】")
LAMBDA = re.compile(r"λ\s*=\s*(?:\(([^)]+)\)|([0-9]+(?:\.[0-9]+)?))，?")
BARE_MODEL = re.compile(r"(?<!根據預測)(?<!勝率)模型")


def display_reasoning(text, row_id):
    changes = []
    out = text
    m = LEADING_TAG.match(out)
    if m and "根據預測模型" not in m.group(0):
        out = "【根據預測模型】" + out[m.end():]
        changes.append(f"leading tag {m.group(0)!r} -> 【根據預測模型】")
    def _lambda_repl(m):
        val = m.group(1) or m.group(2)
        return f"預期入球總數={val}"
    out2 = LAMBDA.sub(_lambda_repl, out)
    if out2 != out:
        changes.append("λ=... -> 預期入球總數=...")
        out = out2
    if "λ" in out:
        out = out.replace("λ", "預期入球總數")
        changes.append("λ -> 預期入球總數")
    for old, new in DISPLAY_RULES:
        if old in out:
            out = out.replace(old, new)
            changes.append(f"{old!r} -> {new!r}")
    out2 = BARE_MODEL.sub("根據預測模型", out)
    if out2 != out:
        changes.append("bare 模型 -> 根據預測模型")
        out = out2
    out = re.sub(r"\s{2,}", " ", out).strip()
    return out, changes


BANNED_DISPLAY = ["泊松", "Poisson", "poisson", "HxG", "xG", "λ", "70/30",
                  "100/0", "馬會", "Opta", "Understat", "FBref", "SofaScore",
                  "Pinnacle", "Gemini", "ClubElo", "Club Elo", "Elo勝率", "Elo",
                  "1X2"]


def check_display(disp, row_id):
    for term in BANNED_DISPLAY:
        assert term not in disp, f"{row_id}: banned term {term!r} in display text"
    assert re.search(r"\bEV\b", disp) is None, f"{row_id}: banned term 'EV'"
    assert re.search(r"\bATS\b", disp) is None, f"{row_id}: banned term 'ATS'"
    cleaned = disp.replace("根據預測模型", "").replace("勝率模型", "")
    assert "模型" not in cleaned, \
        f"{row_id}: bare 模型 outside 根據預測模型 / 勝率模型"
    assert "根據模型" not in cleaned, \
        f"{row_id}: old phrase 根據模型 survives"


# ------------------------------------------------------------ stats (shared)
def compute_stats(bs):
    """Aggregate stats for a list of bets (all-time or one month).

    Same shape as the top-level `stats` block, so the frontend can show
    per-month stats from the `months` map without recomputing.
    """
    settled = [b for b in bs if b["status"] == "settled"]
    pending = [b for b in bs if b["status"] == "pending"]
    wins = [b for b in settled if b["result"] in ("贏", "贏半")]
    losses = [b for b in settled if b["result"] in ("輸", "輸半")]
    total_stake = round(sum(b["stake_units"] for b in bs), 4)
    settled_stake = round(sum(b["stake_units"] for b in settled), 4)
    pending_stake = round(sum(b["stake_units"] for b in pending), 4)
    net = round(sum(b["profit_units"] for b in settled), 4)

    def by_conf(stars):
        sbs = [b for b in bs if b["confidence_stars"] == stars]
        st = [b for b in sbs if b["status"] == "settled"]
        w = [b for b in st if b["result"] in ("贏", "贏半")]
        ss = round(sum(b["stake_units"] for b in st), 4)
        pf = round(sum(b["profit_units"] for b in st), 4)
        return {"bets": len(sbs), "settled": len(st), "wins": len(w),
                "hit_rate_pct": round(100 * len(w) / len(st), 2) if st else None,
                "stake_units": round(sum(b["stake_units"] for b in sbs), 4),
                "settled_stake_units": ss, "net_profit_units": pf,
                "roi_settled_pct": round(100 * pf / ss, 2) if ss else None}

    def by_league():
        out = {}
        for b in bs:
            d = out.setdefault(b["league_group"], {"bets": 0, "settled": 0, "wins": 0,
                                             "stake_units": 0.0, "net_profit_units": 0.0})
            d["bets"] += 1
            d["stake_units"] = round(d["stake_units"] + b["stake_units"], 4)
            if b["status"] == "settled":
                d["settled"] += 1
                d["net_profit_units"] = round(d["net_profit_units"] + b["profit_units"], 4)
                if b["result"] in ("贏", "贏半"):
                    d["wins"] += 1
        return out

    daily, cum = [], 0.0
    for date in sorted({b["date"] for b in bs}):
        day = [b for b in bs if b["date"] == date]
        dp = round(sum(b["profit_units"] or 0 for b in day if b["status"] == "settled"), 4)
        cum = round(cum + dp, 4)
        daily.append({"date": date, "bets": len(day),
                      "settled": sum(1 for b in day if b["status"] == "settled"),
                      "stake_units": round(sum(b["stake_units"] for b in day), 4),
                      "net_profit_units": dp, "cumulative_profit_units": cum})

    return OrderedDict([
        ("total_bets", len(bs)),
        ("settled", len(settled)),
        ("pending", len(pending)),
        ("wins", len(wins)),
        ("pushes", sum(1 for b in settled if b["result"] == "走")),
        ("losses", len(losses)),
        ("hit_rate_pct", round(100 * len(wins) / len(settled), 2) if settled else None),
        ("total_stake_units", total_stake),
        ("settled_stake_units", settled_stake),
        ("pending_stake_units", pending_stake),
        ("net_profit_units", net),
        ("roi_all_pct", round(100 * net / total_stake, 2) if total_stake else None),
        ("roi_settled_pct", round(100 * net / settled_stake, 2) if settled_stake else None),
        ("by_confidence", {"4_star": by_conf(4), "3_star": by_conf(3)}),
        ("by_league", by_league()),
        ("daily", daily),
    ])


# ------------------------------------------------------------------- build
def build_data(log, perf):
    hdr = log[0]
    assert hdr[18] == "賽果結算備註", f"unexpected header col S: {hdr[18]!r}"

    # Performance Summary header timestamp, e.g.
    # "資料最後更新：2026-11-22 07:45 HKT ｜ 統計範圍：..."
    summary_ts = None
    for row in perf:
        for cell in row:
            if "資料最後更新" in str(cell):
                summary_ts = parse_hkt(cell)
                break
        if summary_ts:
            break

    bets, excluded, display_log = [], [], []
    latest_row_ts = None
    hull_note = False
    settled_with_note = 0
    settled_total = 0

    for i, row in enumerate(log[1:], start=2):
        r = row + [""] * (len(hdr) - len(row))
        (date, kickoff, league, fixture, pick, handicap_raw, odds, impl,
         assessed, confidence, stake, score, result, pl, status,
         reasoning, updated_at, model, settlement) = r
        home, away = [s.strip() for s in fixture.split(" vs ")]
        league_group = re.sub(r"\s+第\d+輪.*$", "", league)
        league_group = re.sub(r"\s+[A-Z]\d+組$", "", league_group)
        if status == "觀望不計" or pick.startswith("觀望"):
            excluded.append({"date": date, "fixture": fixture, "league": league,
                             "sheet_row": i, "status": status})
            continue
        row_ts = parse_hkt(updated_at)
        if row_ts and (latest_row_ts is None or row_ts > latest_row_ts):
            latest_row_ts = row_ts
        market = "over_under" if pick.startswith("細") else "asian_handicap"
        handicap = handicap_raw
        if handicap_raw == "0.6666666667":
            handicap = "+1.25"  # per the row's own reasoning text
            hull_note = True
        disp, changes = display_reasoning(reasoning, i)
        check_display(disp, f"{date}-{i:02d}")
        if changes:
            display_log.append({"id": f"{date}-{i:02d}", "fixture": fixture,
                                "changes": changes})
        is_settled = status == "已結算"
        if is_settled:
            settled_total += 1
            if settlement:
                settled_with_note += 1
        bets.append(OrderedDict([
            ("id", f"{date}-{i:02d}"),
            ("sheet_row", i),
            ("date", date),
            ("kickoff_hkt", norm_time(kickoff)),
            ("league", league),
            ("league_group", league_group),
            ("home", home),
            ("away", away),
            ("fixture", fixture),
            ("pick", pick),
            ("market", market),
            ("handicap", handicap),
            ("handicap_raw", handicap_raw),
            ("odds", num(odds)),
            ("implied_probability_pct", pct(impl)),
            ("assessed_probability_pct", pct(assessed)),
            ("confidence", confidence),
            ("confidence_stars", 4 if confidence == "4星" else 3 if confidence == "3星" else None),
            ("stake_units", num(stake)),
            ("score", None if score == "-" else score),
            ("result", None if result == "-" else result),
            ("profit_units", None if not is_settled else num(pl)),
            ("status", "settled" if is_settled else "pending"),
            ("reasoning", reasoning),
            ("reasoning_display", disp),
            ("settlement_note", settlement if settlement else None),
            ("updated_at", None if updated_at == "-" else updated_at),
            ("model", None if model == "-" else model),
        ]))

    # All-time stats + per-month map (month navigation, option A, 2026-11-29):
    # `months` keeps every month present in the tracker, each with its own
    # bets + per-month stats, so the frontend can switch months without
    # dropping older data. Top-level `stats`/`bets` stay all-time.
    stats = compute_stats(bets)
    months = []
    for m in sorted({b["date"][:7] for b in bets}):
        mb = [b for b in bets if b["date"][:7] == m]
        months.append(OrderedDict([
            ("month", m),
            ("stats", compute_stats(mb)),
            ("bets", mb),
        ]))

    dates = sorted({b["date"] for b in bets})
    last_updated_dt = max(
        [d for d in (summary_ts, latest_row_ts) if d is not None],
        default=None)
    notes = [
        "Settled rows' `reasoning` is mostly a post-match summary, not the "
        "original pre-match reason: the tracker overwrote it at settlement "
        "before column S 賽果結算備註 was added (2026-11-22). "
        f"{settled_with_note} of {settled_total} settled rows now carry a "
        "settlement note in column S; the pre-match reasoning in column P "
        "is never overwritten.",
        "reasoning_display is derived from reasoning by the documented rules "
        "in scripts/sync_predictions.py (every method/tool reference -> the "
        "exact phrase '根據預測模型', no 泊松/Poisson/xG/HxG/EV/ATS/λ/70/30 "
        "terms; '馬會' removed; ClubElo/Club Elo -> 球會評分; Elo勝率, Elo 1X2, "
        "and leftover Elo -> 勝率模型, with the 1X2 market code dropped). "
        "reasoning keeps the tracker verbatim.",
    ]
    if hull_note:
        notes.append(
            "Hull vs Brighton (sheet row 18): sheet handicap cell is "
            "'0.6666666667', not a valid handicap. Display handicap is "
            "'+1.25' per the row's own reasoning; the raw sheet value is "
            "kept in handicap_raw.")

    return OrderedDict([
        ("schema_version", 1),
        ("title", "Match Prediction"),
        ("source", "Google Sheets tracker: 足球投注追蹤資料庫 (Football Betting Tracker)"),
        ("source_spreadsheet_id", SPREADSHEET_ID),
        ("last_updated", fmt_hkt(last_updated_dt) if last_updated_dt else None),
        ("date_range", f"{dates[0]} to {dates[-1]}" if dates else None),
        ("month", dates[-1][:7] if dates else None),
        ("months", months),
        ("stats", stats),
        ("bets", bets),
        ("excluded_watch_only", excluded),
        ("data_quality_notes", notes),
        ("display_sanitisation_log", display_log),
    ])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sync web/predictions.json from the betting tracker Sheet.")
    parser.add_argument("--log-json", default=None,
                        help="Local test only: gws CLI export of the Betting Log.")
    parser.add_argument("--perf-json", default=None,
                        help="Local test only: gws CLI export of the Performance Summary.")
    parser.add_argument("--out", default=str(OUT_PATH),
                        help="Output path (default: web/predictions.json).")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        if args.log_json and args.perf_json:
            log("[TEST] reading local JSON exports, no Sheets API call")
            log_values = load_json_export(args.log_json)
            perf_values = load_json_export(args.perf_json)
        else:
            service = sheets_service()
            log_values = fetch_values(service, LOG_RANGE)
            perf_values = fetch_values(service, PERF_RANGE)
        log(f"[READ] betting log rows={len(log_values) - 1} "
            f"perf rows={len(perf_values)}")
        data = build_data(log_values, perf_values)
    except Exception as exc:
        log(f"[ABORT] {redact(str(exc))}")
        return 2

    new_bytes = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    out_path = Path(args.out)
    if out_path.is_file() and out_path.read_bytes() == new_bytes:
        log(f"[UNCHANGED] {out_path} already up to date "
            f"(bets={data['stats']['total_bets']} "
            f"settled={data['stats']['settled']} "
            f"net={data['stats']['net_profit_units']})")
        return 0
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(new_bytes)
    log(f"[CHANGED] wrote {out_path} "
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


