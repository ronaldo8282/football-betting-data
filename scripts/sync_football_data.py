#!/usr/bin/env python3
"""Download domestic-league historical CSVs and overwrite pinned Drive folders."""
from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone, timedelta
from io import BytesIO
from pathlib import Path

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload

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


def log(msg: str) -> None:
    print(msg, flush=True)


def redact(err: str) -> str:
    lower = err.lower()
    if any(needle.lower() in lower for needle in SECRET_NEEDLES):
        return "[redacted error]"
    return err


def now_hkt() -> str:
    return datetime.now(HKT).strftime("%Y-%m-%d %H:%M:%S %z")


def download_and_validate(cache: Path) -> dict[str, list[tuple[str, Path, int, str]]]:
    by_folder: dict[str, list[tuple[str, Path, int, str]]] = {
        folder_id: [] for _, folder_id in LEAGUES.values()
    }
    for code, (folder_name, folder_id) in LEAGUES.items():
        dest_dir = cache / folder_name
        dest_dir.mkdir(parents=True, exist_ok=True)
        for season in SEASONS:
            filename = f"{code}_{season}.csv"
            url = f"https://www.football-data.co.uk/mmz4281/{season}/{code}.csv"
            dest = dest_dir / filename
            req = urllib.request.Request(url, headers=HEADERS)
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    if resp.status != 200:
                        log(f"[ERROR] {filename} HTTP {resp.status}")
                        continue
                    raw = resp.read().decode("utf-8-sig", errors="replace")
            except Exception as exc:
                log(f"[FAIL] {filename} download: {redact(str(exc))}")
                continue
            lines = [line for line in raw.splitlines() if line.strip()]
            if len(lines) < 2:
                log(f"[WARN] {filename} too short, skip overwrite")
                continue
            header = next(csv.reader([lines[0]]))
            missing = [col for col in REQUIRED_COLS if col not in header]
            if missing:
                log(f"[ERROR] {filename} missing columns: {', '.join(missing)}")
                continue
            dest.write_text(raw, encoding="utf-8-sig", newline="\n")
            last = list(csv.DictReader([lines[0], lines[-1]]))
            last_date = last[0].get("Date", "") if last else ""
            rows = len(lines) - 1
            log(f"[OK] {filename} rows={rows} last={last_date} -> {folder_name}")
            by_folder[folder_id].append((filename, dest, rows, last_date))
    return by_folder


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


def upload_csv(service, folder_id: str, path: Path) -> None:
    data = path.read_bytes()
    media = MediaIoBaseUpload(BytesIO(data), mimetype="text/csv", resumable=False)
    file_id = find_file_id(service, folder_id, path.name)
    if file_id:
        service.files().update(
            fileId=file_id,
            media_body=media,
            supportsAllDrives=True,
            fields="id",
        ).execute()
        log(f"[UPLOAD] updated {path.name}")
    else:
        service.files().create(
            body={"name": path.name, "parents": [folder_id], "mimeType": "text/csv"},
            media_body=media,
            supportsAllDrives=True,
            fields="id",
        ).execute()
        log(f"[UPLOAD] created {path.name}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="football-sync-") as tmp:
        by_folder = download_and_validate(Path(tmp))
        valid = sum(len(files) for files in by_folder.values())
        if valid == 0:
            log("[ABORT] no valid files to upload")
            return 2
        try:
            service = drive_service()
        except Exception as exc:
            log(f"[ABORT] Drive auth failed: {redact(str(exc))}")
            return 2
        rc = 0
        uploaded = 0
        expected = len(LEAGUES) * len(SEASONS)
        for folder_id, files in by_folder.items():
            if not files:
                log(f"[WARN] no valid files for folder {folder_id}")
                rc = rc or 1
                continue
            for filename, dest, rows, last_date in files:
                try:
                    upload_csv(service, folder_id, dest)
                    uploaded += 1
                    log(f"[SYNC SUCCESS] {filename} rows={rows} last={last_date}")
                except Exception as exc:
                    rc = rc or 1
                    log(f"[SYNC ERROR] {filename}: {redact(str(exc))}")
        if uploaded == 0:
            log("[ABORT] all uploads failed")
            return 2
        if uploaded < expected:
            rc = rc or 1
            log(f"[WARN] uploaded {uploaded}/{expected} files")
        if rc == 0:
            log(f"[SYNC SUCCESS] {now_hkt()} uploaded={uploaded}/{expected}")
        return rc


if __name__ == "__main__":
    raise SystemExit(main())
