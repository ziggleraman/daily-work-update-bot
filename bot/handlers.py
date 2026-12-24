"""Registers every Slack command, modal submission, button and event on a Bolt ``App``."""
from __future__ import annotations

import logging
from datetime import date

from core import validation as V

from . import blocks as B
from . import flows
from .deps import Deps, dm, identify, managers

log = logging.getLogger(__name__)


# ---------------------------------------------------------------- reading modal values
def _text(values: dict, block: str) -> str:
    return ((values.get(block, {}).get("value", {}) or {}).get("value") or "").strip()


def _select(values: dict, block: str) -> str:
    opt = (values.get(block, {}).get("value", {}) or {}).get("selected_option")
    return opt["value"] if opt else ""


def register(app, deps: Deps) -> None:
    # ============================================================ slash commands
    @app.command("/update")
    def cmd_update(ack, body, client):
        ack()
        flows.open_update_modal(client, deps, body["trigger_id"], identify(client, deps, body["user_id"]))

    @app.command("/mytasks")
    def cmd_mytasks(ack, body, client, respond):
        ack()
        emp = identify(client, deps, body["user_id"])
        respond(text="Your assignments", blocks=B.my_tasks_blocks(deps.store.list_assignments(emp.id), deps.settings.today()))

    @app.command("/team")
    def cmd_team(ack, body, client, respond):
        ack()
        emp = identify(client, deps, body["user_id"])
        if not emp.is_manager:
            return respond(text=":lock: Only managers can use `/team`.")
        from core.summary import team_overview
        respond(text="Team status", blocks=B.team_summary_blocks(team_overview(deps.store, deps.settings.today())))

    @app.command("/assign")
    def cmd_assign(ack, body, client, respond):
        ack()
        emp = identify(client, deps, body["user_id"])
        if not emp.is_manager:
            return respond(text=":lock: Only managers can assign work.")
        flows.open_assign_modal(client, deps, body["trigger_id"], emp)

    @app.command("/report")
    def cmd_report(ack, body, client, respond):
        ack()
        emp = identify(client, deps, body["user_id"])
        if not emp.is_manager:
            return respond(text=":lock: Only managers can use `/report`.")
        from datetime import timedelta
        from reports.analytics import build_report
        today = deps.settings.today()
        report = build_report(deps.store, today - timedelta(days=6), today, today, getattr(deps.settings, "timezone", "UTC"),
                              getattr(deps.settings, "workdays", (0, 1, 2, 3, 4)))
        respond(text="Weekly report", blocks=B.report_blocks(report, deps.settings.web_base_url))

    @app.command("/updatehelp")
    def cmd_help(ack, body, client, respond):
        ack()
        respond(text="Help", blocks=B.help_blocks(identify(client, deps, body["user_id"]).is_manager))

    # ============================================================ modal submissions
    @app.view(B.CB_UPDATE)
    def submit_update(ack, body, client, view):
        values = view["state"]["values"]
        yesterday, today_text = _text(values, "yesterday"), _text(values, "today")
        errors = V.check_update_text(yesterday, today_text)
        if errors:
            return ack(response_action="errors", errors=errors)
        ack()

        emp = identify(client, deps, body["user"]["id"])
        selected = (values.get("assignments", {}).get("value", {}) or {}).get("selected_options") or []
        try:
            upd = deps.store.save_update(emp.id, date.fromisoformat(view["private_metadata"]), yesterday, today_text,
                                         [int(o["value"]) for o in selected], _text(values, "blockers"),
                                         _select(values, "severity") or "medium")
        except V.ValidationError as exc:                      # shouldn't happen after the checks above, but never lose silently
            return dm(client, emp.id, f":warning: Your update was not saved: {exc.message}")
        blockers = upd.blockers                               # cleaned value ("none" is not a blocker)
        dm(client, emp.id, "Your daily update was saved.",
           B.confirmation_blocks(upd, deps.store.list_assignments(emp.id)))
        if blockers:
            blocker = next((b for b in deps.store.list_blockers() if b.update_id == upd.id), None)
            if blocker:
                for m in managers(deps):
                    dm(client, m.id, f"{emp.name} reported a blocker", B.blocker_alert_blocks(blocker))
        flows.publish_home(client, deps, emp)

    @app.view(B.CB_PROGRESS)
    def submit_progress(ack, body, client, view):
        ack()
        emp = identify(client, deps, body["user"]["id"])
        a = deps.store.get_assignment(int(view["private_metadata"]))
        if a is None or (a.employee_id != emp.id and not emp.is_manager):
            return
        values = view["state"]["values"]
        try:
            updated = deps.store.update_assignment(a.id, progress=int(_select(values, "progress") or a.progress),
                                                   status=_select(values, "status") or None,
                                                   note=_text(values, "note"), by=emp.id)
        except V.ValidationError as exc:
            return dm(client, emp.id, f":warning: Progress was not saved: {exc.message}")
        dm(client, emp.id, f"Progress saved for {updated.title}",
           [B.section(f":white_check_mark: *{B.esc(updated.title)}* is now at *{updated.progress}%* "
                      f"({updated.status.replace('_', ' ')}).")])
        flows.publish_home(client, deps, emp)
        if a.employee_id != emp.id:
            flows.publish_home(client, deps, deps.store.get_employee(a.employee_id))

    @app.view(B.CB_ASSIGN)
    def submit_assign(ack, body, client, view):
        values = view["state"]["values"]
        title = _text(values, "title")
        if len(V.clean_text(title, V.LIMITS["title"], multiline=False)) < V.MIN_TEXT:
            return ack(response_action="errors", errors={"title": "Please describe the task."})
        ack()
        manager = identify(client, deps, body["user"]["id"])
        if not manager.is_manager:
            return
        assignee_id = values["assignee"]["value"]["selected_user"]
        assignee = identify(client, deps, assignee_id)
        due = (values.get("due", {}).get("value", {}) or {}).get("selected_date")
        project = _select(values, "project")
        try:
            a = deps.store.create_assignment(
                assignee.id, title, int(project) if project else None, _text(values, "description"),
                date.fromisoformat(due) if due else None, _select(values, "priority") or "medium", manager.id)
        except V.ValidationError as exc:
            return dm(client, manager.id, f":warning: The assignment was not created: {exc.message}")
        dm(client, assignee.id, f"New assignment: {a.title}", B.assignment_notice_blocks(a, manager.name))
        dm(client, manager.id, f"Assigned: {a.title}",
           [B.section(f":white_check_mark: Assigned *{B.esc(a.title)}* to *{B.esc(assignee.name)}*.")])
        flows.publish_home(client, deps, assignee)
        flows.publish_home(client, deps, manager)

    # ============================================================ buttons
    @app.action(B.ACT_OPEN_UPDATE)
    def act_open_update(ack, body, client):
        ack()
        flows.open_update_modal(client, deps, body["trigger_id"], identify(client, deps, body["user"]["id"]))

    @app.action(B.ACT_OPEN_PROGRESS)
    def act_open_progress(ack, body, client, action):
        ack()
        flows.open_progress_modal(client, deps, body["trigger_id"], identify(client, deps, body["user"]["id"]),
                                  int(action["value"]))

    @app.action(B.ACT_OPEN_ASSIGN)
    def act_open_assign(ack, body, client):
        ack()
        flows.open_assign_modal(client, deps, body["trigger_id"], identify(client, deps, body["user"]["id"]))

    @app.action(B.ACT_RESOLVE_BLOCKER)
    def act_resolve(ack, body, client, action):
        ack()
        emp = identify(client, deps, body["user"]["id"])
        if emp.is_manager:
            deps.store.resolve_blocker(int(action["value"]), emp.id)
            flows.publish_home(client, deps, emp)

    @app.action(B.ACT_OPEN_DASHBOARD)
    def act_dashboard(ack):
        ack()                                   # URL buttons still send an event that must be acknowledged

    # ============================================================ events
    @app.event("app_home_opened")
    def home_opened(event, client):
        if event.get("tab", "home") == "home":
            flows.publish_home(client, deps, identify(client, deps, event["user"]))

    @app.event("message")
    def direct_message(event, client):
        if event.get("channel_type") != "im" or event.get("subtype") or event.get("bot_id"):
            return
        emp = identify(client, deps, event["user"])
        client.chat_postMessage(channel=event["channel"], text="Hi! Here is what I can do.",
                                blocks=B.reminder_blocks(emp.name)[:1] + B.help_blocks(emp.is_manager)
                                + [B.reminder_blocks(emp.name)[1]])
