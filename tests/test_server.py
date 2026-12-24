"""Combined server, settings parsing, production hardening and the Slack manifests."""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot.runtime import has_manager_login, start_scheduler           # noqa: E402
from config import Settings                                          # noqa: E402
from core.memory_store import MemoryStore                            # noqa: E402
from core.sqlite_store import SqliteStore                            # noqa: E402
from server import create_server                                     # noqa: E402
from tests.helpers import make_env                                   # noqa: E402
from web import create_app                                           # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TOKEN = re.compile(r'name="_csrf" value="([^"]+)"')
STRONG = "a-long-random-secret-key-for-tests-123"


class FakeSlackHandler:
    def __init__(self):
        self.calls = []

    def handle(self, req):
        self.calls.append((req.path, req.get_data()))
        return "slack-ok"


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.store = MemoryStore.with_demo_data(Settings().today())
        self.handler = FakeSlackHandler()
        self.app = create_server(Settings(secret_key=STRONG), self.store, slack_handler=self.handler, testing=True)
        self.c = self.app.test_client()

    def test_health_check(self):
        r = self.c.get("/healthz")
        self.assertEqual((r.status_code, r.get_json()), (200, {"status": "ok", "database": "ok"}))
        broken = MemoryStore(); broken.list_employees = mock.Mock(side_effect=RuntimeError("db gone"))
        r = create_server(Settings(), broken, slack_handler=self.handler, testing=True).test_client().get("/healthz")
        self.assertEqual((r.status_code, r.get_json()["status"]), (503, "error"))

    def test_slack_endpoint_is_reachable_without_csrf_but_nothing_else_is(self):
        r = self.c.post("/slack/events", data=b"token=x&command=%2Fupdate", headers={"X-Slack-Signature": "v0=abc"})
        self.assertEqual((r.status_code, r.data), (200, b"slack-ok"))
        self.assertEqual(self.handler.calls[0][0], "/slack/events")
        self.assertEqual(self.c.get("/slack/events").status_code, 405)                       # POST only
        self.assertEqual(self.c.post("/login", data={"username": "manager", "password": "x"}).status_code, 400)   # still CSRF-protected
        self.assertEqual(self.c.post("/projects", data={"name": "x"}).status_code, 400)

    def test_dashboard_only_mode_without_slack_token(self):
        app = create_server(Settings(secret_key=STRONG), MemoryStore(), testing=True)
        self.assertNotIn("slack_events", app.view_functions)
        self.assertEqual(app.test_client().post("/slack/events").status_code, 400)           # not routed: falls to CSRF/404 handling
        self.assertEqual(app.test_client().get("/healthz").status_code, 200)

    def test_http_mode_requires_a_signing_secret(self):
        with self.assertRaises(RuntimeError) as cm:
            create_server(Settings(slack_bot_token="xoxb-test", slack_signing_secret=""), MemoryStore(), testing=True)
        self.assertIn("SLACK_SIGNING_SECRET", str(cm.exception))


class HardeningTests(unittest.TestCase):
    def test_production_refuses_weak_secret_keys(self):
        for key in ("dev-only-change-me", "short", "change-me-to-a-long-string"):
            with self.assertRaises(RuntimeError):
                create_app(MemoryStore(), Settings(environment="production", secret_key=key))
        create_app(MemoryStore(), Settings(environment="production", secret_key=STRONG))     # strong key: fine
        create_app(MemoryStore(), Settings(environment="development"))                       # dev: only a warning

    def login(self, c, pw="manager-demo-123", ip=None):
        h = {"X-Forwarded-For": ip} if ip else {}
        tok = TOKEN.search(c.get("/login", headers=h).data.decode()).group(1)
        return c.post("/login", data={"username": "manager", "password": pw, "_csrf": tok}, headers=h)

    def test_secure_cookie_only_over_https(self):
        for base, secure in (("https://bot.example.com", True), ("http://localhost:5000", False)):
            store = MemoryStore.with_demo_data(Settings().today())
            c = create_app(store, Settings(secret_key=STRONG, web_base_url=base), testing=True).test_client()
            cookie = self.login(c).headers.get("Set-Cookie", "")
            self.assertEqual("Secure" in cookie, secure, base)
            self.assertIn("HttpOnly", cookie); self.assertIn("SameSite=Lax", cookie)

    def test_lockout_is_per_client_ip_behind_a_trusted_proxy(self):
        from web import auth
        auth._failures.clear()
        store = MemoryStore.with_demo_data(Settings().today())
        c = create_app(store, Settings(secret_key=STRONG, trust_proxy=True), testing=True).test_client()
        for _ in range(5):
            self.login(c, pw="wrong-password", ip="10.0.0.1")
        self.assertEqual(self.login(c, pw="wrong-password", ip="10.0.0.1").status_code, 429)   # attacker locked out
        self.assertEqual(self.login(c, ip="10.0.0.2").status_code, 302)                         # a colleague is not
        auth._failures.clear()


class SettingsTests(unittest.TestCase):
    def env(self, **kv):
        with mock.patch.dict(os.environ, kv, clear=True):
            return Settings.from_env()

    def test_defaults(self):
        s = self.env()
        self.assertEqual((s.store_backend, s.host, s.port, s.environment, s.trust_proxy, s.scheduler_enabled, s.workdays),
                         ("sqlite", "127.0.0.1", 5000, "development", False, True, (0, 1, 2, 3, 4)))
        self.assertEqual((s.reminder_time, s.followup_time, s.summary_time), ("09:30", "11:30", "12:00"))

    def test_parsing_and_forgiving_defaults(self):
        s = self.env(PORT="8080", TRUST_PROXY="Yes", SCHEDULER_ENABLED="off", REMINDER_TIME="8:05", WORKDAYS="6, 0 ,x,9",
                     MANAGER_SLACK_IDS=" U1 , U2,,", APP_ENV="Production", WEB_BASE_URL="https://x.example.com/")
        self.assertEqual((s.port, s.trust_proxy, s.scheduler_enabled, s.reminder_time, s.workdays), (8080, True, False, "08:05", (0, 6)))
        self.assertEqual((s.manager_ids, s.is_production, s.https, s.web_base_url), (("U1", "U2"), True, True, "https://x.example.com"))
        bad = self.env(PORT="banana", REMINDER_TIME="25:99", SUMMARY_TIME="noon", WORKDAYS="", SCHEDULER_ENABLED="maybe")
        self.assertEqual((bad.port, bad.reminder_time, bad.summary_time, bad.workdays, bad.scheduler_enabled),
                         (5000, "09:30", "12:00", (0, 1, 2, 3, 4), True))
        self.assertEqual(self.env(PORT="70000").port, 5000)

    def test_unknown_time_zone_falls_back_to_utc_instead_of_crashing(self):
        from datetime import datetime, timezone
        from core.clock import zone
        with self.assertLogs("core.clock", level="WARNING") as logs:
            z = zone("Mars/Olympus_Mons")
        self.assertIs(z, timezone.utc); self.assertIn("tzdata", logs.output[0])
        s = Settings(timezone="Not/AZone")
        self.assertEqual(s.today(), datetime.now(timezone.utc).date())
        self.assertEqual(zone("Europe/Berlin").key, "Europe/Berlin")

    def test_runtime_helpers(self):
        s = MemoryStore()
        s.upsert_employee("UBOSS001", "Boss", is_manager=True)
        self.assertFalse(has_manager_login(s))                            # manager flag alone is not a web login
        s.set_manager_credentials("UBOSS001", "boss", "correct horse battery")
        self.assertTrue(has_manager_login(s))
        self.assertIsNone(start_scheduler(Settings(scheduler_enabled=False), s, mock.MagicMock()))
        sched = start_scheduler(Settings(scheduler_enabled=True), s, mock.MagicMock())
        self.assertTrue(sched.stop_event is not None and not sched.stop_event.is_set())
        sched.stop()


class ManifestTests(unittest.TestCase):
    """The Slack manifests must request exactly what the code implements."""

    @classmethod
    def setUpClass(cls):
        app, *_ = make_env()
        cls.commands = {k for kind, k in app.handlers if kind == "command"}
        cls.events = {k for kind, k in app.handlers if kind == "event"}
        cls.socket = yaml.safe_load((ROOT / "slack_app_manifest.yaml").read_text())
        cls.http = yaml.safe_load((ROOT / "slack_app_manifest_http.yaml").read_text())

    def test_commands_match_the_code_exactly(self):
        for m in (self.socket, self.http):
            declared = {c["command"] for c in m["features"]["slash_commands"]}
            self.assertEqual(declared, self.commands)
            for c in m["features"]["slash_commands"]:
                self.assertLessEqual(len(c["command"]), 32); self.assertTrue(c["description"])
                self.assertEqual(c["command"], c["command"].lower())

    def test_scopes_and_events_cover_what_the_code_uses(self):
        for m in (self.socket, self.http):
            scopes = set(m["oauth_config"]["scopes"]["bot"])
            self.assertTrue({"commands", "chat:write", "im:write", "im:history", "users:read", "users:read.email"} <= scopes)
            self.assertEqual(set(m["settings"]["event_subscriptions"]["bot_events"]), {"app_home_opened", "message.im"})
            self.assertEqual({"app_home_opened", "message"}, self.events)
            self.assertTrue(m["settings"]["interactivity"]["is_enabled"])
            self.assertTrue(m["features"]["app_home"]["home_tab_enabled"])
            self.assertLessEqual(len(m["display_information"]["name"]), 35)
            self.assertLessEqual(len(m["display_information"]["description"]), 140)

    def test_modes_differ_only_where_they_should(self):
        self.assertTrue(self.socket["settings"]["socket_mode_enabled"])
        self.assertFalse(self.http["settings"]["socket_mode_enabled"])
        self.assertTrue(all("url" not in c for c in self.socket["features"]["slash_commands"]))
        urls = {c["url"] for c in self.http["features"]["slash_commands"]}
        urls |= {self.http["settings"]["event_subscriptions"]["request_url"], self.http["settings"]["interactivity"]["request_url"]}
        self.assertEqual(urls, {"https://YOUR-PUBLIC-HOST/slack/events"})              # one endpoint serves everything

    def test_env_example_documents_every_setting(self):
        text = (ROOT / ".env.example").read_text()
        for var in ("SLACK_BOT_TOKEN", "SLACK_APP_TOKEN", "SLACK_SIGNING_SECRET", "MANAGER_SLACK_IDS", "FLASK_SECRET_KEY",
                    "WEB_BASE_URL", "TIMEZONE", "STORE_BACKEND", "DATABASE_PATH", "REMINDER_TIME", "FOLLOWUP_TIME",
                    "SUMMARY_TIME", "WORKDAYS", "SCHEDULER_ENABLED", "APP_ENV", "HOST", "PORT", "TRUST_PROXY", "LOG_LEVEL"):
            self.assertRegex(text, rf"(?m)^{var}=", var)

    def test_ci_workflow_and_gitignore(self):
        wf = yaml.safe_load((ROOT / ".github/workflows/tests.yml").read_text())
        self.assertIn("unittest", str(wf)); self.assertIn("requirements-dev.txt", str(wf))
        ignore = (ROOT / ".gitignore").read_text().split()
        for must in (".env", "data/*.db", "logs/", "__pycache__/"):
            self.assertIn(must, ignore)


if __name__ == "__main__":
    unittest.main()
