"""Data collection: CSV assignment import, Slack user sync and the management CLI."""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import manage                                                          # noqa: E402
from config import Settings                                            # noqa: E402
from core.importer import import_assignments, parse_due                # noqa: E402
from core.slack_sync import sync_users                                 # noqa: E402
from core.sqlite_store import SqliteStore                              # noqa: E402
from core.validation import ValidationError                            # noqa: E402

D = date(2026, 12, 10)


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(); self.addCleanup(self._t.cleanup)
        self.dir = Path(self._t.name)
        self.store = SqliteStore(self.dir / "u.db")
        self.store.upsert_employee("UMGR0001", "Maria Keller", "maria@example.com", "Eng", True)
        self.store.upsert_employee("UANN0001", "Ann Lee", "ann@example.com", "Platform")
        self.store.upsert_employee("UBOB0001", "Bob Ray", "bob@example.com", "Platform")
        self.store.upsert_employee("UBOB0002", "Bob Ray", "bob2@example.com", "Cloud")      # same name on purpose
        self.store.create_project("Edge Gateway")

    def csv(self, text, name="in.csv", encoding="utf-8"):
        p = self.dir / name
        p.write_bytes(text.encode(encoding))
        return p


class ImporterTests(Base):
    def test_parse_due_formats(self):
        for text, expected in [("2026-12-31", D.replace(month=12, day=31)), ("31.12.2026", date(2026, 12, 31)),
                               ("31/12/2026", date(2026, 12, 31)), ("31 Dec 2026", date(2026, 12, 31)),
                               ("Dec 31, 2026", date(2026, 12, 31)), ("", None), ("  ", None)]:
            self.assertEqual(parse_due(text), expected, text)
        with self.assertRaises(ValidationError):
            parse_due("next friday")

    def test_import_cleans_resolves_people_and_reports_errors(self):
        path = self.csv(
            "Assignee,Task,Project,Details,Deadline,Prio\n"
            "UANN0001,  Fix   login bug ,Edge Gateway,Details here,31.12.2026,P1\n"
            "ann@example.com,Write docs,edge gateway,,2026-12-20,\n"
            "Maria Keller,Plan sprint,,,,low\n"
            "Bob Ray,Ambiguous person,,,,\n"
            "Nobody Here,Unknown person,,,,\n"
            "UANN0001,x,,,,\n"
            "UANN0001,Bad date,,,someday,\n"
            "UANN0001,Bad priority,,,,whenever\n"
            "UANN0001,Bad project,No Such Project,,,\n"
            ",,,,,\n")
        r = import_assignments(self.store, path, created_by="UMGR0001")
        self.assertEqual((r.rows, len(r.created), len(r.errors), r.duplicates), (9, 3, 6, 0))
        by_title = {a.title: a for a in self.store.list_assignments()}
        fix = by_title["Fix login bug"]
        self.assertEqual((fix.employee_id, fix.project_name, fix.priority, fix.due_date, fix.description, fix.created_by),
                         ("UANN0001", "Edge Gateway", "urgent", date(2026, 12, 31), "Details here", "UMGR0001"))
        self.assertEqual(by_title["Write docs"].priority, "medium")
        self.assertEqual(by_title["Plan sprint"].employee_id, "UMGR0001")
        messages = {row: msg for row, msg in r.errors}
        self.assertIn("several people", messages[5]); self.assertIn("Unknown employee", messages[6])
        self.assertIn("few words", messages[7]); self.assertIn("Cannot read the date", messages[8])
        self.assertIn("Unknown priority", messages[9]); self.assertIn("Unknown project", messages[10])

    def test_import_is_idempotent_and_dedupes_within_file(self):
        path = self.csv("employee,title\nUANN0001,Same task\nUANN0001,same TASK\nUBOB0001,Same task\n")
        first = import_assignments(self.store, path)
        self.assertEqual((len(first.created), first.duplicates), (2, 1))
        second = import_assignments(self.store, path)
        self.assertEqual((len(second.created), second.duplicates), (0, 3))
        self.assertEqual(len(self.store.list_assignments()), 2)

    def test_dry_run_changes_nothing_and_create_projects(self):
        path = self.csv("employee;title;project\nUANN0001;New work;Brand New Project\n")          # semicolon separated
        r = import_assignments(self.store, path, dry_run=True, create_projects=True)
        self.assertEqual((len(r.created), r.projects_created), (1, ["Brand New Project"]))
        self.assertEqual((self.store.list_assignments(), [p.name for p in self.store.list_projects()]), ([], ["Edge Gateway"]))
        r = import_assignments(self.store, path, create_projects=True)
        self.assertEqual(self.store.list_assignments()[0].project_name, "Brand New Project")
        self.assertFalse(import_assignments(self.store, self.csv("employee,title,project\nUANN0001,Other,Zzz\n", "b.csv")).ok)

    def test_encodings_and_bad_files(self):
        r = import_assignments(self.store, self.csv("employee,title\nUANN0001,Prüfung der Größe\n", encoding="cp1252"))
        self.assertEqual(r.created[0].title, "Prüfung der Größe")
        r = import_assignments(self.store, self.csv("\ufeffemployee,title\nUANN0001,BOM file task\n", "bom.csv", "utf-8"))
        self.assertEqual(len(r.created), 1)
        with self.assertRaises(ValidationError):
            import_assignments(self.store, self.csv("foo,bar\n1,2\n", "bad.csv"))
        with self.assertRaises(FileNotFoundError):
            import_assignments(self.store, self.dir / "missing.csv")
        r = import_assignments(self.store, io.StringIO("employee,title\nUANN0001,From a stream\n"))
        self.assertEqual(len(r.created), 1)


class FakeSlack:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def users_list(self, limit=200, cursor=None):
        self.calls.append(cursor)
        i = 0 if cursor is None else int(cursor)
        return {"members": self.pages[i], "response_metadata": {"next_cursor": str(i + 1) if i + 1 < len(self.pages) else ""}}


class SlackSyncTests(Base):
    def test_sync_pages_filters_and_updates(self):
        m = lambda uid, name, **kw: {"id": uid, "name": name.lower(), "profile": {"real_name": name, "email": f"{name.split()[0].lower()}@corp.com"}, **kw}
        client = FakeSlack([[m("UNEW0001", "Nina New"), {"id": "USLACKBOT", "name": "slackbot"}, m("UBOT0001", "Robo", is_bot=True)],
                            [m("UANN0001", "Ann Lee-Smith"), m("UBOB0001", "Bob Ray", deleted=True), m("UGONE001", "Gone Guy", deleted=True),
                             m("UMGR0002", "Mia Manager")]])
        r = sync_users(client, self.store, manager_ids=("UMGR0002",))
        self.assertEqual(client.calls, [None, "1"])                              # followed the pagination cursor
        self.assertEqual((r.created, r.updated, r.deactivated, r.skipped), (2, 1, 1, 3))
        self.assertEqual(self.store.get_employee("UANN0001").name, "Ann Lee-Smith")
        self.assertEqual(self.store.get_employee("UNEW0001").email, "nina@corp.com")
        self.assertFalse(self.store.get_employee("UBOB0001").active)
        self.assertTrue(self.store.get_employee("UMGR0002").is_manager)
        self.assertIsNone(self.store.get_employee("UBOT0001")); self.assertIsNone(self.store.get_employee("UGONE001"))
        self.store.set_active("UBOB0001", True)
        sync_users(FakeSlack([[m("UBOB0001", "Bob Ray")]]), self.store)
        self.assertTrue(self.store.get_employee("UBOB0001").active)               # still present in Slack: left as the manager set it
        self.store.set_active("UANN0001", False)
        sync_users(FakeSlack([[m("UANN0001", "Ann Lee-Smith")]]), self.store)
        self.assertFalse(self.store.get_employee("UANN0001").active)


class ManageCliTests(Base):
    def setUp(self):
        super().setUp()
        self.settings = Settings(store_backend="sqlite", database_path=str(self.dir / "u.db"), timezone="UTC")

    def run_cli(self, *args, **injected):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = manage.main(list(args), store=self.store, settings=self.settings, **injected)
        return code, out.getvalue()

    def test_create_manager_flow(self):
        pw = iter(["correct horse battery", "correct horse battery"])
        code, out = self.run_cli("create-manager", "--slack-id", "UNEWBOSS1", "--name", "New Boss", "--username", "newboss",
                                 getpass_fn=lambda prompt: next(pw))
        self.assertEqual(code, 0); self.assertIn("newboss", out)
        self.assertIsNotNone(self.store.authenticate("newboss", "correct horse battery"))
        pw = iter(["correct horse battery", "different"])
        code, out = self.run_cli("create-manager", "--slack-id", "UX000001", "--username", "xx1", getpass_fn=lambda p: next(pw))
        self.assertEqual(code, 1); self.assertIn("do not match", out)

    def test_create_manager_from_env_and_validation_errors(self):
        with mock.patch.dict(os.environ, {"BOT_PW": "correct horse battery"}):
            self.assertEqual(self.run_cli("create-manager", "--slack-id", "UENV0001", "--username", "envboss", "--password-env", "BOT_PW")[0], 0)
        with mock.patch.dict(os.environ, {"BOT_PW": "short"}):
            code, out = self.run_cli("create-manager", "--slack-id", "UENV0002", "--username", "envboss2", "--password-env", "BOT_PW")
        self.assertEqual(code, 1); self.assertIn("at least 10", out)

    def test_set_password_and_listing(self):
        self.store.set_manager_credentials("UMGR0001", "maria", "original password 1")
        pw = iter(["a brand new password", "a brand new password"])
        self.assertEqual(self.run_cli("set-password", "--username", "maria", getpass_fn=lambda p: next(pw))[0], 0)
        self.assertIsNone(self.store.authenticate("maria", "original password 1"))
        self.assertEqual(self.run_cli("set-password", "--username", "ghost", getpass_fn=lambda p: "x")[0], 1)
        out = self.run_cli("list-employees")[1]
        self.assertIn("Maria Keller", out); self.assertIn("manager", out)

    def test_activate_deactivate_set_manager(self):
        self.assertEqual(self.run_cli("deactivate", "UANN0001")[0], 0)
        self.assertFalse(self.store.get_employee("UANN0001").active)
        self.assertEqual(self.run_cli("activate", "UANN0001")[0], 0)
        self.assertEqual(self.run_cli("deactivate", "UNOBODY")[0], 1)
        self.run_cli("set-manager", "UANN0001"); self.assertTrue(self.store.get_employee("UANN0001").is_manager)
        self.run_cli("set-manager", "UANN0001", "--off"); self.assertFalse(self.store.get_employee("UANN0001").is_manager)

    def test_import_command_exit_codes(self):
        good = self.csv("employee,title\nUANN0001,A real task\n")
        code, out = self.run_cli("import-assignments", str(good), "--dry-run")
        self.assertEqual(code, 0); self.assertIn("Would create 1", out); self.assertEqual(self.store.list_assignments(), [])
        bad = self.csv("employee,title\nNOBODY,Task here\n", "bad.csv")
        code, out = self.run_cli("import-assignments", str(bad))
        self.assertEqual(code, 1); self.assertIn("row 2: Unknown employee", out)
        self.assertEqual(self.run_cli("import-assignments", str(self.dir / "nope.csv"))[0], 1)

    def test_seed_backup_purge_stats(self):
        fresh = SqliteStore(self.dir / "fresh.db")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(manage.main(["seed-demo"], store=fresh, settings=self.settings), 0)
            self.assertEqual(manage.main(["seed-demo"], store=fresh, settings=self.settings), 1)             # refuses non-empty DB
        self.assertIn("manager / manager-demo-123", out.getvalue())
        code, out = self.run_cli("backup", "--dir", str(self.dir / "bk"))
        self.assertEqual(code, 0); self.assertEqual(len(list((self.dir / "bk").glob("*.db"))), 1)
        self.assertEqual(self.run_cli("purge", "--older-than-days", "30")[0], 1)                             # needs --yes
        self.assertEqual(self.run_cli("purge", "--older-than-days", "30", "--yes")[0], 0)
        self.assertIn("employees", self.run_cli("stats")[1])
        code, out = self.run_cli("init-db"); self.assertRegex(out, r"schema version \d+")

    def test_refuses_memory_backend(self):
        with self.assertRaises(SystemExit):
            manage.main(["stats"], settings=Settings(store_backend="memory"))


if __name__ == "__main__":
    unittest.main()
