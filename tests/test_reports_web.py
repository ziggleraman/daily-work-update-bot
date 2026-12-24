"""Reports page, exports and the /report Slack command."""
import re
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot import blocks as B                                           # noqa: E402
from config import Settings                                           # noqa: E402
from core.memory_store import MemoryStore                             # noqa: E402
from reports.analytics import build_report                            # noqa: E402
from tests.helpers import make_env, validate_blocks                   # noqa: E402
from tests.scenario import START, TODAY, build                        # noqa: E402
from tests.test_web import WebBase                                    # noqa: E402


class ReportsWebTests(WebBase):
    def setUp(self):
        super().setUp()
        self.login()

    def test_requires_sign_in(self):
        anon = self.app.test_client()
        for path in ("/reports", "/reports/export.pdf", "/reports/export/updates.csv", "/reports/export/blockers.csv"):
            r = anon.get(path)
            self.assertEqual((r.status_code, r.headers["Location"].startswith("/login")), (302, True), path)

    def test_page_shows_kpis_charts_and_tables(self):
        page = self.html("/reports")
        self.assertGreaterEqual(page.count("<svg"), 5)
        for needle in ("Submission rate", "Key insights", "Download PDF", "Priya Nair", "Edge Gateway", "Open blockers"):
            self.assertIn(needle, page)
        self.assertNotRegex(page, r"\sstyle=")                            # compatible with the strict CSP
        self.assertNotIn("<script>", page)

    def test_period_selection_and_invalid_input(self):
        today = self.settings.today()
        self.assertIn(f"{(today - timedelta(days=6)):%d %b}", self.html("/reports?range=7"))
        ok = self.html(f"/reports?range=custom&start={(today - timedelta(days=20)).isoformat()}&end={today.isoformat()}")
        self.assertIn("Custom", ok)
        for qs in ("range=custom&start=junk&end=2026-01-01", "range=custom&start=2026-05-01&end=2026-01-01",
                   "range=custom&start=2020-01-01&end=2026-12-01", "range=999", "range=custom", "range='; DROP"):
            page = self.html("/reports?" + qs)
            self.assertIn("Reports", page, qs)                            # never an error page
        self.assertIn("valid period", self.html("/reports?range=custom&start=junk&end=x"))
        future = self.html(f"/reports?range=custom&start={today.isoformat()}&end=2099-01-01")
        self.assertIn(f"{today:%d %b %Y}", future)                        # future end date is clipped to today

    def test_csv_downloads(self):
        for kind, prefix in (("updates", "daily-updates"), ("activity", "employee-activity"),
                             ("assignments", "assignments"), ("blockers", "blockers")):
            r = self.c.get(f"/reports/export/{kind}.csv")
            self.assertEqual(r.status_code, 200, kind)
            self.assertEqual(r.mimetype, "text/csv")
            self.assertIn(f'attachment; filename="{prefix}_', r.headers["Content-Disposition"])
            self.assertEqual(r.headers["Cache-Control"], "no-store")
            self.assertTrue(r.data.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(self.c.get("/reports/export/passwords.csv").status_code, 404)
        self.assertEqual(self.c.get("/reports/export/../app.csv").status_code, 404)

    def test_csv_range_is_respected_and_formulas_are_defused(self):
        self.store.save_update("U0000005", self.settings.today(), "=HYPERLINK(\"http://evil\")", "plain today", [], "", "")
        text = self.c.get("/reports/export/updates.csv?range=7").data.decode("utf-8-sig")
        self.assertIn("'=HYPERLINK", text)
        self.assertNotRegex(text, r"(^|,)=HYPERLINK")
        old = self.c.get("/reports/export/updates.csv?range=7").data.decode("utf-8-sig").count("\r\n")
        more = self.c.get("/reports/export/updates.csv?range=30").data.decode("utf-8-sig").count("\r\n")
        self.assertGreater(more, old)

    def test_pdf_download_and_missing_dependency(self):
        r = self.c.get("/reports/export.pdf?range=30")
        self.assertEqual((r.status_code, r.mimetype, r.data[:4]), (200, "application/pdf", b"%PDF"))
        self.assertIn(".pdf", r.headers["Content-Disposition"])
        with patch.dict(sys.modules, {"reports.pdf": None}):
            r = self.c.get("/reports/export.pdf")
        self.assertEqual(r.status_code, 501); self.assertIn("pip install", r.data.decode())

    def test_user_text_in_charts_and_tables_is_escaped(self):
        self.store.upsert_employee("UXSS0001", "<script>alert(1)</script>")
        self.store.create_assignment("UXSS0001", "x" * 10, None, "", None, "low", "UMGR0001")
        for path in ("/reports", "/"):
            page = self.html(path)
            self.assertNotIn("<script>alert(1)", page, path)
        self.assertIn("&lt;script&gt;", self.html("/reports"))

    def test_dashboard_has_charts(self):
        page = self.html("/")
        self.assertGreaterEqual(page.count("<svg"), 2)
        self.assertIn("Submissions, last 14 days", page)

    def test_empty_database_pages_still_render(self):
        empty = create_empty_app()
        c = empty.test_client()
        tok = re.search(r'name="_csrf" value="([^"]+)"', c.get("/login").data.decode()).group(1)
        c.post("/login", data={"username": "boss", "password": "correct horse battery", "_csrf": tok})
        for path in ("/", "/reports", "/reports/export.pdf", "/reports/export/updates.csv", "/reports/export/activity.csv"):
            self.assertEqual(c.get(path).status_code, 200, path)


def create_empty_app():
    from web import create_app
    store = MemoryStore()
    store.upsert_employee("UBOSS001", "Boss", is_manager=True)
    store.set_manager_credentials("UBOSS001", "boss", "correct horse battery")
    return create_app(store, Settings(timezone="UTC"), testing=True)


class SlackReportTests(unittest.TestCase):
    def test_summary_and_report_blocks_are_valid_even_with_lots_of_data(self):
        store = build(MemoryStore())
        for i in range(60):
            store.upsert_employee(f"UP{i:04d}", f"Person {i} " + "x" * 60)
            store.save_update(f"UP{i:04d}", TODAY, "yesterday ok", "today ok", [], "y" * 900, "high")
        store.upsert_employee("UQUIET01", "Quiet " + "q" * 80)
        from core.summary import team_overview
        report = build_report(store, START, TODAY, TODAY)
        self.assertEqual(validate_blocks(B.summary_blocks(team_overview(store, TODAY), report, "http://localhost:5000")), [])
        self.assertEqual(validate_blocks(B.report_blocks(report, "http://localhost:5000")), [])
        self.assertEqual(validate_blocks(B.report_blocks(build_report(MemoryStore(), START, TODAY, TODAY))), [])

    def test_report_command_is_for_managers(self):
        app, client, store, deps = make_env()
        call = lambda uid, r: app.handlers[("command", "/report")](ack=MagicMock(), body={"user_id": uid}, client=client, respond=r)
        r = MagicMock(); call("U0000001", r)
        self.assertIn("Only managers", r.call_args.kwargs["text"])
        r = MagicMock(); call("UMGR0001", r)
        blocks = r.call_args.kwargs["blocks"]
        self.assertEqual(validate_blocks(blocks), [])
        for needle in ("Report:", "Submission rate", "Open full report"):
            self.assertIn(needle, str(blocks))
        r = MagicMock(); app.handlers[("command", "/updatehelp")](ack=MagicMock(), body={"user_id": "UMGR0001"}, client=client, respond=r)
        self.assertIn("/report", str(r.call_args))


if __name__ == "__main__":
    unittest.main()
