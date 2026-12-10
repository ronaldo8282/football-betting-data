"""End-of-run source retries for scripts/sync_football_data.py.

These tests stub the network and Drive. They do not download from football-data.co.uk.
"""
from __future__ import annotations

import io
import ssl
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import sync_football_data as sync

HEADER = "Date,HomeTeam,AwayTeam,FTHG,FTAG,FTR,AHh,AHCh,B365AHH,B365AHA"


def csv_bytes(date: str = "01/12/2026", home: str = "A", away: str = "B", goals: str = "1") -> bytes:
    return f"{HEADER}\n{date},{home},{away},{goals},0,H,0,0,1.9,1.9\n".encode()


class SyncRetryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = (sync.LEAGUES, sync.SEASONS, sync.MIRROR_ROOT, sync.REPO_ROOT)
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        sync.REPO_ROOT = root
        sync.MIRROR_ROOT = root / "data" / "csv"
        sync.LEAGUES = {"E0": ("EPL_Historical", "epl-folder")}
        sync.SEASONS = ("2425",)
        self.drive: dict[str, bytes] = {}
        self.events: list[tuple] = []
        self._patches = []

        def drive_service():
            return object()

        def download_drive_bytes(service, folder_id, name):
            self.events.append(("drive-read", name))
            return self.drive.get(name)

        def upload_drive_bytes(service, folder_id, name, data):
            self.events.append(("drive-write", name))
            self.drive[name] = data

        def sleep(seconds):
            self.events.append(("sleep", seconds))

        for target, replacement in (
            ("drive_service", drive_service),
            ("download_drive_bytes", download_drive_bytes),
            ("upload_drive_bytes", upload_drive_bytes),
        ):
            patcher = patch.object(sync, target, replacement)
            patcher.start()
            self._patches.append(patcher)
        sleep_patch = patch.object(sync.time, "sleep", sleep)
        sleep_patch.start()
        self._patches.append(sleep_patch)

    def tearDown(self) -> None:
        for patcher in reversed(self._patches):
            patcher.stop()
        sync.LEAGUES, sync.SEASONS, sync.MIRROR_ROOT, sync.REPO_ROOT = self._saved
        self.tmp.cleanup()

    def use_downloads(self, plan: dict[str, list[bytes | None]]) -> None:
        queues = {name: list(values) for name, values in plan.items()}

        def download_source(season, code, filename):
            self.events.append(("download", filename))
            queue = queues[filename]
            if not queue:
                raise AssertionError(f"no scripted response left for {filename}")
            return queue.pop(0)

        patcher = patch.object(sync, "download_source", download_source)
        patcher.start()
        self._patches.append(patcher)

    def run_main(self) -> tuple[int, str]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = sync.main()
        return code, buf.getvalue()

    def downloads(self, filename: str) -> int:
        return sum(1 for kind, name in self.events if kind == "download" and name == filename)

    def sleeps(self) -> list[int]:
        return [seconds for kind, seconds in self.events if kind == "sleep"]

    def mirror_file(self, folder: str, filename: str) -> Path:
        return sync.MIRROR_ROOT / folder / filename

    def test_successful_files_are_not_retried(self) -> None:
        fresh = csv_bytes(goals="2")
        self.use_downloads({"E0_2425.csv": [fresh]})
        code, text = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual(self.downloads("E0_2425.csv"), 1)
        self.assertEqual(self.sleeps(), [])
        self.assertNotIn("[RETRY]", text)
        self.assertEqual(self.mirror_file("EPL_Historical", "E0_2425.csv").read_bytes(), fresh)
        self.assertEqual(self.drive["E0_2425.csv"], fresh)
        self.assertIn("source_miss=0", text)
        self.assertIn("both stores have 1/1", text)

    def test_recovers_on_first_retry_after_one_pause(self) -> None:
        fresh = csv_bytes(date="06/12/2026", goals="3")
        old = csv_bytes(date="01/12/2026", goals="1")
        previous = self.mirror_file("EPL_Historical", "E0_2425.csv")
        previous.parent.mkdir(parents=True)
        previous.write_bytes(old)
        self.drive["E0_2425.csv"] = old
        self.use_downloads({"E0_2425.csv": [None, fresh]})

        code, text = self.run_main()

        self.assertEqual(code, 0)
        self.assertEqual(self.downloads("E0_2425.csv"), 2)
        self.assertEqual(self.sleeps(), [sync.SOURCE_RETRY_PAUSE_SECONDS])
        self.assertIn("[RETRY] E0_2425.csv queued for end-of-run source retry", text)
        self.assertIn("source recovered on retry 1/2", text)
        self.assertNotIn("FALLBACK", text)
        self.assertNotIn("still unavailable", text)
        self.assertIn("source_miss=0", text)
        self.assertEqual(self.mirror_file("EPL_Historical", "E0_2425.csv").read_bytes(), fresh)
        self.assertEqual(self.drive["E0_2425.csv"], fresh)
        self.assertLess(text.index("queued"), text.index("pausing"))
        # The failed file is not read from Drive until a retry actually returns bytes.
        first_sleep = self.events.index(("sleep", sync.SOURCE_RETRY_PAUSE_SECONDS))
        drive_reads = [i for i, event in enumerate(self.events) if event == ("drive-read", "E0_2425.csv")]
        self.assertTrue(drive_reads)
        self.assertGreater(drive_reads[0], first_sleep)

    def test_second_retry_is_used_only_when_the_first_retry_still_fails(self) -> None:
        fresh = csv_bytes(date="07/12/2026", goals="4")
        self.use_downloads({"E0_2425.csv": [None, None, fresh]})
        code, text = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual(self.downloads("E0_2425.csv"), 3)
        self.assertEqual(
            self.sleeps(),
            [sync.SOURCE_RETRY_PAUSE_SECONDS, sync.SOURCE_RETRY_PAUSE_SECONDS],
        )
        self.assertIn("source recovered on retry 2/2", text)
        self.assertNotIn("FALLBACK", text)
        self.assertEqual(self.mirror_file("EPL_Historical", "E0_2425.csv").read_bytes(), fresh)

    def test_only_still_failing_files_are_retried_at_the_end(self) -> None:
        sync.LEAGUES = {
            "E0": ("EPL_Historical", "epl-folder"),
            "SP1": ("LaLiga_Historical", "liga-folder"),
        }
        e0 = csv_bytes(home="Arsenal", goals="2")
        sp1 = csv_bytes(home="Barcelona", goals="1")
        backup = csv_bytes(home="Sevilla", date="24/05/2025", goals="0")
        self.mirror_file("LaLiga_Historical", "SP1_2425.csv").parent.mkdir(parents=True)
        self.mirror_file("LaLiga_Historical", "SP1_2425.csv").write_bytes(backup)
        self.drive["SP1_2425.csv"] = backup
        self.use_downloads(
            {
                "E0_2425.csv": [None, e0],
                "SP1_2425.csv": [None, None, None],
            }
        )

        code, text = self.run_main()

        self.assertEqual(
            [event for event in self.events if event[0] in {"download", "sleep"}],
            [
                ("download", "E0_2425.csv"),
                ("download", "SP1_2425.csv"),
                ("sleep", sync.SOURCE_RETRY_PAUSE_SECONDS),
                ("download", "E0_2425.csv"),
                ("download", "SP1_2425.csv"),
                ("sleep", sync.SOURCE_RETRY_PAUSE_SECONDS),
                ("download", "SP1_2425.csv"),
            ],
        )
        self.assertEqual(code, 1)
        self.assertIn("source_miss=1", text)
        self.assertIn("both_stores=2/2", text)
        self.assertNotIn("both stores have", text)
        self.assertIn("[FALLBACK] SP1_2425.csv using both-same copy", text)
        self.assertNotIn("[FALLBACK] E0_2425.csv", text)
        self.assertEqual(self.mirror_file("EPL_Historical", "E0_2425.csv").read_bytes(), e0)
        self.assertEqual(self.drive["E0_2425.csv"], e0)
        self.assertEqual(self.mirror_file("LaLiga_Historical", "SP1_2425.csv").read_bytes(), backup)
        self.assertEqual(self.drive["SP1_2425.csv"], backup)
        self.assertNotIn(("drive-write", "SP1_2425.csv"), self.events)

    def test_exhausted_retries_keep_previous_copy_and_fail_the_run(self) -> None:
        backup = csv_bytes(date="25/05/2025")
        path = self.mirror_file("EPL_Historical", "E0_2425.csv")
        path.parent.mkdir(parents=True)
        path.write_bytes(backup)
        self.drive["E0_2425.csv"] = backup
        self.use_downloads({"E0_2425.csv": [None, None, None]})

        code, text = self.run_main()

        self.assertEqual(code, 1)
        self.assertEqual(self.downloads("E0_2425.csv"), 1 + sync.SOURCE_RETRY_ATTEMPTS)
        self.assertEqual(len(self.sleeps()), sync.SOURCE_RETRY_ATTEMPTS)
        self.assertIn("source still unavailable after 2 retries", text)
        self.assertIn("[FALLBACK] E0_2425.csv using both-same copy", text)
        self.assertIn("source_miss=1", text)
        self.assertIn("from=both-same", text)
        self.assertNotIn("both stores have", text)
        self.assertEqual(path.read_bytes(), backup)
        self.assertEqual(self.drive["E0_2425.csv"], backup)

    def test_github_backup_fills_drive_when_source_never_recovers(self) -> None:
        backup = csv_bytes(home="Liverpool")
        path = self.mirror_file("EPL_Historical", "E0_2425.csv")
        path.parent.mkdir(parents=True)
        path.write_bytes(backup)
        self.use_downloads({"E0_2425.csv": [None, None, None]})

        code, text = self.run_main()

        self.assertEqual(code, 1)
        self.assertIn("[FALLBACK] E0_2425.csv using github copy", text)
        self.assertEqual(path.read_bytes(), backup)
        self.assertEqual(self.drive["E0_2425.csv"], backup)

    def test_drive_backup_fills_github_when_source_never_recovers(self) -> None:
        backup = csv_bytes(home="Inter")
        self.drive["E0_2425.csv"] = backup
        self.use_downloads({"E0_2425.csv": [None, None, None]})

        code, text = self.run_main()

        path = self.mirror_file("EPL_Historical", "E0_2425.csv")
        self.assertEqual(code, 1)
        self.assertIn("[FALLBACK] E0_2425.csv using drive copy", text)
        self.assertEqual(path.read_bytes(), backup)
        self.assertNotIn(("drive-write", "E0_2425.csv"), self.events)

    def test_diverged_copies_stay_untouched_after_retries(self) -> None:
        repo = csv_bytes(home="RepoSide")
        drive = csv_bytes(home="DriveSide")
        path = self.mirror_file("EPL_Historical", "E0_2425.csv")
        path.parent.mkdir(parents=True)
        path.write_bytes(repo)
        self.drive["E0_2425.csv"] = drive
        self.use_downloads({"E0_2425.csv": [None, None, None]})

        code, text = self.run_main()

        self.assertEqual(code, 2)
        self.assertIn("left both unchanged", text)
        self.assertIn("source_miss=1", text)
        self.assertEqual(path.read_bytes(), repo)
        self.assertEqual(self.drive["E0_2425.csv"], drive)
        self.assertNotIn(("drive-write", "E0_2425.csv"), self.events)

    def test_no_backup_is_still_an_error_after_retries(self) -> None:
        self.use_downloads({"E0_2425.csv": [None, None, None]})
        code, text = self.run_main()
        self.assertEqual(code, 2)
        self.assertIn("[ERROR] E0_2425.csv no valid copy on source, Drive, or GitHub", text)
        self.assertIn("missing=1", text)
        self.assertFalse(self.mirror_file("EPL_Historical", "E0_2425.csv").exists())
        self.assertNotIn("E0_2425.csv", self.drive)


class DownloadFailureTests(unittest.TestCase):
    def test_connection_drops_are_failed_downloads_with_the_existing_timeout(self) -> None:
        cases = (
            BrokenPipeError("Broken pipe"),
            TimeoutError("The read operation timed out"),
            ssl.SSLError("ssl disconnect"),
        )
        for exc in cases:
            captured: dict = {}

            def urlopen(req, timeout=0, exc=exc):
                captured["timeout"] = timeout
                captured["url"] = req.full_url
                raise exc

            with patch.object(sync.urllib.request, "urlopen", urlopen):
                with redirect_stdout(io.StringIO()):
                    self.assertIsNone(sync.download_source("2425", "SP1", "SP1_2425.csv"))
            self.assertEqual(captured["timeout"], 20)
            self.assertEqual(
                captured["url"],
                "https://www.football-data.co.uk/mmz4281/2425/SP1.csv",
            )


if __name__ == "__main__":
    unittest.main()
