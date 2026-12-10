#!/usr/bin/env python3
"""Download domestic-league historical CSVs and keep Drive and the GitHub mirror in sync.

Source downloads that fail are retried twice at the end of the same run. If the
source is still unavailable, the previous Drive or GitHub copy is kept and the
run exits non-zero so the workflow shows the source was not refreshed.
"""
from __future__ import annotations

import csv
import json
import os
import time
import urllib.request
from datetime import datetime, timezone, timedelta
from io import BytesIO
from pathlib import Path
from typing import NamedTuple

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload, MediaIoBaseUpload

HKT = timezone(timedelta(hours=8))

LEAGUES = {
    "E0": ("EPL_Historical", "1_8Wp-cSKk94XqMVlZ9hyErpqp_t_LI5j"),
    "E1": ("Championship_Historical", "14wJvb05LP5M6fmnC7lLQTh6Y0I6A1gI_"),
    "SP1": ("LaLiga_Historical", "18qpMS-tTK8JqroM65O-YrXACRU5C-25d"),
    "D1": ("Bundesliga_Historical", "1memcLnuRCk5Kb94ogVv1ZKsHbgBgC_Wn"),
    "I1": ("SerieA_Historical", "1VzNs3MS3NpeUp_6N642HIsKd4liUKMBT"),
    "F1": ("Ligue1_Historical", "1d20NWby-PcpW-Nga5wwanOYc9dMgULW8"),
}
SEASONS = ("2627", "2526", "2425")
REQUIRED_COLS = (
    "Date",
    "HomeTeam",
    "AwayTeam",
    "FTHG",
    "FTAG",
    "FTR",
    "AHh",
    "AHCh",
    "B365AHH",
    "B365AHA",
)
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "text/csv,text/plain,*/*",
    "Referer": "https://www.football-data.co.uk/englandm.php",
}
DRIVE_SCOPES = ("https://www.googleapis.com/auth/drive",)
SECRET_NEEDLES = (
    "access_token",
    "refresh_token",
    "client_secret",
    "private_key",
    "Authorization",
    "GOOGLE_SERVICE_ACCOUNT_JSON",
)
REPO_ROOT = Path(__file__).resolve().parents[1]
MIRROR_ROOT = REPO_ROOT / "data" / "csv"
# football-data.co.uk drops the connection mid-download, so a longer timeout is
# not enough. Failed files are retried at the end of the run, after the other
# leagues have been fetched, with a pause between those attempts.
SOURCE_RETRY_ATTEMPTS = 2
SOURCE_RETRY_PAUSE_SECONDS = 30


def log(msg: str) -> None:
    print(msg, flush=True)


def redact(err: str) -> str:
    lower = err.lower()
    if any(needle.lower() in lower for needle in SECRET_NEEDLES):
        return "[redacted error]"
    return err


def now_hkt() -> str:
    return datetime.now(HKT).strftime("%Y-%m-%d %H:%M:%S %z")


def validate_csv(raw: bytes | None) -> tuple[bool, int, str]:
    if not raw:
        return False, 0, ""
    text = raw.decode("utf-8-sig", errors="replace")
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) < 2:
        return False, 0, ""
    header = next(csv.reader([lines[0]]))
    missing = [col for col in REQUIRED_COLS if col not in header]
    if missing:
        return False, 0, ""
    last = list(csv.DictReader([lines[0], lines[-1]]))
    last_date = last[0].get("Date", "") if last else ""
    return True, len(lines) - 1, last_date


def date_key(value: str) -> tuple[int, int, int]:
    parts = value.strip().split("/")
    if len(parts) != 3:
        return (0, 0, 0)
    try:
        day, month, year = (int(part) for part in parts)
    except ValueError:
        return (0, 0, 0)
    if year < 100:
        year += 2000
    return (year, month, day)


def download_source(season: str, code: str, filename: str) -> bytes | None:
    url = f"https://www.football-data.co.uk/mmz4281/{season}/{code}.csv"
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            if resp.status != 200:
                log(f"[ERROR] {filename} HTTP {resp.status}")
                return None
            raw = resp.read()
    except Exception as exc:
        log(f"[FAIL] {filename} download: {redact(str(exc))}")
        return None
    ok, rows, last_date = validate_csv(raw)
    if not ok:
        log(f"[WARN] {filename} source file invalid, skip overwrite")
        return None
    log(f"[OK] {filename} source rows={rows} last={last_date}")
    return raw


def drive_service():
    raw = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if not raw:
        raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON is missing")
    try:
        info = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON is not valid JSON") from exc
    creds = service_account.Credentials.from_service_account_info(info, scopes=DRIVE_SCOPES)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def find_file_id(service, folder_id: str, name: str) -> str | None:
    safe_name = name.replace("\\", "\\\\").replace("'", r"\'")
    query = f"name = '{safe_name}' and '{folder_id}' in parents and trashed = false"
    result = (
        service.files()
        .list(
            q=query,
            spaces="drive",
            fields="files(id, name)",
            pageSize=10,
            supportsAllDrives=True,
            includeItemsFromAllDrives=True,
            corpora="allDrives",
        )
        .execute()
    )
    files = result.get("files") or []
    if not files:
        return None
    return files[0]["id"]


def download_drive_bytes(service, folder_id: str, name: str) -> bytes | None:
    file_id = find_file_id(service, folder_id, name)
    if not file_id:
        return None
    request = service.files().get_media(fileId=file_id, supportsAllDrives=True)
    buf = BytesIO()
    downloader = MediaIoBaseDownload(buf, request)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    return buf.getvalue()


def upload_drive_bytes(service, folder_id: str, name: str, data: bytes) -> None:
    media = MediaIoBaseUpload(BytesIO(data), mimetype="text/csv", resumable=False)
    file_id = find_file_id(service, folder_id, name)
    if file_id:
        service.files().update(
            fileId=file_id,
            media_body=media,
            supportsAllDrives=True,
            fields="id",
        ).execute()
        log(f"[DRIVE] updated {name}")
    else:
        service.files().create(
            body={"name": name, "parents": [folder_id], "mimeType": "text/csv"},
            media_body=media,
            supportsAllDrives=True,
            fields="id",
        ).execute()
        log(f"[DRIVE] created {name}")


def read_mirror(path: Path) -> bytes | None:
    if not path.is_file():
        return None
    return path.read_bytes()


def write_mirror(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    log(f"[GITHUB] wrote {path.relative_to(REPO_ROOT)}")


def pick_backup(repo_raw: bytes | None, drive_raw: bytes | None) -> tuple[bytes | None, str]:
    repo_ok, _, repo_last = validate_csv(repo_raw)
    drive_ok, _, drive_last = validate_csv(drive_raw)
    if repo_ok and not drive_ok:
        return repo_raw, "github"
    if drive_ok and not repo_ok:
        return drive_raw, "drive"
    if repo_ok and drive_ok:
        if repo_raw == drive_raw:
            return repo_raw, "both-same"
        if date_key(repo_last) > date_key(drive_last):
            return repo_raw, "github-newer"
        if date_key(drive_last) > date_key(repo_last):
            return drive_raw, "drive-newer"
        return None, "diverged"
    return None, "none"


class LeagueFile(NamedTuple):
    season: str
    code: str
    folder_id: str
    filename: str
    mirror_path: Path


class SyncStats:
    def __init__(self) -> None:
        self.both_ok = 0
        self.source_miss = 0
        self.store_fail = 0
        self.missing = 0


def iter_league_files() -> list[LeagueFile]:
    files: list[LeagueFile] = []
    for code, (folder_name, folder_id) in LEAGUES.items():
        for season in SEASONS:
            filename = f"{code}_{season}.csv"
            files.append(
                LeagueFile(
                    season=season,
                    code=code,
                    folder_id=folder_id,
                    filename=filename,
                    mirror_path=MIRROR_ROOT / folder_name / filename,
                )
            )
    return files


def load_existing_copies(
    service, folder_id: str, filename: str, mirror_path: Path
) -> tuple[bytes | None, bytes | None]:
    repo_raw = read_mirror(mirror_path)
    drive_raw = None
    if service is not None:
        try:
            drive_raw = download_drive_bytes(service, folder_id, filename)
        except Exception as exc:
            log(f"[WARN] {filename} Drive read: {redact(str(exc))}")
    return repo_raw, drive_raw


def write_both_stores(
    service,
    folder_id: str,
    filename: str,
    mirror_path: Path,
    chosen: bytes,
    chosen_from: str,
    repo_raw: bytes | None,
    drive_raw: bytes | None,
    stats: SyncStats,
) -> None:
    drive_written = False
    if service is None:
        log(f"[WARN] {filename} Drive unavailable")
        stats.store_fail += 1
    elif drive_raw == chosen:
        drive_written = True
        log(f"[DRIVE] unchanged {filename}")
    else:
        try:
            upload_drive_bytes(service, folder_id, filename, chosen)
            drive_written = True
        except Exception as exc:
            stats.store_fail += 1
            log(f"[SYNC ERROR] {filename} Drive write: {redact(str(exc))}")

    repo_written = False
    if repo_raw == chosen:
        repo_written = True
        log(f"[GITHUB] unchanged {filename}")
    else:
        try:
            write_mirror(mirror_path, chosen)
            repo_written = True
        except Exception as exc:
            stats.store_fail += 1
            log(f"[SYNC ERROR] {filename} GitHub write: {redact(str(exc))}")

    if drive_written and repo_written:
        stats.both_ok += 1
        _ok, rows, last_date = validate_csv(chosen)
        log(f"[SYNC SUCCESS] {filename} from={chosen_from} rows={rows} last={last_date}")
    elif drive_written or repo_written:
        log(f"[WARN] {filename} only one store updated")
    else:
        stats.missing += 1
        log(f"[ERROR] {filename} neither store updated")


def publish_source(service, item: LeagueFile, source_raw: bytes, stats: SyncStats) -> None:
    repo_raw, drive_raw = load_existing_copies(
        service, item.folder_id, item.filename, item.mirror_path
    )
    write_both_stores(
        service,
        item.folder_id,
        item.filename,
        item.mirror_path,
        source_raw,
        "source",
        repo_raw,
        drive_raw,
        stats,
    )


def publish_fallback(service, item: LeagueFile, stats: SyncStats) -> None:
    stats.source_miss += 1
    repo_raw, drive_raw = load_existing_copies(
        service, item.folder_id, item.filename, item.mirror_path
    )
    chosen, chosen_from = pick_backup(repo_raw, drive_raw)
    if chosen is None:
        if chosen_from == "diverged":
            log(
                f"[WARN] {item.filename} source unavailable and Drive/GitHub copies differ; left both unchanged"
            )
        else:
            log(f"[ERROR] {item.filename} no valid copy on source, Drive, or GitHub")
            stats.missing += 1
        return
    log(f"[FALLBACK] {item.filename} using {chosen_from} copy")
    write_both_stores(
        service,
        item.folder_id,
        item.filename,
        item.mirror_path,
        chosen,
        chosen_from,
        repo_raw,
        drive_raw,
        stats,
    )


def retry_failed_sources(service, pending: list[LeagueFile], stats: SyncStats) -> list[LeagueFile]:
    """Pause, then download each still-failing file. Stop early once none remain."""
    for attempt in range(1, SOURCE_RETRY_ATTEMPTS + 1):
        if not pending:
            break
        log(
            f"[RETRY] pausing {SOURCE_RETRY_PAUSE_SECONDS}s "
            f"before retry {attempt}/{SOURCE_RETRY_ATTEMPTS} "
            f"({len(pending)} file(s))"
        )
        time.sleep(SOURCE_RETRY_PAUSE_SECONDS)
        still_failed: list[LeagueFile] = []
        for item in pending:
            source_raw = download_source(item.season, item.code, item.filename)
            if source_raw is None:
                still_failed.append(item)
                continue
            log(
                f"[RETRY] {item.filename} source recovered "
                f"on retry {attempt}/{SOURCE_RETRY_ATTEMPTS}"
            )
            publish_source(service, item, source_raw, stats)
        pending = still_failed
    return pending


def main() -> int:
    service = None
    drive_auth_error = ""
    try:
        service = drive_service()
    except Exception as exc:
        drive_auth_error = redact(str(exc))
        log(f"[WARN] Drive auth failed: {drive_auth_error}")

    expected = len(LEAGUES) * len(SEASONS)
    stats = SyncStats()
    pending: list[LeagueFile] = []

    for item in iter_league_files():
        source_raw = download_source(item.season, item.code, item.filename)
        if source_raw is None:
            log(f"[RETRY] {item.filename} queued for end-of-run source retry")
            pending.append(item)
            continue
        publish_source(service, item, source_raw, stats)

    pending = retry_failed_sources(service, pending, stats)
    for item in pending:
        log(
            f"[RETRY] {item.filename} source still unavailable "
            f"after {SOURCE_RETRY_ATTEMPTS} retries"
        )
        publish_fallback(service, item, stats)

    log(
        f"[SUMMARY] {now_hkt()} both_stores={stats.both_ok}/{expected} "
        f"source_miss={stats.source_miss} store_fail={stats.store_fail} missing={stats.missing}"
    )
    if stats.both_ok == 0:
        log("[ABORT] no file is present on both stores")
        return 2
    if stats.source_miss or stats.store_fail or stats.missing or stats.both_ok < expected:
        return 1
    log(f"[SYNC SUCCESS] {now_hkt()} both stores have {stats.both_ok}/{expected}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
