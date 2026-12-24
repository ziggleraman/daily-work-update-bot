"""Slack handlers exercised with simulated Slack events (no Slack connection needed)."""
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot import blocks as B                                           # noqa: E402
from tests.helpers import TODAY, make_env, select_value, text_value, validate_view   # noqa: E402


def update_view(yesterday="Reviewed PRs", today="Write tests", assignments=(), blockers="", severity="medium",
                day=TODAY):
    values = {"yesterday": text_value(yesterday), "today": text_value(today),
              "blockers": text_value(blockers), "severity": select_value(severity),
              "assignments": {"value": {"type": "multi_static_select",
                                        "selected_options": [{"value": str(a)} for a in assignments]}}}
    return {"private_metadata": day.isoformat(), "state": {"values": values}}


class HandlerTests(unittest.TestCase):
    def setUp(self):
        self.app, self.client, self.store, self.deps = make_env()

    def call(self, kind, key, **kw):
        if kind != "event":                              # Bolt gives events no ack(); everything else must ack
            kw.setdefault("ack", MagicMock())
        kw.setdefault("client", self.client)
        self.app.handlers[(kind, key)](**kw)
        return kw.get("ack")

    # ---------------------------------------------------------------- registration
    def test_everything_is_registered(self):
        keys = set(self.app.handlers)
        for k in [("command", "/update"), ("command", "/mytasks"), ("command", "/team"), ("command", "/assign"),
                  ("command", "/updatehelp"), ("view", B.CB_UPDATE), ("view", B.CB_PROGRESS), ("view", B.CB_ASSIGN),
                  ("action", B.ACT_OPEN_UPDATE), ("action", B.ACT_OPEN_PROGRESS), ("action", B.ACT_OPEN_ASSIGN),
                  ("action", B.ACT_RESOLVE_BLOCKER), ("action", B.ACT_OPEN_DASHBOARD),
                  ("event", "app_home_opened"), ("event", "message")]:
            self.assertIn(k, keys)

    # ---------------------------------------------------------------- /update
    def test_update_command_opens_valid_modal_and_registers_new_user(self):
        ack = self.call("command", "/update", body={"user_id": "UNEW0001", "trigger_id": "T1"})
        ack.assert_called_once()
        view = self.client.views_open.call_args.kwargs["view"]
        self.assertEqual(self.client.views_open.call_args.kwargs["trigger_id"], "T1")
        self.assertEqual(validate_view(view), [])
        self.assertEqual(self.store.get_employee("UNEW0001").name, "New Person")      # created from Slack profile

    def test_update_modal_prefills_todays_existing_update(self):
        self.call("command", "/update", body={"user_id": "U0000001", "trigger_id": "T"})
        view = self.client.views_open.call_args.kwargs["view"]
        self.assertEqual(view["blocks"][2]["element"]["initial_value"], "Implement reconnect logic and unit tests")

    def test_users_info_failure_falls_back_to_id(self):
        self.client.users_info.side_effect = Exception("missing_scope")
        self.call("command", "/update", body={"user_id": "UNEW0002", "trigger_id": "T"})
        self.assertEqual(self.store.get_employee("UNEW0002").name, "UNEW0002")

    # ---------------------------------------------------------------- submit update
    def test_submit_update_saves_confirms_and_refreshes_home(self):
        self.client.users_info.return_value["user"]["real_name"] = "Eve New"
        ack = self.call("view", B.CB_UPDATE, body={"user": {"id": "UEVE00001"}},
                        view=update_view("Did A", "Do B", assignments=[]))
        ack.assert_called_once_with()
        u = self.store.get_update("UEVE00001", TODAY)
        self.assertEqual((u.yesterday, u.today, u.blockers), ("Did A", "Do B", ""))
        sent = [c.kwargs for c in self.client.chat_postMessage.call_args_list]
        self.assertEqual([s["channel"] for s in sent], ["UEVE00001"])                  # only the confirmation
        self.client.views_publish.assert_called()

    def test_submit_with_blocker_notifies_managers_and_creates_blocker(self):
        self.call("view", B.CB_UPDATE, body={"user": {"id": "U0000006"}},
                  view=update_view(blockers="Need staging credentials", severity="high", assignments=[8]))
        b = [x for x in self.store.list_blockers() if x.employee_id == "U0000006"]
        self.assertEqual((len(b), b[0].severity, b[0].text), (1, "high", "Need staging credentials"))
        channels = [c.kwargs["channel"] for c in self.client.chat_postMessage.call_args_list]
        self.assertIn("UMGR0001", channels); self.assertIn("U0000006", channels)
        alert = next(c.kwargs for c in self.client.chat_postMessage.call_args_list if c.kwargs["channel"] == "UMGR0001")
        self.assertIn("Need staging credentials", str(alert["blocks"]))

    def test_invalid_update_returns_errors_and_saves_nothing(self):
        ack = self.call("view", B.CB_UPDATE, body={"user": {"id": "U0000005"}}, view=update_view("", "  "))
        kwargs = ack.call_args.kwargs
        self.assertEqual(kwargs["response_action"], "errors")
        self.assertEqual(set(kwargs["errors"]), {"yesterday", "today"})
        self.assertIsNone(self.store.get_update("U0000005", TODAY))
        self.client.chat_postMessage.assert_not_called()

    def test_resubmitting_replaces_the_update(self):
        for text in ("first", "second"):
            self.call("view", B.CB_UPDATE, body={"user": {"id": "U0000005"}}, view=update_view("yesterday ok", text))
        self.assertEqual(self.store.get_update("U0000005", TODAY).today, "second")
        self.assertEqual(len(self.store.list_updates(day=TODAY, employee_id="U0000005")), 1)

    def test_resubmitting_without_blocker_clears_it(self):
        self.call("view", B.CB_UPDATE, body={"user": {"id": "U0000006"}}, view=update_view(blockers="stuck"))
        self.call("view", B.CB_UPDATE, body={"user": {"id": "U0000006"}}, view=update_view(blockers=""))
        self.assertEqual([b for b in self.store.list_blockers() if b.employee_id == "U0000006"], [])

    def test_slack_failure_to_dm_does_not_lose_the_update(self):
        self.client.chat_postMessage.side_effect = Exception("channel_not_found")
        self.call("view", B.CB_UPDATE, body={"user": {"id": "U0000005"}}, view=update_view(blockers="help"))
        self.assertIsNotNone(self.store.get_update("U0000005", TODAY))

    # ---------------------------------------------------------------- progress
    def progress_view(self, aid, pct="90", status="in_progress", note=""):
        return {"private_metadata": str(aid), "state": {"values": {
            "progress": select_value(pct), "status": select_value(status), "note": text_value(note)}}}

    def test_progress_update_by_owner(self):
        self.call("view", B.CB_PROGRESS, body={"user": {"id": "U0000001"}}, view=self.progress_view(1, "75"))
        a = self.store.get_assignment(1)
        self.assertEqual((a.progress, a.status), (75, "in_progress"))
        self.call("view", B.CB_PROGRESS, body={"user": {"id": "U0000001"}}, view=self.progress_view(1, "100", "in_progress"))
        self.assertEqual(self.store.get_assignment(1).status, "done")

    def test_progress_update_by_someone_else_is_ignored_but_manager_may(self):
        self.call("view", B.CB_PROGRESS, body={"user": {"id": "U0000002"}}, view=self.progress_view(1, "99"))
        self.assertEqual(self.store.get_assignment(1).progress, 60)
        self.call("view", B.CB_PROGRESS, body={"user": {"id": "UMGR0001"}}, view=self.progress_view(1, "65"))
        self.assertEqual(self.store.get_assignment(1).progress, 65)

    def test_progress_button_permission(self):
        self.call("action", B.ACT_OPEN_PROGRESS, body={"user": {"id": "U0000002"}, "trigger_id": "T"}, action={"value": "1"})
        self.assertIn("Not allowed", str(self.client.views_open.call_args.kwargs["view"]))
        self.call("action", B.ACT_OPEN_PROGRESS, body={"user": {"id": "U0000001"}, "trigger_id": "T"}, action={"value": "1"})
        self.assertEqual(self.client.views_open.call_args.kwargs["view"]["callback_id"], B.CB_PROGRESS)
        self.call("action", B.ACT_OPEN_PROGRESS, body={"user": {"id": "U0000001"}, "trigger_id": "T"}, action={"value": "999"})
        self.assertIn("Not found", str(self.client.views_open.call_args.kwargs["view"]))

    # ---------------------------------------------------------------- manager features
    def assign_view(self, assignee="U0000005", title="Review the deployment plan", due="2026-12-20", project="1"):
        values = {"assignee": {"value": {"type": "users_select", "selected_user": assignee}},
                  "title": text_value(title), "description": text_value("details"),
                  "due": {"value": {"type": "datepicker", "selected_date": due}},
                  "priority": select_value("high"), "project": select_value(project)}
        return {"state": {"values": values}}

    def test_manager_assigns_work(self):
        before = len(self.store.list_assignments("U0000005"))
        self.call("view", B.CB_ASSIGN, body={"user": {"id": "UMGR0001"}}, view=self.assign_view())
        mine = self.store.list_assignments("U0000005")
        self.assertEqual(len(mine), before + 1)
        new = max(mine, key=lambda a: a.id)
        self.assertEqual((new.title, new.due_date, new.priority, new.project_id, new.created_by),
                         ("Review the deployment plan", date(2026, 12, 20), "high", 1, "UMGR0001"))
        channels = [c.kwargs["channel"] for c in self.client.chat_postMessage.call_args_list]
        self.assertIn("U0000005", channels)                                           # assignee is notified

    def test_employee_cannot_assign_work(self):
        before = len(self.store.list_assignments())
        self.call("view", B.CB_ASSIGN, body={"user": {"id": "U0000001"}}, view=self.assign_view())
        self.assertEqual(len(self.store.list_assignments()), before)
        self.call("command", "/assign", body={"user_id": "U0000001", "trigger_id": "T"}, respond=(r := MagicMock()))
        self.assertIn("Only managers", r.call_args.kwargs["text"])
        self.client.views_open.assert_not_called()

    def test_assign_without_title_shows_error(self):
        ack = self.call("view", B.CB_ASSIGN, body={"user": {"id": "UMGR0001"}}, view=self.assign_view(title="  "))
        self.assertEqual(ack.call_args.kwargs["response_action"], "errors")

    def test_assign_command_opens_modal_for_manager(self):
        self.call("command", "/assign", body={"user_id": "UMGR0001", "trigger_id": "T"}, respond=MagicMock())
        view = self.client.views_open.call_args.kwargs["view"]
        self.assertEqual(validate_view(view), []); self.assertEqual(view["callback_id"], B.CB_ASSIGN)

    def test_team_command_manager_only(self):
        r = MagicMock()
        self.call("command", "/team", body={"user_id": "U0000001"}, respond=r)
        self.assertIn("Only managers", r.call_args.kwargs["text"])
        r = MagicMock()
        self.call("command", "/team", body={"user_id": "UMGR0001"}, respond=r)
        self.assertIn("Team status", str(r.call_args))
        self.assertIn("Meera Iyer", str(r.call_args.kwargs["blocks"]))                # still missing today

    def test_resolve_blocker_button(self):
        blocker = self.store.list_blockers()[0]
        total = len(self.store.list_blockers())
        self.call("action", B.ACT_RESOLVE_BLOCKER, body={"user": {"id": "U0000001"}}, action={"value": str(blocker.id)})
        self.assertEqual(len(self.store.list_blockers()), total)                      # employee: ignored
        self.call("action", B.ACT_RESOLVE_BLOCKER, body={"user": {"id": "UMGR0001"}}, action={"value": str(blocker.id)})
        self.assertEqual(len(self.store.list_blockers()), total - 1)
        self.assertNotIn(blocker.id, [b.id for b in self.store.list_blockers()])

    def test_manager_ids_from_settings_are_promoted(self):
        app, client, store, deps = make_env(manager_ids=("UBOSS0001",))
        app.handlers[("command", "/team")](ack=MagicMock(), body={"user_id": "UBOSS0001"}, client=client, respond=(r := MagicMock()))
        self.assertTrue(store.get_employee("UBOSS0001").is_manager)
        self.assertIn("Team status", str(r.call_args))

    # ---------------------------------------------------------------- mytasks, home, messages
    def test_mytasks_and_help(self):
        r = MagicMock()
        self.call("command", "/mytasks", body={"user_id": "U0000001"}, respond=r)
        self.assertIn("MQTT reconnect", str(r.call_args.kwargs["blocks"]))
        r = MagicMock()
        self.call("command", "/updatehelp", body={"user_id": "U0000001"}, respond=r)
        self.assertNotIn("/assign", str(r.call_args))

    def test_home_tab(self):
        self.call("event", "app_home_opened", event={"user": "U0000001", "tab": "home"})
        home = self.client.views_publish.call_args.kwargs["view"]
        self.assertEqual((home["type"], validate_view(home)), ("home", []))
        self.assertNotIn("Team overview", str(home))
        self.call("event", "app_home_opened", event={"user": "UMGR0001"})
        self.assertIn("Team overview", str(self.client.views_publish.call_args.kwargs["view"]))
        self.client.views_publish.reset_mock()
        self.call("event", "app_home_opened", event={"user": "U0000001", "tab": "messages"})
        self.client.views_publish.assert_not_called()

    def test_home_publish_failure_is_swallowed(self):
        self.client.views_publish.side_effect = Exception("boom")
        self.call("event", "app_home_opened", event={"user": "U0000001"})

    def test_direct_message_replies_but_ignores_bots_and_channels(self):
        for event in ({"channel_type": "channel", "user": "U0000001"},
                      {"channel_type": "im", "user": "U0000001", "bot_id": "B1"},
                      {"channel_type": "im", "user": "U0000001", "subtype": "message_changed"}):
            self.call("event", "message", event=event)
        self.client.chat_postMessage.assert_not_called()
        self.call("event", "message", event={"channel_type": "im", "channel": "D1", "user": "U0000001"})
        blocks = self.client.chat_postMessage.call_args.kwargs["blocks"]
        from tests.helpers import validate_blocks
        self.assertEqual(validate_blocks(blocks), [])


if __name__ == "__main__":
    unittest.main()
