"""A whole working day, end to end, through every part of the system at once:
Slack handlers -> scheduled jobs -> SQLite -> web dashboard -> reports/exports -> restart."""
import re
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot import blocks as B                                          # noqa: E402
from bot import jobs                                                 # noqa: E402
from bot.deps import Deps                                            # noqa: E402
from bot.handlers import register                                    # noqa: E402
from config import Settings                                          # noqa: E402
from core.sqlite_store import SqliteStore                            # noqa: E402
from server import create_server                                     # noqa: E402
from tests.helpers import FakeApp, select_value, text_value, validate_blocks   # noqa: E402
from tests.scenario import TODAY                                     # noqa: E402
from tests.test_bot_handlers import update_view                      # noqa: E402

NAMES = {"UANN0001": "Ann Lee", "UBOB0001": "Bob Ray", "UCY00001": "Cy Dunn"}
PASSWORD = "correct horse battery"


class FixedSettings(Settings):
    def today(self):
        return TODAY


class DayInTheLife(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(); self.addCleanup(self._t.cleanup)
        self.db_path = Path(self._t.name) / "company.db"
        self.store = SqliteStore(self.db_path)
        self.settings = FixedSettings(secret_key="a-long-random-secret-key-for-tests-123", timezone="UTC",
                                      manager_ids=("UMGR0001",))
        self.deps = Deps(self.store, self.settings)
        self.slack = FakeApp(); register(self.slack, self.deps)
        self.client = MagicMock()
        self.client.users_info.side_effect = lambda user: {"user": {"real_name": NAMES.get(user, "Maria Keller"), "name": user.lower(),
                                                                    "profile": {"email": f"{user.lower()}@example.com"}}}
        self.web = create_server(self.settings, self.store, slack_handler=MagicMock(), testing=True).test_client()

    # ---- helpers
    def slack_call(self, kind, key, **kw):
        if kind != "event":
            kw.setdefault("ack", MagicMock())
        kw.setdefault("client", self.client)
        self.slack.handlers[(kind, key)](**kw)
        return kw.get("ack")

    def dms(self):
        return [(c.kwargs["channel"], str(c.kwargs.get("blocks") or c.kwargs.get("text"))) for c in self.client.chat_postMessage.call_args_list]

    def submit_update(self, user, **kw):
        self.slack_call("view", B.CB_UPDATE, body={"user": {"id": user}}, view=update_view(**kw))

    def token(self, path="/login"):
        return re.search(r'name="_csrf" value="([^"]+)"', self.web.get(path).data.decode()).group(1)

    def test_a_complete_working_day(self):
        s = self.store
        # --- setup by an admin (what manage.py does)
        s.upsert_employee("UMGR0001", "Maria Keller", is_manager=True)
        s.set_manager_credentials("UMGR0001", "maria", PASSWORD)
        project = s.create_project("Edge Gateway", "firmware")

        # --- employees meet the bot for the first time and are registered automatically
        for uid in NAMES:
            self.slack_call("command", "/mytasks", body={"user_id": uid}, respond=MagicMock())
        self.assertEqual({e.id: e.name for e in s.list_employees() if not e.is_manager}, NAMES)

        # --- the manager assigns work from Slack
        for uid, title in (("UANN0001", "Build the login page"), ("UBOB0001", "Fix the export bug")):
            values = {"assignee": {"value": {"type": "users_select", "selected_user": uid}}, "title": text_value(title),
                      "description": text_value(""), "due": {"value": {"type": "datepicker", "selected_date": (TODAY + timedelta(days=3)).isoformat()}},
                      "priority": select_value("high"), "project": select_value(str(project.id))}
            self.slack_call("view", B.CB_ASSIGN, body={"user": {"id": "UMGR0001"}}, view={"state": {"values": values}})
        assigned = {a.employee_id: a for a in s.list_assignments()}
        self.assertEqual({k: v.title for k, v in assigned.items()}, {"UANN0001": "Build the login page", "UBOB0001": "Fix the export bug"})
        self.assertTrue({"UANN0001", "UBOB0001"} <= {ch for ch, _ in self.dms()})              # assignees were notified
        self.client.reset_mock()

        # --- 09:30 reminder goes to everyone, and only once
        self.assertEqual(jobs.send_reminders(self.client, self.deps), {"sent": 3, "skipped": 0, "failed": 0})
        self.assertEqual(sorted(ch for ch, _ in self.dms()), sorted(NAMES))
        self.client.reset_mock()

        # --- Ann reports normally, Bob reports a blocker
        self.submit_update("UANN0001", yesterday="Designed the login form", today="Implement validation", assignments=[assigned["UANN0001"].id])
        self.submit_update("UBOB0001", yesterday="Reproduced the bug", today="Write a fix", assignments=[assigned["UBOB0001"].id],
                           blockers="Need access to the production logs", severity="high")
        self.assertIn(("UMGR0001"), [ch for ch, text in self.dms() if "production logs" in text])   # manager alerted at once
        self.client.reset_mock()

        # --- 11:30 follow-up reaches only Cy; the 12:00 manager summary names Cy and Bob's blocker
        self.assertEqual(jobs.send_reminders(self.client, self.deps, followup=True)["sent"], 1)
        self.assertEqual([ch for ch, _ in self.dms()], ["UCY00001"])
        self.client.reset_mock()
        self.assertEqual(jobs.send_manager_summary(self.client, self.deps)["sent"], 1)
        [(channel, text)] = self.dms()
        self.assertEqual(channel, "UMGR0001")
        for needle in ("2 of 3", "Cy Dunn", "production logs"):
            self.assertIn(needle, text)
        self.assertEqual(validate_blocks(self.client.chat_postMessage.call_args.kwargs["blocks"]), [])

        # --- Cy finally reports ("none" is not a blocker); Ann finishes her task from Slack
        self.submit_update("UCY00001", yesterday="Reviewed pull requests", today="Support Ann", blockers="none")
        self.assertEqual([b.employee_name for b in s.list_blockers()], ["Bob Ray"])
        progress = {"private_metadata": str(assigned["UANN0001"].id), "state": {"values": {
            "progress": select_value("100"), "status": select_value("done"), "note": text_value("Shipped")}}}
        self.slack_call("view", B.CB_PROGRESS, body={"user": {"id": "UANN0001"}}, view=progress)
        self.assertEqual(s.get_assignment(assigned["UANN0001"].id).status, "done")
        self.assertEqual(jobs.send_manager_summary(self.client, self.deps)["skipped"], 1)         # still one summary per day

        # --- the manager opens the web dashboard
        self.assertEqual(self.web.post("/login", data={"username": "maria", "password": PASSWORD, "_csrf": self.token()}).status_code, 302)
        dash = self.web.get("/").data.decode()
        self.assertIn("3 / 3", dash); self.assertIn("production logs", dash); self.assertIn("<svg", dash)
        blocker = s.list_blockers()[0]
        r = self.web.post(f"/blockers/{blocker.id}/resolve", data={"_csrf": self.token("/blockers")})
        self.assertEqual(r.status_code, 302); self.assertEqual(s.list_blockers(), [])

        # --- ... assigns more work from the web ...
        r = self.web.post("/assignments/new", data={"_csrf": self.token("/assignments/new"), "title": "Write release notes", "employee": "UCY00001",
                                                    "project": str(project.id), "priority": "medium", "due": ""})
        self.assertEqual(r.status_code, 302)
        r = MagicMock(); self.slack_call("command", "/mytasks", body={"user_id": "UCY00001"}, respond=r)
        self.assertIn("Write release notes", str(r.call_args.kwargs["blocks"]))                    # ... and Cy sees it in Slack

        # --- ... and reads the reports
        today = TODAY.isoformat()
        page = self.web.get(f"/reports?range=custom&start={today}&end={today}").data.decode()
        for needle in ("100%", "Key insights", "Ann Lee"):
            self.assertIn(needle, page)
        csv_text = self.web.get(f"/reports/export/updates.csv?range=custom&start={today}&end={today}").data.decode("utf-8-sig")
        for needle in ("Designed the login form", "Reproduced the bug", "Reviewed pull requests"):
            self.assertIn(needle, csv_text)
        self.assertEqual(self.web.get(f"/reports/export.pdf?range=custom&start={today}&end={today}").data[:4], b"%PDF")
        rep = MagicMock(); self.slack_call("command", "/report", body={"user_id": "UMGR0001"}, respond=rep)
        self.assertIn("Tasks completed", str(rep.call_args.kwargs["blocks"]))

        # --- Ann's history is recorded, and everything survives a restart
        history = s.assignment_history(assigned["UANN0001"].id)
        self.assertEqual((history[0].new_status, history[0].note, history[0].by_name), ("done", "Shipped", "Ann Lee"))
        reopened = SqliteStore(self.db_path)
        self.assertEqual(reopened.stats()["daily_updates"], 3)
        self.assertEqual(len(reopened.list_assignments()), 3)
        self.assertIsNotNone(reopened.authenticate("maria", PASSWORD))
        self.assertFalse(reopened.claim_reminder("UCY00001", TODAY, "reminder"))                     # a restart can't re-send reminders


if __name__ == "__main__":
    unittest.main()
