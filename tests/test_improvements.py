"""Offline tests for HTML escaping, record times, year-over-year comparison,
the monthly view, estimate labels and the old script-name shim."""
import contextlib
from datetime import date
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_cli import load_report
from test_reports import FixtureClient


ROOT = Path(__file__).resolve().parents[1]
HOSTILE_BADGE = "<img src=x onerror=alert(1)>"
HOSTILE_ACTIVITY = '"><script>alert(2)</script>'


class RichClient(FixtureClient):
    """Two years of synthetic data, with Garmin-supplied text that needs escaping."""

    def get_daily_steps(self, start, end):
        data = [{"calendarDate": "2024-01-01", "totalSteps": 5000},
                {"calendarDate": "2024-01-02", "totalSteps": 10000},
                {"calendarDate": "2023-01-01", "totalSteps": 4000}]
        return [item for item in data if start <= item["calendarDate"] <= end]

    def get_sleep_data(self, day):
        hours = {"2024-01-01": 8, "2023-01-01": 7}.get(day)
        return {"dailySleepDTO": {"sleepTimeSeconds": hours * 3600}} if hours else {}

    def get_earned_badges(self):
        return [{"badgeName": HOSTILE_BADGE, "badgeEarnedDate": "2024-01-05T10:00:00"}]

    def get_personal_record(self):
        return [
            {"typeId": 1, "value": 271.2, "activityName": "Track & field",
             "actStartDateTimeInGMTFormatted": "2023-04-01 08:00:00"},
            {"typeId": 4, "value": 1458, "activityName": HOSTILE_ACTIVITY,
             "actStartDateTimeInGMTFormatted": "2024-01-02 09:00:00"},
            {"typeId": 7, "value": 3725, "activityName": "Long run",
             "actStartDateTimeInGMTFormatted": "2022-05-01 09:00:00"},
        ]


def run(minutes_per_day, *days, type_key="running", distance=5000):
    return [{"startTimeLocal": f"{day} 09:00:00", "activityType": {"typeKey": type_key},
             "distance": distance, "duration": minutes_per_day * 60, "elevationGain": 50}
            for day in days]


ACTIVITIES = (
    run(30, "2024-01-01", "2024-01-02", "2024-01-03")
    + run(120, "2024-03-10", type_key="<b>evil</b>", distance=1000)
    + run(15, "2023-02-01", distance=3000)
    # Outside the comparison window when the report runs to 1 March.
    + run(60, "2023-06-01", distance=10000)
)


class GeneratedReportTests(unittest.TestCase):
    def setUp(self):
        self.report = load_report()

    def generate(self, today, activities=ACTIVITIES):
        original = Path.cwd()
        with tempfile.TemporaryDirectory() as directory:
            try:
                os.chdir(directory)
                with patch.object(self.report, "login_garmin", side_effect=AssertionError("account reached")):
                    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                        self.report.main(2024, api=RichClient(activities), today=today)
                text = Path("garmin_wrapped_2024_report.txt").read_text(encoding="utf-8")
                html = Path("garmin_wrapped_2024_report.html").read_text(encoding="utf-8")
            finally:
                os.chdir(original)
        return text, html

    def test_garmin_supplied_text_is_escaped_in_html(self):
        _, html = self.generate(date(2026, 10, 13))
        self.assertNotIn("<script", html.lower())
        self.assertNotIn(HOSTILE_BADGE, html)
        self.assertNotIn("<b>", html.lower())
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", html)
        self.assertIn("&quot;&gt;&lt;script&gt;alert(2)&lt;/script&gt;", html)
        self.assertIn("&lt;B&gt;Evil&lt;/B&gt;", html)
        self.assertIn("Track &amp; field", html)

    def test_personal_record_times_use_clock_format(self):
        text, html = self.generate(date(2026, 10, 13))
        for expected in ["Fastest 1 km: 4:31", "Fastest 5K: 24:18", "Fastest 10K: 1:02:05"]:
            self.assertIn(expected, text)
        for expected in ["4:31", "24:18", "1:02:05"]:
            self.assertIn(expected, html)
        self.assertNotIn(" min<", html)
        self.assertNotIn("24.3", text)

    def test_comparison_with_full_previous_year(self):
        text, html = self.generate(date(2026, 10, 13))
        self.assertIn("COMPARED WITH 2023", text)
        self.assertIn("Same window last year: 2023-01-01 to 2023-12-31", text)
        self.assertIn("Activities:      4 vs 2, change: +2 (+100%)", text)
        self.assertIn("Distance:        16.0 km vs 13.0 km, change: +3.0 km (+23%)", text)
        self.assertIn("Avg steps/day:   7,500 vs 4,000, change: +3,500 (+88%)", text)
        self.assertIn("Avg sleep:       8.00 hrs vs 7.00 hrs, change: +1.00 hrs (+14%)", text)
        self.assertIn("Avg HRV:         n/a vs n/a, change: n/a", text)
        self.assertIn("Compared with 2023", html)
        self.assertIn('<span class="change better">+2 (+100%)</span>', html)

    def test_running_year_compares_with_same_window_of_previous_year(self):
        text, _ = self.generate(date(2024, 3, 1))
        self.assertIn("Period: 2024-01-01 to 2024-03-01", text)
        self.assertIn("Same window last year: 2023-01-01 to 2023-03-01", text)
        # Only the February 2023 run is inside the window; June 2023 is not.
        self.assertIn("Activities:      3 vs 1, change: +2 (+200%)", text)
        self.assertIn("Elevation gain:  150 m vs 50 m, change: +100 m (+200%)", text)

    def test_leap_day_window_ends_on_28_february(self):
        text, _ = self.generate(date(2024, 2, 29))
        self.assertIn("Same window last year: 2023-01-01 to 2023-02-28", text)

    def test_monthly_view_active_days_and_streak(self):
        text, html = self.generate(date(2026, 10, 13))
        self.assertIn("Active Days:      4 of 366 days", text)
        self.assertIn("Longest Streak:   3 days (2024-01-01 to 2024-01-03)", text)
        self.assertIn("Jan: 1.5 hrs, 15.0 km", text)
        self.assertIn("Feb: 0.0 hrs, 0.0 km", text)
        self.assertIn("Mar: 2.0 hrs, 1.0 km", text)
        self.assertEqual(html.count('class="month-row"'), 12)
        # March has the most hours, so its bar is full width; January is 75%.
        self.assertIn('style="width: 100.0%"', html)
        self.assertIn('style="width: 75.0%"', html)
        self.assertIn("Month by Month", html)

    def test_monthly_view_stops_at_today_in_a_running_year(self):
        text, html = self.generate(date(2024, 3, 1))
        self.assertEqual(html.count('class="month-row"'), 3)
        self.assertIn("Active Days:      3 of 61 days", text)
        self.assertNotIn("Apr:", text)

    def test_estimates_are_labelled(self):
        text, html = self.generate(date(2026, 10, 13))
        self.assertIn("15,000 steps (about 12.2 km, estimated)", text)
        self.assertIn("7,500/day (about 6.1 km/day, estimated)", text)
        self.assertIn("3 floors (about 9 m, estimated)", text)
        self.assertIn("0.81 m stride", text)
        self.assertIn("about 12.2 km, estimated", html)
        self.assertIn("about 9 m (estimated at 3 m/floor)", html)
        self.assertNotIn("(~", text + html)


class HelperTests(unittest.TestCase):
    def setUp(self):
        self.report = load_report()

    def test_format_duration(self):
        cases = [(1458, "24:18"), (271.2, "4:31"), (59.6, "1:00"), (3725, "1:02:05"),
                 (0, "0:00"), (None, "N/A"), ("bad", "N/A"), (-5, "N/A")]
        for seconds, expected in cases:
            with self.subTest(seconds=seconds):
                self.assertEqual(self.report.format_duration(seconds), expected)

    def test_esc(self):
        self.assertEqual(self.report.esc('<a href="x">&\'</a>'),
                         "&lt;a href=&quot;x&quot;&gt;&amp;&#x27;&lt;/a&gt;")
        self.assertEqual(self.report.esc(42), "42")

    def test_same_day_previous_year(self):
        self.assertEqual(self.report.same_day_previous_year(date(2024, 2, 29)), date(2023, 2, 28))
        self.assertEqual(self.report.same_day_previous_year(date(2025, 12, 31)), date(2024, 12, 31))

    def test_longest_streak(self):
        d = date
        self.assertEqual(self.report.longest_streak([]), (0, None, None))
        self.assertEqual(self.report.longest_streak([d(2024, 1, 5)]), (1, d(2024, 1, 5), d(2024, 1, 5)))
        days = [d(2024, 1, 1), d(2024, 1, 2), d(2024, 1, 2), d(2024, 1, 10),
                d(2024, 1, 11), d(2024, 1, 12), d(2023, 12, 31)]
        self.assertEqual(self.report.longest_streak(days), (3, d(2023, 12, 31), d(2024, 1, 2)))
        # Year boundaries and month ends count as consecutive days.
        self.assertEqual(self.report.longest_streak([d(2024, 2, 28), d(2024, 2, 29), d(2024, 3, 1)])[0], 3)

    def test_compare_metrics_edge_cases(self):
        metrics = [("a", "A", ",.1f", "km", 1), ("b", "B", ".0f", "", 0),
                   ("c", "C", ".1f", "", 1), ("d", "D", ".1f", "", 1)]
        rows = self.report.compare_metrics({"a": 10.04, "b": 5, "c": None, "d": 2.0},
                                           {"a": 10.0, "b": 0, "c": 3.0, "d": 4.0}, metrics)
        by_key = {row["key"]: row for row in rows}
        self.assertEqual(by_key["a"]["change"], "no change")
        self.assertEqual(by_key["a"]["trend"], "same")
        # No percentage against a zero baseline.
        self.assertEqual(by_key["b"]["change"], "+5")
        self.assertFalse(by_key["b"]["higher_is_better"])
        self.assertEqual((by_key["c"]["current"], by_key["c"]["change"]), ("n/a", "n/a"))
        self.assertEqual(by_key["d"]["change"], "-2.0 (-50%)")
        self.assertEqual(by_key["d"]["trend"], "down")


class ShimTests(unittest.TestCase):
    SHIM = ROOT / "garmin_wrapped_2025_all.py"

    def test_old_script_name_still_validates_years_offline(self):
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable, "-S", str(self.SHIM), "9999"],
                                    cwd=directory, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertIn("year", result.stderr.lower())
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_old_script_name_runs_new_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable, "-S", str(self.SHIM), "--help"],
                                    cwd=directory, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Garmin Wrapped", result.stdout)

    def test_shim_is_tiny_and_delegates(self):
        source = self.SHIM.read_text(encoding="utf-8")
        self.assertIn("import garmin_wrapped", source)
        self.assertIn("garmin_wrapped.cli()", source)
        self.assertLess(len(source.splitlines()), 15)


if __name__ == "__main__":
    unittest.main()
