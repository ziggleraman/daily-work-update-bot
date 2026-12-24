"""Slack Block Kit builders: modals, App Home, messages. Pure functions (easy to test, no Slack needed).

Slack limits respected here: modal title <= 24 chars, button text <= 75, option text <= 75, <= 100 options
per select, <= 100 blocks per view, section text <= 3000 chars, header text <= 150 chars.
"""
from __future__ import annotations

from datetime import date

from core.models import (PRIORITIES, SEVERITIES, STATUS_LABELS, STATUSES, Assignment, Blocker, DailyUpdate,
                         Employee)

# ---- identifiers shared with the handlers
CB_UPDATE, CB_PROGRESS, CB_ASSIGN = "daily_update_modal", "progress_modal", "assign_modal"
ACT_OPEN_UPDATE, ACT_OPEN_PROGRESS = "open_update_modal", "open_progress_modal"
ACT_OPEN_ASSIGN, ACT_RESOLVE_BLOCKER, ACT_OPEN_DASHBOARD = "open_assign_modal", "resolve_blocker", "open_dashboard"

PRIORITY_ICON = {"low": ":white_circle:", "medium": ":large_blue_circle:", "high": ":large_orange_circle:",
                 "urgent": ":red_circle:"}
STATUS_ICON = {"todo": ":white_square:", "in_progress": ":arrows_counterclockwise:", "blocked": ":no_entry:",
               "done": ":white_check_mark:"}
SEVERITY_ICON = {"low": ":large_yellow_circle:", "medium": ":large_orange_circle:", "high": ":red_circle:"}


# ---------------------------------------------------------------- small helpers
def esc(text: str) -> str:
    """Escape user text for Slack mrkdwn so it can't inject mentions or links."""
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def trunc(text: str, n: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def plain(text: str) -> dict:
    return {"type": "plain_text", "text": text, "emoji": True}


def mrkdwn(text: str) -> dict:
    return {"type": "mrkdwn", "text": text}


def section(text: str, **extra) -> dict:
    return {"type": "section", "text": mrkdwn(trunc(text, 3000)), **extra}


def button(text: str, action_id: str, value: str = "", style: str | None = None, url: str | None = None) -> dict:
    b = {"type": "button", "text": plain(trunc(text, 75)), "action_id": action_id}
    if value:
        b["value"] = value
    if style:
        b["style"] = style
    if url:
        b["url"] = url
    return b


def progress_bar(percent: int, width: int = 10) -> str:
    filled = round(max(0, min(100, percent)) / 100 * width)
    return "█" * filled + "░" * (width - filled)


def _option(label: str, value: str) -> dict:
    return {"text": plain(trunc(label, 75)), "value": value}


def assignment_label(a: Assignment) -> str:
    prefix = f"{a.project_name}: " if a.project_name else ""
    return f"{prefix}{a.title} ({a.progress}%)"


def assignment_text(a: Assignment, today: date | None = None) -> str:
    bits = []
    if a.project_name:
        bits.append(esc(a.project_name))
    if a.due_date:
        overdue = " :rotating_light: *overdue*" if today and a.is_overdue(today) else ""
        bits.append(f"due {a.due_date:%d %b}{overdue}")
    bits.append(f"{PRIORITY_ICON.get(a.priority, '')} {a.priority}")
    return (f"*{esc(a.title)}*\n{' • '.join(bits)}\n"
            f"`{progress_bar(a.progress)}` {a.progress}% • {STATUS_ICON.get(a.status, '')} {STATUS_LABELS.get(a.status, a.status)}")


# ---------------------------------------------------------------- modals
def update_modal(assignments: list[Assignment], day: date, existing: DailyUpdate | None = None) -> dict:
    def text_input(block_id, label, placeholder, initial="", optional=False, max_len=1500):
        element = {"type": "plain_text_input", "action_id": "value", "multiline": True, "max_length": max_len,
                   "placeholder": plain(placeholder)}
        if initial:
            element["initial_value"] = trunc(initial, max_len)
        return {"type": "input", "block_id": block_id, "optional": optional, "label": plain(label), "element": element}

    blocks: list[dict] = [
        {"type": "context", "elements": [mrkdwn(f":calendar: *{day:%A, %d %B %Y}*"
                                                + (" • editing your earlier update" if existing else ""))]},
        text_input("yesterday", "What did you do yesterday?", "e.g. Finished the CSV export, reviewed two pull requests",
                   existing.yesterday if existing else ""),
        text_input("today", "What will you work on today?", "e.g. Add the export button, start integration tests",
                   existing.today if existing else ""),
    ]
    if assignments:
        options = [_option(assignment_label(a), str(a.id)) for a in assignments[:50]]
        element = {"type": "multi_static_select", "action_id": "value", "options": options,
                   "placeholder": plain("Select your current assignments")}
        chosen = {str(i) for i in (existing.assignment_ids if existing else [])}
        initial = [o for o in options if o["value"] in chosen]
        if initial:
            element["initial_options"] = initial
        blocks.append({"type": "input", "block_id": "assignments", "optional": True,
                       "label": plain("Which assigned tasks are you working on?"), "element": element})
    else:
        blocks.append(section(":information_source: You have no open assignments right now. "
                              "Your manager can assign work with `/assign`."))
    severity_options = [_option(s.capitalize(), s) for s in SEVERITIES]
    blocks.append(text_input("blockers", "Anything blocking you? (leave empty if not)",
                             "e.g. Waiting for test credentials from IT", existing.blockers if existing else "",
                             optional=True, max_len=1000))
    severity = {"type": "static_select", "action_id": "value", "options": severity_options,
                "initial_option": next(o for o in severity_options
                                       if o["value"] == ((existing.blocker_severity if existing else "") or "medium")),
                "placeholder": plain("Severity")}
    blocks.append({"type": "input", "block_id": "severity", "optional": True,
                   "label": plain("If blocked: how serious is it?"), "element": severity})
    return {"type": "modal", "callback_id": CB_UPDATE, "private_metadata": day.isoformat(),
            "title": plain("Daily update"), "submit": plain("Submit"), "close": plain("Cancel"), "blocks": blocks}


def progress_modal(a: Assignment) -> dict:
    pct_options = [_option(f"{p}%", str(p)) for p in range(0, 101, 5)]
    nearest = str(min(range(0, 101, 5), key=lambda p: abs(p - a.progress)))
    status_options = [_option(STATUS_LABELS[s], s) for s in STATUSES]
    return {
        "type": "modal", "callback_id": CB_PROGRESS, "private_metadata": str(a.id),
        "title": plain("Update progress"), "submit": plain("Save"), "close": plain("Cancel"),
        "blocks": [
            section(f"*{esc(a.title)}*\n{esc(a.project_name) or 'No project'}"),
            {"type": "input", "block_id": "progress", "label": plain("How far along is it?"),
             "element": {"type": "static_select", "action_id": "value", "options": pct_options,
                         "initial_option": next(o for o in pct_options if o["value"] == nearest)}},
            {"type": "input", "block_id": "status", "label": plain("Status"),
             "element": {"type": "static_select", "action_id": "value", "options": status_options,
                         "initial_option": next(o for o in status_options if o["value"] == a.status)}},
            {"type": "input", "block_id": "note", "optional": True, "label": plain("Note (optional)"),
             "element": {"type": "plain_text_input", "action_id": "value", "multiline": True, "max_length": 500}},
        ]}


def assign_modal(projects: list) -> dict:
    blocks: list[dict] = [
        {"type": "input", "block_id": "assignee", "label": plain("Assign to"),
         "element": {"type": "users_select", "action_id": "value", "placeholder": plain("Choose a person")}},
        {"type": "input", "block_id": "title", "label": plain("Task"),
         "element": {"type": "plain_text_input", "action_id": "value", "max_length": 150,
                     "placeholder": plain("e.g. Fix login timeout bug")}},
    ]
    if projects:
        blocks.append({"type": "input", "block_id": "project", "optional": True, "label": plain("Project"),
                       "element": {"type": "static_select", "action_id": "value", "placeholder": plain("Choose a project"),
                                   "options": [_option(p.name, str(p.id)) for p in projects[:100]]}})
    blocks += [
        {"type": "input", "block_id": "description", "optional": True, "label": plain("Details"),
         "element": {"type": "plain_text_input", "action_id": "value", "multiline": True, "max_length": 1000}},
        {"type": "input", "block_id": "due", "optional": True, "label": plain("Due date"),
         "element": {"type": "datepicker", "action_id": "value"}},
    ]
    prio = [_option(p.capitalize(), p) for p in PRIORITIES]
    blocks.append({"type": "input", "block_id": "priority", "label": plain("Priority"),
                   "element": {"type": "static_select", "action_id": "value", "options": prio,
                               "initial_option": next(o for o in prio if o["value"] == "medium")}})
    return {"type": "modal", "callback_id": CB_ASSIGN, "title": plain("Assign work"), "submit": plain("Assign"),
            "close": plain("Cancel"), "blocks": blocks}


def notice_modal(title: str, text: str) -> dict:
    return {"type": "modal", "title": plain(trunc(title, 24)), "close": plain("Close"), "blocks": [section(text)]}


# ---------------------------------------------------------------- App Home
def home_view(employee: Employee, today_update: DailyUpdate | None, assignments: list[Assignment], today: date,
              overview: dict | None = None, web_url: str | None = None) -> dict:
    blocks: list[dict] = [
        {"type": "header", "text": plain("Daily work updates")},
        section(f"Hi *{esc(employee.name.split()[0])}* :wave:  Today is *{today:%A, %d %B}*."),
    ]
    if today_update:
        blocks.append(section(f":white_check_mark: *You've submitted today's update.*\n"
                              f"Today's plan: {esc(trunc(today_update.today, 300))}"))
        label, style = "Edit today's update", None
    else:
        blocks.append(section(":hourglass_flowing_sand: *You haven't submitted today's update yet.* It takes one minute."))
        label, style = "Submit daily update", "primary"
    blocks.append({"type": "actions", "elements": [button(label, ACT_OPEN_UPDATE, style=style)]})

    blocks += [{"type": "divider"}, {"type": "header", "text": plain("Your assignments")}]
    open_items = [a for a in assignments if a.is_open]
    if not open_items:
        blocks.append(section("No open assignments right now. :tada:"))
    for a in open_items[:15]:
        blocks.append(section(assignment_text(a, today),
                              accessory=button("Update progress", ACT_OPEN_PROGRESS, str(a.id))))
    if len(open_items) > 15:
        blocks.append({"type": "context", "elements": [mrkdwn(f"…and {len(open_items) - 15} more. Use `/mytasks`.")]})

    if employee.is_manager and overview is not None:
        blocks += [{"type": "divider"}, {"type": "header", "text": plain("Team overview (manager)")},
                   {"type": "section", "fields": [
                       mrkdwn(f"*Submitted today*\n{len(overview['submitted'])} of {overview['total']} "
                              f"({overview['submit_rate']}%)"),
                       mrkdwn(f"*Still missing*\n{len(overview['missing'])}"),
                       mrkdwn(f"*Open blockers*\n{len(overview['open_blockers'])}"),
                       mrkdwn(f"*Overdue tasks*\n{len(overview['overdue'])}")]}]
        if overview["missing"]:
            names = ", ".join(esc(e.name) for e in overview["missing"][:10])
            blocks.append({"type": "context", "elements": [mrkdwn(f":hourglass_flowing_sand: Waiting for: {names}")]})
        for b in overview["open_blockers"][:5]:
            blocks.append(section(blocker_text(b), accessory=button("Mark resolved", ACT_RESOLVE_BLOCKER, str(b.id))))
        actions = [button("Assign work", ACT_OPEN_ASSIGN, style="primary")]
        if web_url:
            actions.append(button("Open web dashboard", ACT_OPEN_DASHBOARD, url=web_url))
        blocks.append({"type": "actions", "elements": actions})
    return {"type": "home", "blocks": blocks}


def blocker_text(b: Blocker) -> str:
    return (f"{SEVERITY_ICON.get(b.severity, ':warning:')} *{esc(b.employee_name)}* ({b.severity}, {b.day:%d %b})\n"
            f">{esc(trunc(b.text, 400))}")


# ---------------------------------------------------------------- messages
def reminder_blocks(name: str, followup: bool = False) -> list[dict]:
    first = esc(name.split()[0]) if name.strip() else "there"
    text = (f"Hi *{first}* :wave: I haven't received your daily update yet. It only takes a minute."
            if followup else f"Good morning *{first}* :sunrise:\nTime for your daily work update.")
    return [section(text), {"type": "actions", "elements": [button("Fill in my update", ACT_OPEN_UPDATE, style="primary")]}]


def confirmation_blocks(update: DailyUpdate, assignments: list[Assignment]) -> list[dict]:
    chosen = [a for a in assignments if a.id in update.assignment_ids]
    lines = [f"*Yesterday:* {esc(trunc(update.yesterday, 500))}", f"*Today:* {esc(trunc(update.today, 500))}"]
    if chosen:
        lines.append("*Working on:* " + ", ".join(esc(a.title) for a in chosen))
    if update.blockers:
        lines.append(f":warning: *Blocker:* {esc(trunc(update.blockers, 400))}\n_Your managers have been notified._")
    return [section(f":white_check_mark: *Update saved for {update.day:%A, %d %B}*"), section("\n".join(lines))]


def blocker_alert_blocks(b: Blocker) -> list[dict]:
    return [section(":warning: *New blocker reported*\n" + blocker_text(b)),
            {"type": "actions", "elements": [button("Mark resolved", ACT_RESOLVE_BLOCKER, str(b.id))]}]


def assignment_notice_blocks(a: Assignment, assigned_by: str) -> list[dict]:
    return [section(f":clipboard: *New assignment from {esc(assigned_by)}*"),
            section(assignment_text(a), accessory=button("Update progress", ACT_OPEN_PROGRESS, str(a.id)))]


def my_tasks_blocks(assignments: list[Assignment], today: date) -> list[dict]:
    open_items = [a for a in assignments if a.is_open]
    if not open_items:
        return [section("You have no open assignments. :tada:")]
    blocks = [section(f"*Your open assignments ({len(open_items)})*")]
    for a in open_items[:20]:
        blocks.append(section(assignment_text(a, today), accessory=button("Update progress", ACT_OPEN_PROGRESS, str(a.id))))
    return blocks


def team_summary_blocks(overview: dict) -> list[dict]:
    o = overview
    blocks = [section(f"*Team status for {o['day']:%A, %d %B}*\n"
                      f"Submitted: *{len(o['submitted'])}/{o['total']}* ({o['submit_rate']}%) • "
                      f"Open blockers: *{len(o['open_blockers'])}* • Overdue tasks: *{len(o['overdue'])}*")]
    lines = [f":white_check_mark: *{esc(e.name)}* — {esc(trunc(u.today, 120))}"
             + (f"  :warning: _{esc(trunc(u.blockers, 80))}_" if u.blockers else "") for e, u in o["submitted"]]
    lines += [f":hourglass_flowing_sand: *{esc(e.name)}* — no update yet" for e in o["missing"]]
    chunk, size = [], 0
    for line in lines:
        if size + len(line) > 2800:
            blocks.append(section("\n".join(chunk)))
            chunk, size = [], 0
        chunk.append(line)
        size += len(line) + 1
    if chunk:
        blocks.append(section("\n".join(chunk)))
    return blocks[:50]


def help_blocks(is_manager: bool) -> list[dict]:
    lines = ["*Daily Update Bot*",
             "• `/update` — submit (or edit) today's update",
             "• `/mytasks` — see your assignments and update progress",
             "• Open the *Home* tab of this app for your dashboard"]
    if is_manager:
        lines += ["*Manager commands*", "• `/team` — who has reported today", "• `/assign` — assign work to someone",
                  "• `/report` — last 7 days at a glance"]
    return [section("\n".join(lines))]


# ---------------------------------------------------------------- reports in Slack
def summary_blocks(overview: dict, report, web_url: str | None = None) -> list[dict]:
    """Daily manager summary. ``overview`` = core.summary.team_overview, ``report`` = reports.analytics.Report (last 7 days)."""
    o, k = overview, report.kpis
    rate = "n/a" if k["submission_rate"] is None else f"{k['submission_rate']:.0f}%"
    blocks = [{"type": "header", "text": plain(f"Daily summary: {o['day']:%a %d %b}")},
              {"type": "section", "fields": [
                  mrkdwn(f"*Submitted today*\n{len(o['submitted'])} of {o['total']} ({o['submit_rate']}%)"),
                  mrkdwn(f"*Still missing*\n{len(o['missing'])}"),
                  mrkdwn(f"*Open blockers*\n{len(o['open_blockers'])}"),
                  mrkdwn(f"*Overdue tasks*\n{len(o['overdue'])}"),
                  mrkdwn(f"*7-day submission rate*\n{rate}"),
                  mrkdwn(f"*Completed (7 days)*\n{k['completed']} tasks")]}]
    if o["missing"]:
        blocks.append({"type": "context", "elements": [mrkdwn(
            ":hourglass_flowing_sand: No update from: " + ", ".join(esc(e.name) for e in o["missing"][:12]))]})
    for b in o["open_blockers"][:5]:
        blocks.append(section(blocker_text(b), accessory=button("Mark resolved", ACT_RESOLVE_BLOCKER, str(b.id))))
    if o["overdue"]:
        lines = [f":rotating_light: *{esc(a.title)}* ({esc(a.employee_name)}, due {a.due_date:%d %b}, {a.progress}%)"
                 for a in o["overdue"][:6]]
        blocks.append(section("*Overdue*\n" + "\n".join(lines)))
    actions = [button("Assign work", ACT_OPEN_ASSIGN)]
    if web_url:
        actions.append(button("Open reports", ACT_OPEN_DASHBOARD, url=f"{web_url}/reports"))
    blocks.append({"type": "actions", "elements": actions})
    return blocks


def report_blocks(report, web_url: str | None = None) -> list[dict]:
    """Answer to the manager command /report."""
    k = report.kpis
    rate = "n/a" if k["submission_rate"] is None else f"{k['submission_rate']:.0f}%"
    top = [a for a in report.activity if a.completed][:3]
    blocks = [section(f"*Report: {report.start:%d %b} to {report.end:%d %b %Y}*"),
              {"type": "section", "fields": [mrkdwn(f"*Submission rate*\n{rate}"), mrkdwn(f"*Tasks completed*\n{k['completed']}"),
                                             mrkdwn(f"*Overdue*\n{k['overdue']}"), mrkdwn(f"*Open blockers*\n{k['open_blockers']}")]},
              section("\n".join("• " + esc(t) for t in report.insights[:6]))]
    if top:
        blocks.append(section("*Most completed:* " + ", ".join(f"{esc(a.employee.name)} ({a.completed})" for a in top)))
    if web_url:
        blocks.append({"type": "actions", "elements": [button("Open full report", ACT_OPEN_DASHBOARD, url=f"{web_url}/reports")]})
    return blocks
