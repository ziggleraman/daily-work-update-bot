"""Report numbers checked against a hand-calculated scenario, on both stores."""
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.memory_store import MemoryStore                   # noqa: E402
from core.sqlite_store import SqliteStore                   # noqa: E402
from reports.analytics import build_report, workdays_between   # noqa: E402
from tests.scenario import START, TODAY, build              # noqa: E402


class AnalyticsTests:
    def setUp(self):
        self.store = build(self.make_store())
        self.r = build_report(self.store, START, TODAY, TODAY)

    def act(self, r, name):
        return next(a for a in r.activity if a.employee.name == name)

    def test_people_and_workdays(self):
        self.assertEqual([e.name for e in self.r.people], ["Ann", "Bob", "Cy"])           # no manager, no inactive person
        self.assertEqual(self.r.workdays, [date(2026, 12, d) for d in (7, 8, 9, 10)])

    def test_submission_rate_and_series(self):
        self.assertEqual([(p.submitted, p.expected) for p in self.r.series], [(2, 3), (1, 3), (2, 3), (1, 3)])
        self.assertEqual(self.r.kpis["submission_rate"], 50.0)                              # 6 of 12
        self.assertEqual([self.act(self.r, n).rate for n in ("Ann", "Bob", "Cy")], [100.0, 50.0, 0.0])

    def test_today_and_streaks(self):
        self.assertEqual((self.r.kpis["submitted_today"], self.r.kpis["missing_today"]), (1, 2))
        self.assertEqual(self.act(self.r, "Ann").streak, 5)               # 4 Dec + 7-10 Dec; weekend ignored
        self.assertEqual(self.act(self.r, "Bob").streak, 1)               # 9th counts; today's gap is a grace day; 8th missing
        self.assertEqual(self.act(self.r, "Cy").streak, 0)
        self.assertEqual(self.act(self.r, "Ann").last_update, TODAY)

    def test_weekend_update_does_not_count(self):
        r = build_report(self.store, date(2026, 12, 4), TODAY, TODAY)
        self.assertEqual(self.act(r, "Ann").updates, 5)                   # 4, 7, 8, 9, 10 Dec; the Saturday update is not counted
        self.assertEqual(len(r.workdays), 5)

    def test_completions_and_progress(self):
        self.assertEqual(self.r.kpis["completed"], 2)
        self.assertEqual({d.day: c for d, c in self.r.completions if c}, {8: 2})
        self.assertEqual((self.act(self.r, "Ann").completed, self.act(self.r, "Ann").progress_gained), (1, 100))
        self.assertEqual((self.act(self.r, "Bob").completed, self.act(self.r, "Bob").progress_gained), (1, 150))
        self.assertEqual(self.act(self.r, "Cy").completed, 0)

    def test_completions_are_bucketed_by_the_organisation_time_zone(self):
        r = build_report(self.store, START, TODAY, TODAY, tz="Asia/Kolkata")
        self.assertEqual({d.day: c for d, c in r.completions if c}, {8: 1, 9: 1})          # 23:30 UTC is already the 9th in IST
        r = build_report(self.store, START, TODAY, TODAY, tz="America/Los_Angeles")
        self.assertEqual({d.day: c for d, c in r.completions if c}, {8: 2})

    def test_assignments_status_and_overdue(self):
        self.assertEqual(self.r.status_counts, {"todo": 1, "in_progress": 1, "blocked": 0, "done": 2})
        self.assertEqual((self.r.kpis["open_tasks"], self.r.kpis["overdue"], self.r.kpis["avg_progress"]), (2, 1, 25))
        self.assertEqual([a.title for a in self.r.overdue], ["Task three"])
        self.assertEqual((self.act(self.r, "Cy").overdue, self.act(self.r, "Cy").open_tasks, self.act(self.r, "Cy").avg_progress), (1, 1, 0))

    def test_blockers(self):
        k = self.r.kpis
        self.assertEqual((k["open_blockers"], k["stale_blockers"], k["avg_blocker_days"]), (1, 1, 4.0))
        self.assertEqual([b.employee_name for b in self.r.open_blockers], ["Bob"])
        self.assertEqual([b.employee_name for b in self.r.period_blockers], ["Bob"])       # Cy's was reported before the period
        self.assertEqual(self.act(self.r, "Bob").open_blockers, 1)

    def test_projects(self):
        [p] = self.r.projects
        self.assertEqual((p.name, p.total, p.done, p.open, p.blocked, p.overdue, p.avg_progress), ("Alpha", 4, 2, 2, 0, 1, 62))

    def test_insights_mention_the_important_things(self):
        text = " ".join(self.r.insights)
        for needle in ("50%", "2 still missing today", "Bob", "Task three", "1 open blocker", "older than 3 days", "2 tasks were completed"):
            self.assertIn(needle, text)

    def test_range_rules(self):
        self.assertEqual(build_report(self.store, START, date(2027, 1, 1), TODAY).end, TODAY)    # future days are cut off
        with self.assertRaises(ValueError):
            build_report(self.store, TODAY, START, TODAY)
        with self.assertRaises(ValueError):
            build_report(self.store, TODAY - timedelta(days=400), TODAY, TODAY)
        one = build_report(self.store, TODAY, TODAY, TODAY)
        self.assertEqual((len(one.series), one.kpis["submission_rate"]), (1, 33.3))

    def test_weekend_today_and_custom_workdays(self):
        sat = date(2026, 12, 12)
        r = build_report(self.store, START, sat, sat)
        self.assertEqual((r.kpis["submitted_today"], r.kpis["missing_today"]), (None, None))
        self.assertEqual(len(r.workdays), 5)                              # Mon 7 .. Fri 11; the weekend is skipped
        r7 = build_report(self.store, date(2026, 12, 4), sat, sat, workdays_cfg=(0, 1, 2, 3, 4, 5, 6))
        self.assertEqual(len(r7.workdays), 9)
        self.assertEqual(next(a for a in r7.activity if a.employee.name == "Ann").updates, 6)    # Saturday now counts

    def test_empty_organisation(self):
        r = build_report(self.make_store(), START, TODAY, TODAY)
        self.assertEqual((r.kpis["submission_rate"], r.kpis["people"], r.kpis["avg_progress"]), (None, 0, None))
        self.assertEqual(r.insights, ["No employees yet. People appear after they first use the Slack bot."])
        self.assertEqual((r.activity, r.projects, r.open_blockers), ([], [], []))

    def test_workdays_between(self):
        self.assertEqual(len(workdays_between(date(2026, 12, 7), date(2026, 12, 13))), 5)
        self.assertEqual(workdays_between(date(2026, 12, 12), date(2026, 12, 13)), [])


class MemoryAnalytics(AnalyticsTests, unittest.TestCase):
    def make_store(self):
        return MemoryStore()


class SqliteAnalytics(AnalyticsTests, unittest.TestCase):
    def make_store(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        return SqliteStore(Path(tmp.name) / "a.db")


if __name__ == "__main__":
    unittest.main()
