"""Slack Block Kit builders produce valid, limit-respecting payloads."""
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot import blocks as B                                         # noqa: E402
from core.models import Assignment, Blocker, DailyUpdate, Employee   # noqa: E402
from core.memory_store import MemoryStore                           # noqa: E402
from core.summary import team_overview                              # noqa: E402
from tests.helpers import TODAY, validate_blocks, validate_view      # noqa: E402


def assignment(i=1, title="Fix the login bug", **kw):
    base = dict(id=i, employee_id="U1", employee_name="Ann", title=title, project_id=1, project_name="Edge Gateway",
                due_date=date(2026, 12, 9), priority="high", status="in_progress", progress=37)
    base.update(kw)
    return Assignment(**base)


class BlockTests(unittest.TestCase):
    def setUp(self):
        self.store = MemoryStore.with_demo_data(TODAY)
        self.long = "x" * 5000

    def test_validator_really_detects_problems(self):
        bad = [{"type": "section", "text": {"type": "mrkdwn", "text": "x" * 3001}},
               {"type": "header", "text": {"type": "mrkdwn", "text": "h"}},
               {"type": "actions", "elements": [{"type": "button", "text": B.plain("b" * 80), "action_id": "a"}]},
               {"type": "input", "label": B.plain("l"), "element": {"type": "plain_text_input"}}]
        found = " | ".join(validate_blocks(bad + [{"type": "divider"}] * 100))
        for needle in ("> 100", "3001", "plain_text", "> 75", "block_id", "action_id"):
            self.assertIn(needle, found)

    def test_helpers(self):
        self.assertEqual(B.progress_bar(0), "░" * 10); self.assertEqual(B.progress_bar(100), "█" * 10)
        self.assertEqual(B.progress_bar(55).count("█"), 6); self.assertEqual(len(B.progress_bar(250)), 10)
        self.assertEqual(B.esc("<@U123> & <!channel>"), "&lt;@U123&gt; &amp; &lt;!channel&gt;")
        self.assertEqual(len(B.trunc("a" * 500, 75)), 75)

    def test_update_modal_variants_are_valid(self):
        emp = self.store.list_assignments("U0000001", open_only=True)
        existing = DailyUpdate(1, "U1", "Ann", TODAY, "did", "do", "blocked by X", "high", [emp[0].id])
        for assigns, ex in [(emp, None), (emp, existing), ([], None), ([assignment(title=self.long)] * 3, existing)]:
            view = B.update_modal(assigns, TODAY, ex)
            self.assertEqual(validate_view(view), [])
        view = B.update_modal(emp, TODAY, existing)
        block_ids = [b.get("block_id") for b in view["blocks"] if b["type"] == "input"]
        self.assertEqual(block_ids, ["yesterday", "today", "assignments", "blockers", "severity"])
        self.assertEqual(view["blocks"][2]["element"]["initial_value"], "do")
        self.assertEqual(view["private_metadata"], TODAY.isoformat())

    def test_many_assignments_are_capped(self):
        many = [assignment(i) for i in range(1, 300)]
        view = B.update_modal(many, TODAY)
        self.assertEqual(validate_view(view), [])
        self.assertEqual(len(next(b for b in view["blocks"] if b.get("block_id") == "assignments")["element"]["options"]), 50)

    def test_other_modals_are_valid(self):
        for p in (0, 37, 100):
            for s in ("todo", "blocked", "done"):
                self.assertEqual(validate_view(B.progress_modal(assignment(progress=p, status=s))), [])
        self.assertEqual(validate_view(B.assign_modal(self.store.list_projects())), [])
        self.assertEqual(validate_view(B.assign_modal([])), [])
        self.assertEqual(validate_view(B.notice_modal("A very long modal title that exceeds the limit", "text")), [])

    def test_home_for_employee_and_manager(self):
        emp = self.store.get_employee("U0000004")
        items = self.store.list_assignments(emp.id)
        update = self.store.get_update(emp.id, TODAY)
        home = B.home_view(emp, update, items, TODAY)
        self.assertEqual(validate_view(home), [])
        self.assertNotIn("Team overview", str(home))
        mgr = self.store.get_employee("UMGR0001")
        home = B.home_view(mgr, None, [], TODAY, team_overview(self.store, TODAY), "http://localhost:5000")
        self.assertEqual(validate_view(home), [])
        self.assertIn("Team overview", str(home)); self.assertIn("Assign work", str(home))
        self.assertIn("Waiting for", str(home))

    def test_home_stays_within_limits_with_huge_data(self):
        emp = Employee("U1", "Ann Lee")
        items = [assignment(i, title=self.long) for i in range(1, 120)]
        self.assertEqual(validate_view(B.home_view(emp, None, items, TODAY)), [])
        o = team_overview(self.store, TODAY)
        o["open_blockers"] = [Blocker(i, "U1", "Ann", TODAY, self.long, "high") for i in range(40)]
        mgr = Employee("UM", "Boss", is_manager=True)
        self.assertEqual(validate_view(B.home_view(mgr, None, items, TODAY, o, "http://x")), [])

    def test_messages_are_valid(self):
        upd = DailyUpdate(1, "U1", "Ann", TODAY, "y" * 900, "t" * 900, "b" * 900, "high", [1])
        self.assertEqual(validate_blocks(B.confirmation_blocks(upd, [assignment(1)])), [])
        blk = Blocker(3, "U1", "Ann <b>", TODAY, "<!channel> help", "high")
        out = B.blocker_alert_blocks(blk)
        self.assertEqual(validate_blocks(out), [])
        self.assertNotIn("<!channel>", str(out))                                   # user text can't ping the channel
        self.assertEqual(validate_blocks(B.reminder_blocks("Ann Lee")), [])
        self.assertEqual(validate_blocks(B.assignment_notice_blocks(assignment(), "Boss")), [])
        self.assertEqual(validate_blocks(B.my_tasks_blocks([assignment(i) for i in range(40)], TODAY)), [])
        self.assertEqual(validate_blocks(B.my_tasks_blocks([], TODAY)), [])
        self.assertEqual(validate_blocks(B.team_summary_blocks(team_overview(self.store, TODAY))), [])
        self.assertEqual(validate_blocks(B.help_blocks(True)), []); self.assertIn("/assign", str(B.help_blocks(True)))
        self.assertNotIn("/assign", str(B.help_blocks(False)))

    def test_team_summary_chunks_large_teams(self):
        o = team_overview(self.store, TODAY)
        o["missing"] = [Employee(f"U{i}", f"Person {i} " + "z" * 60) for i in range(200)]
        blocks = B.team_summary_blocks(o)
        self.assertEqual(validate_blocks(blocks), [])
        self.assertGreater(len(blocks), 3)

    def test_overdue_marker(self):
        self.assertIn("overdue", B.assignment_text(assignment(due_date=date(2026, 12, 1)), TODAY))
        self.assertNotIn("overdue", B.assignment_text(assignment(due_date=date(2026, 12, 30)), TODAY))


if __name__ == "__main__":
    unittest.main()
