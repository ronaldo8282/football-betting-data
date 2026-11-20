#!/usr/bin/env python3
"""Download Club Elo ratings and overwrite-upload club_elo_latest.csv to Drive."""
from __future__ import annotations

import csv
import json
import os
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone, timedelta
from io import BytesIO
from pathlib import Path

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload

HKT = timezone(timedelta(hours=8))
DRIVE_FOLDER_ID = "1Jv2XnNSKNH6lVGSg9Nsm9ljCwG38FbgE"
DRIVE_FOLDER_NAME = "Club_Elo"
LOCAL_FILE = "club_elo_latest.csv"
DRIVE_SCOPES = ("https://www.googleapis.com/auth/drive",)
MIN_LINES = 100
TIMEOUT_SECONDS = 30
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; FootballEloSync/1.0)"}
SECRET_NEEDLES = (
    "access_token",
    "refresh_token",
    "client_secret",
    "private_key",
    "Authorization",
    "GOOGLE_SERVICE_ACCOUNT_JSON",
    "JSON",
)


def log(msg: str) -> None:
    print(msg, flush=True)


def redact(err: str) -> str:
    lower = err.lower()
    if any(needle.lower() in lower for needle in SECRET_NEEDLES):
        return "[redacted error]"
    return err


def today_hkt() -> str:
    return datetime.now(HKT).strftime("%Y-%m-%d")


def now_hkt() -> str:
    return datetime.now(HKT).strftime("%Y-%m-%d %H:%M:%S %z")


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


def download_club_elo(dest: Path) -> tuple[str, int]:
    today_str = today_hkt()
    api_url = f"http://api.clubelo.com/{today_str}"
    req = urllib.request.Request(api_url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
            status = resp.status
            raw_text = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Club Elo API HTTP status {exc.code}") from None
    except Exception as exc:
        raise RuntimeError(f"Club Elo API download failed: {redact(str(exc))}") from None
    if status != 200:
        raise RuntimeError(f"Club Elo API HTTP status {status}")

    lines = [line for line in raw_text.splitlines() if line.strip()]
    if len(lines) < MIN_LINES:
        raise ValueError(f"too few rows ({len(lines)} lines), abort overwrite")

    headers = next(csv.reader([lines[0]]))
    if "Club" not in headers or "Elo" not in headers:
        raise ValueError("missing required columns (Club / Elo)")

    with dest.open("w", encoding="utf-8", newline="") as handle:
        handle.write(raw_text)

    club_count = len(lines) - 1
    log(f"[OK] downloaded {today_str} Club Elo, clubs={club_count}")
    return today_str, club_count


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


def upload_csv(service, path: Path) -> str:
    data = path.read_bytes()
    media = MediaIoBaseUpload(BytesIO(data), mimetype="text/csv", resumable=False)
    file_id = find_file_id(service, DRIVE_FOLDER_ID, path.name)
    if file_id:
        service.files().update(
            fileId=file_id,
            media_body=media,
            supportsAllDrives=True,
            fields="id",
        ).execute()
        action = "updated"
    else:
        service.files().create(
            body={"name": path.name, "parents": [DRIVE_FOLDER_ID], "mimeType": "text/csv"},
            media_body=media,
            supportsAllDrives=True,
            fields="id",
        ).execute()
        action = "created"
    log(f"[UPLOAD] {action} {path.name} -> {DRIVE_FOLDER_NAME}")
    return action


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="club-elo-") as tmp:
        dest = Path(tmp) / LOCAL_FILE
        try:
            today_str, club_count = download_club_elo(dest)
        except Exception as exc:
            log(f"[ABORT] download failed: {redact(str(exc))}")
            return 2
        try:
            service = drive_service()
        except Exception as exc:
            log(f"[ABORT] Drive auth failed: {redact(str(exc))}")
            return 2
        try:
            action = upload_csv(service, dest)
        except Exception as exc:
            log(f"[ABORT] upload failed: {redact(str(exc))}")
            return 2
        log(
            f"[SYNC SUCCESS] {now_hkt()} date={today_str} clubs={club_count} "
            f"{action} {LOCAL_FILE} -> {DRIVE_FOLDER_NAME}"
        )
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
