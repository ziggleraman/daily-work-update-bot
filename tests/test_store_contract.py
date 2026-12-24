"""The same behavioural tests run against MemoryStore and SqliteStore: they must behave identically."""
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.demo import DEMO_PASSWORD, DEMO_USERNAME, seed_demo            # noqa: E402
from core.memory_store import MemoryStore                               # noqa: E402
from core.sqlite_store import SqliteStore                               # noqa: E402
from core.store import UNSET                                            # noqa: E402
from core.validation import ValidationError                             # noqa: E402

D = date(2026, 12, 10)


class ContractTests:
    """Mixin: subclasses provide self.store (empty)."""

    def setUp(self):
        s = self.store
        s.upsert_employee("UBOSS001", "Boss Person", "BOSS@Example.com", "Eng", True)
        s.upsert_employee("UANN0001", "Ann Lee", "ann@example.com", "Platform")
        s.upsert_employee("UBOB0001", "Bob Ray", "", "Platform")
        self.proj = s.create_project("Edge Gateway", "firmware")

    # ---------------------------------------------------------------- people
    def test_employee_upsert_updates_without_erasing(self):
        e = self.store.upsert_employee("UANN0001", "Ann Lee-Smith")
        self.assertEqual((e.name, e.email, e.team, e.is_manager), ("Ann Lee-Smith", "ann@example.com", "Platform", False))
        self.assertTrue(self.store.upsert_employee("UANN0001", "", is_manager=True).is_manager)
        self.assertEqual(self.store.get_employee("UANN0001").name, "Ann Lee-Smith")
        self.assertEqual(self.store.get_employee("UBOSS001").email, "boss@example.com")          # lower-cased
        self.assertIsNone(self.store.get_employee("NOPE"))

    def test_employee_cleaning_and_validation(self):
        e = self.store.upsert_employee("UNEW0001", "  Zoë \u200b  Müller\x00 ", "not-an-email", "  Ops   Team ")
        self.assertEqual((e.name, e.email, e.team), ("Zoë Müller", "", "Ops Team"))
        self.assertEqual(self.store.upsert_employee("UNEW0002", "").name, "UNEW0002")            # blank name -> id
        for bad in ("", "x", "has space", "a" * 50, "semi;colon"):
            with self.assertRaises(ValidationError):
                self.store.upsert_employee(bad, "Name")

    def test_list_employees_sorted_and_active_filter(self):
        self.assertEqual([e.name for e in self.store.list_employees()], ["Ann Lee", "Bob Ray", "Boss Person"])
        self.store.set_active("UBOB0001", False)
        self.assertEqual([e.id for e in self.store.list_employees()], ["UANN0001", "UBOSS001"])
        self.assertEqual(len(self.store.list_employees(active_only=False)), 3)
        self.assertIsNone(self.store.set_active("NOPE", False))
        self.assertEqual([e.id for e in self.store.missing_updates(D)], ["UANN0001"])             # managers/inactive excluded

    def test_manager_login(self):
        self.assertIsNone(self.store.authenticate("boss", "whatever-long-pw"))
        m = self.store.set_manager_credentials("UBOSS001", "Boss.One", "correct horse battery")
        self.assertEqual((m.username, m.is_manager), ("boss.one", True))
        self.assertEqual(self.store.authenticate(" BOSS.one ", "correct horse battery").id, "UBOSS001")
        for user, pw in (("boss.one", "wrong password!!"), ("nobody", "correct horse battery"), ("", ""), (None, None)):
            self.assertIsNone(self.store.authenticate(user, pw))
        self.store.set_active("UBOSS001", False)
        self.assertIsNone(self.store.authenticate("boss.one", "correct horse battery"))
        self.store.set_active("UBOSS001", True)
        self.store.set_manager_credentials("UBOSS001", "boss.one", "another long password")     # password change
        self.assertIsNone(self.store.authenticate("boss.one", "correct horse battery"))
        self.assertIsNotNone(self.store.authenticate("boss.one", "another long password"))

    def test_manager_credentials_validation(self):
        self.store.set_manager_credentials("UBOSS001", "boss", "correct horse battery")
        cases = [("UANN0001", "boss", "correct horse battery", "taken"), ("UANN0001", "ab", "correct horse battery", "Username"),
                 ("UANN0001", "ann", "short", "10 characters"), ("UANN0001", "annannannann", "annannannann", "same as"),
                 ("NOBODY", "someone", "correct horse battery", "Unknown")]
        for emp, user, pw, msg in cases:
            with self.assertRaises(ValidationError) as cm:
                self.store.set_manager_credentials(emp, user, pw)
            self.assertIn(msg, cm.exception.message)
        self.assertFalse(self.store.get_employee("UANN0001").is_manager)

    def test_non_manager_cannot_log_in_even_with_credentials(self):
        self.store.set_manager_credentials("UANN0001", "ann", "correct horse battery")
        self.store.upsert_employee("UANN0001", "Ann Lee", is_manager=False)
        self.assertIsNone(self.store.authenticate("ann", "correct horse battery"))

    # ---------------------------------------------------------------- projects
    def test_projects(self):
        self.assertEqual(self.store.create_project("  Insights   Portal ", "x" * 500).description, "x" * 299 + "…")
        self.assertEqual([p.name for p in self.store.list_projects()], ["Edge Gateway", "Insights Portal"])
        for bad in ("edge gateway", "EDGE GATEWAY ", "", " a "):
            with self.assertRaises(ValidationError):
                self.store.create_project(bad)

    # ---------------------------------------------------------------- assignments
    def new(self, emp="UANN0001", title="Fix login bug", **kw):
        return self.store.create_assignment(emp, title, kw.pop("project_id", self.proj.id), kw.pop("description", ""),
                                            kw.pop("due_date", D + timedelta(days=3)), kw.pop("priority", "high"), "UBOSS001")

    def test_create_and_read_assignment(self):
        a = self.new(title="  Fix   login \n bug ")
        self.assertEqual((a.title, a.employee_name, a.project_name, a.status, a.progress, a.priority, a.created_by),
                         ("Fix login bug", "Ann Lee", "Edge Gateway", "todo", 0, "high", "UBOSS001"))
        self.assertEqual(self.store.get_assignment(a.id).due_date, D + timedelta(days=3))
        self.assertIsNone(self.store.get_assignment(9999))
        self.assertIsNotNone(a.created_at)

    def test_create_assignment_validation(self):
        bad = [dict(title="ab"), dict(title="   "), dict(priority="extreme"), dict(emp="NOBODY"), dict(project_id=999),
               dict(due_date=date(1990, 1, 1)), dict(due_date=date(2300, 1, 1))]
        for kw in bad:
            with self.assertRaises(ValidationError, msg=str(kw)):
                self.new(**kw)
        self.assertEqual(self.store.list_assignments(), [])

    def test_no_project_and_no_due_date_are_allowed(self):
        a = self.store.create_assignment("UANN0001", "Standalone task", None, "", None, "low", "UBOSS001")
        self.assertEqual((a.project_id, a.project_name, a.due_date), (None, "", None))

    def test_list_assignments_filters_and_order(self):
        late = self.new(title="Later one", due_date=D + timedelta(days=9))
        soon = self.new(title="Sooner one", due_date=D + timedelta(days=1))
        none = self.new("UBOB0001", "No due date", due_date=None)
        done = self.new(title="Finished one"); self.store.update_assignment(done.id, status="done")
        order = [a.title for a in self.store.list_assignments()]
        self.assertEqual(order, ["Sooner one", "Finished one", "Later one", "No due date"])         # by due date, none last
        self.assertEqual([a.title for a in self.store.list_assignments("UANN0001", open_only=True)][:2], ["Sooner one", "Later one"])
        self.assertEqual(len(self.store.list_assignments("UBOB0001")), 1)
        self.assertEqual(len(self.store.list_assignments(project_id=self.proj.id)), 4)
        self.assertEqual(len(self.store.list_assignments(open_only=True)), 3)

    def test_progress_rules_and_history(self):
        a = self.new()
        r = self.store.update_assignment(a.id, progress=40, by="UANN0001", note="  halfway   there ")
        self.assertEqual((r.status, r.progress), ("in_progress", 40))
        r = self.store.update_assignment(a.id, status="blocked", by="UANN0001")
        self.assertEqual((r.status, r.progress), ("blocked", 40))
        r = self.store.update_assignment(a.id, progress=100, by="UANN0001")
        self.assertEqual((r.status, r.progress), ("done", 100))
        r = self.store.update_assignment(a.id, progress=60)
        self.assertEqual((r.status, r.progress), ("in_progress", 60))                              # lowering re-opens
        r = self.store.update_assignment(a.id, status="done")
        self.assertEqual(r.progress, 100)
        hist = self.store.assignment_history(a.id)
        self.assertEqual([(h.old_status, h.new_status, h.new_progress) for h in hist],            # newest first
                         [("in_progress", "done", 100), ("done", "in_progress", 60), ("blocked", "done", 100),
                          ("in_progress", "blocked", 40), ("todo", "in_progress", 40)])
        first = hist[-1]
        self.assertEqual((first.old_progress, first.note, first.by_name), (0, "halfway there", "Ann Lee"))

    def test_no_history_row_when_nothing_changes(self):
        a = self.new()
        self.store.update_assignment(a.id, priority="low")
        self.store.update_assignment(a.id, progress=0)
        self.assertEqual(self.store.assignment_history(a.id), [])
        self.store.update_assignment(a.id, note="just a note")
        self.assertEqual(len(self.store.assignment_history(a.id)), 1)

    def test_unset_vs_none_for_due_date(self):
        a = self.new()
        self.assertEqual(self.store.update_assignment(a.id, priority="low").due_date, D + timedelta(days=3))      # untouched
        self.assertEqual(self.store.update_assignment(a.id, due_date=D).due_date, D)
        self.assertIsNone(self.store.update_assignment(a.id, due_date=None).due_date)                              # cleared
        self.assertIs(UNSET, UNSET)

    def test_reassign_retitle_and_validation(self):
        a = self.new()
        r = self.store.update_assignment(a.id, employee_id="UBOB0001", title="  New   title ", priority="urgent")
        self.assertEqual((r.employee_id, r.employee_name, r.title, r.priority), ("UBOB0001", "Bob Ray", "New title", "urgent"))
        for kw in (dict(status="weird"), dict(progress=101), dict(progress=-1), dict(progress="abc"), dict(priority="x"),
                   dict(employee_id="NOBODY"), dict(title="a"), dict(due_date=date(1980, 1, 1))):
            with self.assertRaises(ValidationError, msg=str(kw)):
                self.store.update_assignment(a.id, **kw)
        self.assertEqual(self.store.get_assignment(a.id).title, "New title")                       # failed updates change nothing
        self.assertIsNone(self.store.update_assignment(9999, progress=5))

    def test_names_follow_employee_renames(self):
        a = self.new()
        self.store.upsert_employee("UANN0001", "Ann Lee-Smith")
        self.assertEqual(self.store.get_assignment(a.id).employee_name, "Ann Lee-Smith")

    # ---------------------------------------------------------------- daily updates
    def test_update_is_cleaned_and_upserted(self):
        a1, a2 = self.new(), self.new(title="Other task")
        u = self.store.save_update("UANN0001", D, "  Did   A \u200b", "Do B\n\n\n\n\nmore", [a1.id, a1.id, "x", 0, -3, 999], "", "high")
        self.assertEqual((u.yesterday, u.today, u.assignment_ids, u.blockers, u.blocker_severity),
                         ("Did A", "Do B\n\nmore", [a1.id], "", ""))
        again = self.store.save_update("UANN0001", D, "Did A2", "Do B2", [a2.id, a1.id])
        self.assertEqual((again.id, again.today, sorted(again.assignment_ids)), (u.id, "Do B2", sorted([a1.id, a2.id])))
        self.assertEqual(len(self.store.list_updates(day=D)), 1)
        self.assertEqual(again.created_at, u.created_at)

    def test_cannot_link_someone_elses_assignment(self):
        theirs = self.new("UBOB0001", "Bob's task")
        u = self.store.save_update("UANN0001", D, "yesterday ok", "today ok", [theirs.id])
        self.assertEqual(u.assignment_ids, [])

    def test_update_validation(self):
        for y, t in (("", "fine text"), ("ok text", "  "), ("ab", "fine text"), (None, "fine text")):
            with self.assertRaises(ValidationError) as cm:
                self.store.save_update("UANN0001", D, y, t)
            self.assertIn(cm.exception.field, ("yesterday", "today"))
        with self.assertRaises(ValidationError):
            self.store.save_update("NOBODY", D, "yesterday ok", "today ok")
        self.assertEqual(self.store.list_updates(), [])

    def test_long_text_is_truncated_not_rejected(self):
        u = self.store.save_update("UANN0001", D, "y" * 4000, "t" * 4000, blockers="b" * 4000)
        self.assertEqual((len(u.yesterday), len(u.today), len(u.blockers)), (1500, 1500, 1000))
        self.assertTrue(u.yesterday.endswith("…"))

    def test_blocker_lifecycle(self):
        self.store.save_update("UANN0001", D, "yesterday ok", "today ok", blockers="Waiting for IT", severity="high")
        [b] = self.store.list_blockers()
        self.assertEqual((b.employee_name, b.text, b.severity, b.resolved, b.day), ("Ann Lee", "Waiting for IT", "high", False, D))
        r = self.store.resolve_blocker(b.id, "UBOSS001")
        self.assertEqual((r.resolved, r.resolved_by), (True, "UBOSS001")); self.assertIsNotNone(r.resolved_at)
        self.assertEqual(self.store.list_blockers(), []); self.assertEqual(len(self.store.list_blockers(open_only=False)), 1)
        self.assertIsNone(self.store.resolve_blocker(9999))
        # editing the update without changing the blocker keeps it resolved; changing it creates a new open one
        self.store.save_update("UANN0001", D, "yesterday ok", "edited today", blockers="Waiting for IT", severity="low")
        self.assertEqual(self.store.list_blockers(), [])
        self.store.save_update("UANN0001", D, "yesterday ok", "edited today", blockers="New problem", severity="low")
        self.assertEqual([b.text for b in self.store.list_blockers()], ["New problem"])
        self.store.save_update("UANN0001", D, "yesterday ok", "edited today", blockers="")
        self.assertEqual(self.store.list_blockers(), [])

    def test_resolving_twice_keeps_first_resolver(self):
        self.store.save_update("UANN0001", D, "yesterday ok", "today ok", blockers="Stuck")
        [b] = self.store.list_blockers()
        self.store.resolve_blocker(b.id, "UBOSS001")
        self.assertEqual(self.store.resolve_blocker(b.id, "UBOB0001").resolved_by, "UBOSS001")

    def test_no_blocker_phrases_are_ignored(self):
        for phrase in ("none", "None.", "N/A", "-", "no blockers", "Nothing", "all good!"):
            self.store.save_update("UANN0001", D, "yesterday ok", "today ok", blockers=phrase, severity="high")
        self.assertEqual(self.store.list_blockers(), [])
        self.assertEqual(self.store.get_update("UANN0001", D).blocker_severity, "")

    def test_bad_severity_defaults_to_medium(self):
        self.store.save_update("UANN0001", D, "yesterday ok", "today ok", blockers="Stuck", severity="catastrophic")
        self.assertEqual(self.store.list_blockers()[0].severity, "medium")

    def test_list_updates_filters_order_limit(self):
        for i in range(5):
            for emp in ("UANN0001", "UBOB0001"):
                self.store.save_update(emp, D - timedelta(days=i), f"yesterday {i}", f"today {i}")
        self.assertEqual(len(self.store.list_updates()), 10)
        self.assertEqual(len(self.store.list_updates(limit=3)), 3)
        self.assertEqual([u.day for u in self.store.list_updates(employee_id="UANN0001")], [D - timedelta(days=i) for i in range(5)])
        self.assertEqual(len(self.store.list_updates(since=D - timedelta(days=1))), 4)
        self.assertEqual(len(self.store.list_updates(day=D, employee_id="UBOB0001")), 1)
        self.assertEqual(self.store.list_updates(day=D - timedelta(days=30)), [])
        self.assertIsNone(self.store.get_update("UANN0001", D + timedelta(days=1)))

    def test_missing_updates(self):
        self.store.save_update("UANN0001", D, "yesterday ok", "today ok")
        self.assertEqual([e.id for e in self.store.missing_updates(D)], ["UBOB0001"])
        self.assertEqual({e.id for e in self.store.missing_updates(D + timedelta(days=1))}, {"UANN0001", "UBOB0001"})

    # ---------------------------------------------------------------- events & reminders
    def test_list_events_across_assignments(self):
        a, b = self.new(), self.new("UBOB0001", "Bob's task")
        self.store.update_assignment(a.id, progress=50, by="UANN0001")
        self.store.update_assignment(b.id, status="done", by="UBOB0001")
        ev = self.store.list_events()
        self.assertEqual([(e.assignment_id, e.new_status, e.by_name) for e in ev],
                         [(a.id, "in_progress", "Ann Lee"), (b.id, "done", "Bob Ray")])
        self.assertEqual(len(self.store.list_events(since=date(2099, 1, 1))), 0)
        self.assertEqual(len(self.store.list_events(since=date(2000, 1, 1))), 2)

    def test_reminder_claims_are_exclusive_and_releasable(self):
        s = self.store
        self.assertTrue(s.claim_reminder("UANN0001", D, "reminder"))
        self.assertFalse(s.claim_reminder("UANN0001", D, "reminder"))
        self.assertTrue(s.claim_reminder("UANN0001", D, "followup"))                     # other kind
        self.assertTrue(s.claim_reminder("UANN0001", D + timedelta(days=1), "reminder"))  # other day
        self.assertTrue(s.claim_reminder("UBOB0001", D, "reminder"))                      # other person
        s.release_reminder("UANN0001", D, "reminder")
        self.assertTrue(s.claim_reminder("UANN0001", D, "reminder"))
        s.release_reminder("UANN0001", D, "never-claimed")                               # harmless

    # ---------------------------------------------------------------- unicode / hostile input
    def test_unicode_and_hostile_text_roundtrip_safely(self):
        weird = "Ünïcödé 日本語 👨\u200d💻 \u202eevil <script>alert(1)</script> ' OR 1=1; DROP TABLE employees;--"
        self.store.save_update("UANN0001", D, weird, "today ok", blockers=weird)
        u = self.store.get_update("UANN0001", D)
        self.assertNotIn("\u202e", u.yesterday)                                                    # bidi override removed
        self.assertIn("👨\u200d💻", u.yesterday); self.assertIn("日本語", u.yesterday)
        self.assertIn("DROP TABLE employees", u.yesterday)                                         # stored as plain text
        self.assertEqual(len(self.store.list_employees()), 3)

    def test_demo_seed_works_on_this_backend(self):
        fresh = self.make_store()
        seed_demo(fresh, D)
        self.assertEqual(len(fresh.list_employees()), 7)
        self.assertEqual(len(fresh.list_assignments()), 11)
        self.assertEqual(fresh.authenticate(DEMO_USERNAME, DEMO_PASSWORD).name, "Maria Keller")
        self.assertEqual(len(fresh.list_updates(day=D)), 4)
        self.assertEqual([b.employee_name for b in fresh.list_blockers()], ["Jonas Weber", "Meera Iyer"])
        self.assertEqual(fresh.get_assignment(6).status, "blocked")


class MemoryContract(ContractTests, unittest.TestCase):
    def make_store(self):
        return MemoryStore()

    def setUp(self):
        self.store = self.make_store()
        ContractTests.setUp(self)


class SqliteContract(ContractTests, unittest.TestCase):
    def make_store(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return SqliteStore(Path(tmp.name) / "t.db")

    def setUp(self):
        self.store = self.make_store()
        ContractTests.setUp(self)


if __name__ == "__main__":
    unittest.main()
