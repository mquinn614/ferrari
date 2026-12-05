import datetime as dt
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch
from urllib.error import HTTPError

import update_titles as u


def error(code, wait=None):
    return HTTPError("url", code, "test", {"Retry-After": wait}, io.BytesIO())


class RefreshTests(unittest.TestCase):
    @patch.object(u.time, "sleep")
    @patch.object(u.urllib.request, "urlopen")
    def test_throttle_then_recover(self, fetch, sleep):
        fetch.side_effect = [error(429, "9"), error(503), io.BytesIO(b"123")]
        self.assertEqual(u.get("/"), 123)
        self.assertEqual(sleep.call_args_list, list(map(call, (1, 9, 1, 4, 1))))

    @patch.object(u.time, "time", return_value=10)
    def test_retry_after_formats(self, _):
        self.assertEqual(u.retry_delay("Thu, 01 Jan 1970 00:00:30 GMT", 0), 20)
        self.assertEqual(u.retry_delay("invalid", 1), 4)

    @patch.object(u.time, "sleep")
    def test_retry_limits(self, _):
        for code, wait, attempts in [(429, None, 5), (429, "600", 1), (404, None, 1)]:
            with patch.object(u.urllib.request, "urlopen", side_effect=error(code, wait)) as fetch:
                with self.assertRaisesRegex(RuntimeError, str(code)):
                    u.get("/")
                self.assertEqual(fetch.call_count, attempts)

    @patch.object(u, "champion", side_effect=[False, False, True, True])
    @patch.object(u, "final_round", side_effect=[22, 22, None])
    def test_preserve_history_and_catch_up(self, schedule, champion):
        cur = dict(recordThrough=2025, verifiedThrough=2025,
                   chart=dict(constructorsTitleYears=[2023], driversTitleYears=[2024]))
        latest, cons, drv = u.title_years(cur, dt.date(2027, 1, 2))
        self.assertEqual(latest, 2026)
        self.assertEqual(cons, u.CONS_TITLE_YEARS + [2023, 2026])
        self.assertEqual(drv, u.DRV_TITLE_YEARS + [2024, 2026])
        self.assertEqual([c.args[0] for c in schedule.call_args_list], [2025, 2026, 2027])

    def test_missing_final_standings(self):
        for rows in ([], [{"season": "2026", "round": "21"}]):
            with patch.object(u, "get", return_value={"MRData":{"StandingsTable":{"StandingsLists":rows}}}):
                with self.assertRaises(ValueError):
                    u.champion(2026, 22, "Driver")

    @patch.object(u.time, "sleep")
    @patch.object(u.urllib.request, "urlopen", side_effect=error(429))
    def test_preserve_file_when_throttled(self, *_):
        saved = Path(u.DATA).read_bytes()
        with tempfile.TemporaryDirectory() as root, patch.object(u, "DATA", root + "/test.json"):
            Path(u.DATA).write_bytes(saved)
            self.assertEqual(u.main(), 1)
            self.assertEqual(Path(u.DATA).read_bytes(), saved)

    def test_shared_finish(self):
        race = {"season": "1956", "round": "1", "Results": [{}, {}]}
        data = {"total": "2", "offset": "0", "RaceTable": {"Races": [race]}}
        with patch.object(u, "get", return_value={"MRData": data}):
            self.assertEqual(u.result_seasons(1), [1956])
            data["total"] = "3"
            with self.assertRaises(ValueError):
                u.result_seasons(1)
