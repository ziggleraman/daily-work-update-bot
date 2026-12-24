"""Manager dashboard: sign-in, security, pages and actions."""
import re
import sys
import unittest
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import Settings                       # noqa: E402
from core.memory_store import MemoryStore         # noqa: E402
from web import auth, create_app                  # noqa: E402

TOKEN = re.compile(r'name="_csrf" value="([^"]+)"')


class WebBase(unittest.TestCase):
    def setUp(self):
        auth._failures.clear()
        self.settings = Settings(timezone="UTC")
        self.store = MemoryStore.with_demo_data(self.settings.today())
        self.app = create_app(self.store, self.settings, testing=True)
        self.c = self.app.test_client()

    def token(self, path="/login"):
        return TOKEN.search(self.c.get(path).data.decode()).group(1)

    def login(self, user="manager", pw="manager-demo-123"):
        return self.c.post("/login", data={"username": user, "password": pw, "_csrf": self.token()})

    def post(self, path, data=None, page="/assignments/new"):
        data = dict(data or {})
        data["_csrf"] = self.token(page)
        return self.c.post(path, data=data, follow_redirects=False)

    def html(self, path):
        r = self.c.get(path, follow_redirects=True)
        self.assertEqual(r.status_code, 200, path)
        return r.data.decode()


class AuthTests(WebBase):
    def test_pages_require_login(self):
        for path in ("/", "/employees", "/updates", "/assignments", "/projects", "/blockers", "/assignments/new"):
            r = self.c.get(path)
            self.assertEqual(r.status_code, 302, path)
            self.assertTrue(r.headers["Location"].startswith("/login"))

    def test_login_success_and_logout(self):
        r = self.login()
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/"))
        self.assertIn("Overview", self.html("/"))
        self.assertEqual(self.post("/logout", page="/").status_code, 302)
        self.assertEqual(self.c.get("/").status_code, 302)

    def test_wrong_password_and_unknown_user(self):
        self.assertEqual(self.login(pw="nope").status_code, 401)
        self.assertEqual(self.login(user="ghost").status_code, 401)

    def test_employee_account_cannot_sign_in(self):
        self.store.add_manager_login("U0000001", "anika", "a-long-secret-pw")
        self.store.get_employee("U0000001").is_manager = False
        self.assertEqual(self.login("anika", "a-long-secret-pw").status_code, 401)

    def test_lockout_after_repeated_failures(self):
        for _ in range(5):
            self.assertEqual(self.login(pw="bad").status_code, 401)
        self.assertEqual(self.login(pw="bad").status_code, 429)
        self.assertEqual(self.login().status_code, 429)                    # even the right password is blocked while locked

    def test_open_redirect_is_blocked(self):
        for evil in ("//evil.example.com", "https://evil.example.com", "/\\evil.example.com"):
            r = self.c.post(f"/login?next={evil}", data={"username": "manager", "password": "manager-demo-123", "_csrf": self.token()})
            self.assertEqual(r.headers["Location"], "/", evil)
            self.c.post("/logout", data={"_csrf": self.token("/")})
        r = self.c.post("/login?next=/blockers", data={"username": "manager", "password": "manager-demo-123", "_csrf": self.token()})
        self.assertEqual(r.headers["Location"], "/blockers")

    def test_csrf_is_enforced(self):
        self.assertEqual(self.c.post("/login", data={"username": "manager", "password": "manager-demo-123"}).status_code, 400)
        self.assertEqual(self.c.post("/login", data={"username": "manager", "password": "manager-demo-123", "_csrf": "forged"}).status_code, 400)
        self.login()
        self.assertEqual(self.c.post("/projects", data={"name": "Sneaky"}).status_code, 400)
        self.assertNotIn("Sneaky", [p.name for p in self.store.list_projects()])

    def test_security_headers_and_no_inline_script(self):
        r = self.c.get("/login")
        self.assertIn("default-src 'self'", r.headers["Content-Security-Policy"])
        self.assertEqual(r.headers["X-Frame-Options"], "DENY")
        self.assertNotRegex(r.data.decode(), r"<script>[^<]")             # CSP forbids inline scripts


class PageTests(WebBase):
    def setUp(self):
        super().setUp()
        self.login()

    def test_all_pages_render(self):
        for path in ("/", "/employees", "/employees/U0000001", "/updates", "/updates?day=2026-01-01", "/assignments",
                     "/assignments?employee=U0000001&status=done", "/assignments/new", "/assignments/1", "/projects", "/blockers"):
            self.html(path)

    def test_unknown_pages_give_friendly_404(self):
        for path in ("/employees/NOPE", "/assignments/9999", "/nothing-here"):
            r = self.c.get(path)
            self.assertEqual(r.status_code, 404)
            self.assertIn("couldn", r.data.decode())

    def test_dashboard_shows_team_state(self):
        page = self.html("/")
        self.assertIn("4 / 6", page)                                         # 4 of 6 employees submitted
        self.assertIn("Meera Iyer", page)                                    # missing today
        self.assertIn("Chart library throws errors", page)                   # open blocker text

    def test_updates_filters(self):
        page = self.html(f"/updates?day={self.settings.today().isoformat()}&employee=U0000004")
        self.assertIn("Finished API docs", page); self.assertNotIn("Built CSV export endpoint", page)
        self.assertIn("Meera Iyer", self.html("/updates"))                   # listed under "No update yet"

    def test_user_text_is_escaped(self):
        self.store.upsert_employee("UXSS0001", "<script>alert(1)</script>", team="<b>t</b>")
        self.store.save_update("UXSS0001", self.settings.today(), "<img src=x onerror=alert(1)>", "ok today", [], "", "")
        for path in ("/", "/employees", "/updates", "/employees/UXSS0001"):
            page = self.html(path)
            self.assertNotIn("<script>alert(1)", page, path); self.assertNotIn("<img src=x", page, path)
        self.assertIn("&lt;script&gt;", self.html("/employees"))

    def test_theme_toggle_and_static_assets(self):
        self.assertIn('id="theme-toggle"', self.html("/"))
        with self.c.get("/static/theme.js") as r:
            self.assertEqual(r.status_code, 200)
        with self.c.get("/static/style.css") as r:
            css = r.data.decode()
        self.assertIn('[data-theme="dark"]', css); self.assertIn("#009999", css)


class ActionTests(WebBase):
    def setUp(self):
        super().setUp()
        self.login()

    def test_create_assignment(self):
        due = (self.settings.today() + timedelta(days=5)).isoformat()
        r = self.post("/assignments/new", {"title": "Prepare release notes", "employee": "U0000006", "project": "2",
                                           "description": "for v2", "due": due, "priority": "high"})
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/assignments"))
        a = max(self.store.list_assignments("U0000006"), key=lambda a: a.id)
        self.assertEqual((a.title, a.project_id, a.priority, a.created_by, a.status, a.progress),
                         ("Prepare release notes", 2, "high", "UMGR0001", "todo", 0))
        self.assertIn("Prepare release notes", self.html("/assignments"))

    def test_invalid_assignment_is_rejected_with_messages(self):
        before = len(self.store.list_assignments())
        r = self.post("/assignments/new", {"title": "x", "employee": "NOBODY", "priority": "extreme", "due": "31-31-2026"})
        self.assertEqual(r.status_code, 200)
        page = r.data.decode()
        for msg in ("task title", "who the task is for", "priority", "due date"):
            self.assertIn(msg, page)
        self.assertEqual(len(self.store.list_assignments()), before)

    def test_edit_assignment_reassign_and_complete(self):
        r = self.post("/assignments/1", {"title": "Implement MQTT reconnect logic", "employee": "U0000002", "status": "in_progress",
                                         "progress": "100", "priority": "urgent", "due": ""}, page="/assignments/1")
        self.assertEqual(r.status_code, 302)
        a = self.store.get_assignment(1)
        self.assertEqual((a.employee_id, a.status, a.progress, a.priority, a.due_date), ("U0000002", "done", 100, "urgent", None))

    def test_edit_validation(self):
        r = self.post("/assignments/1", {"title": "ok title", "employee": "U0000001", "status": "weird", "progress": "150",
                                         "priority": "low"}, page="/assignments/1")
        self.assertEqual(r.status_code, 200)
        self.assertIn("between 0 and 100", r.data.decode())
        self.assertEqual(self.store.get_assignment(1).progress, 60)
        r = self.post("/assignments/1", {"title": "ok title", "employee": "U0000001", "status": "todo", "progress": "abc",
                                         "priority": "low"}, page="/assignments/1")
        self.assertEqual(r.status_code, 200)

    def test_projects(self):
        self.assertEqual(self.post("/projects", {"name": "Quantum Router", "description": "R&D"}, page="/projects").status_code, 302)
        self.assertIn("Quantum Router", self.html("/projects"))
        dup = self.post("/projects", {"name": "quantum router"}, page="/projects")
        self.assertIn("already exists", dup.data.decode())
        self.assertIn("project name", self.post("/projects", {"name": " "}, page="/projects").data.decode())

    def test_resolve_blocker(self):
        blocker = self.store.list_blockers()[0]
        r = self.post(f"/blockers/{blocker.id}/resolve", {"back": "/"}, page="/blockers")
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/"))
        self.assertNotIn(blocker.id, [b.id for b in self.store.list_blockers()])
        self.assertEqual(self.post("/blockers/9999/resolve", page="/blockers").status_code, 404)
        r = self.post(f"/blockers/{blocker.id}/resolve", {"back": "//evil.example.com"}, page="/blockers")
        self.assertEqual(r.headers["Location"], "/")                          # unsafe 'back' replaced by a safe default


if __name__ == "__main__":
    unittest.main()
