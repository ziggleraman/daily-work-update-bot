"""Manager dashboard pages."""
from __future__ import annotations

from datetime import date, timedelta

from flask import (Blueprint, Response, abort, current_app, flash, redirect, render_template, request, session, url_for)
from markupsafe import Markup

from core.models import PRIORITIES, STATUSES
from core.summary import team_overview
from core.validation import ValidationError

from reports import analytics, exports
from reports import svg_charts as S

from .auth import login_required, safe_next

bp = Blueprint("main", __name__)


def store():
    return current_app.extensions["store"]


def today() -> date:
    return current_app.extensions["settings"].today()


def parse_date(value: str | None) -> date | None:
    try:
        return date.fromisoformat((value or "").strip()) if value else None
    except ValueError:
        return None


# ---------------------------------------------------------------- dashboard
STATUS_PARTS = (("To do", "todo", "muted"), ("In progress", "in_progress", "info"), ("Blocked", "blocked", "bad"),
                ("Done", "done", "good"))


def build(start: date, end: date):
    cfg = current_app.extensions["settings"]
    return analytics.build_report(store(), start, end, cfg.today(), getattr(cfg, "timezone", "UTC"),
                                  getattr(cfg, "workdays", analytics.DEFAULT_WORKDAYS))


def status_donut(r) -> Markup:
    return Markup(S.donut([(label, r.status_counts[key], css) for label, key, css in STATUS_PARTS], "Assignments by status"))


@bp.route("/")
@login_required
def dashboard():
    t = today()
    r = build(t - timedelta(days=13), t)
    charts = {"submissions": Markup(S.line_chart([(p.day, p.rate) for p in r.series], "Update submission rate, last 14 days",
                                                 y_max=100, suffix="%")),
              "status": status_donut(r)}
    return render_template("dashboard.html", o=team_overview(store(), t), charts=charts)


# ---------------------------------------------------------------- employees
def _employee_rows(day: date) -> list[dict]:
    s = store()
    updates_today = {u.employee_id: u for u in s.list_updates(day=day)}
    blockers = s.list_blockers(open_only=True)
    rows = []
    for e in s.list_employees():
        if e.is_manager:
            continue
        open_items = s.list_assignments(e.id, open_only=True)
        last = s.list_updates(employee_id=e.id, limit=1)
        rows.append({"emp": e, "today": updates_today.get(e.id), "last": last[0] if last else None,
                     "open": len(open_items), "overdue": sum(a.is_overdue(day) for a in open_items),
                     "avg": round(sum(a.progress for a in open_items) / len(open_items)) if open_items else None,
                     "blockers": sum(b.employee_id == e.id for b in blockers)})
    return rows


@bp.route("/employees")
@login_required
def employees():
    return render_template("employees.html", rows=_employee_rows(today()))


@bp.route("/employees/<emp_id>")
@login_required
def employee_detail(emp_id):
    s = store()
    emp = s.get_employee(emp_id) or abort(404)
    return render_template("employee_detail.html", emp=emp, assignments=s.list_assignments(emp_id),
                           updates=s.list_updates(employee_id=emp_id, since=today() - timedelta(days=14)))


# ---------------------------------------------------------------- updates
@bp.route("/updates")
@login_required
def updates():
    s = store()
    day = parse_date(request.args.get("day")) or today()
    emp_id = request.args.get("employee") or None
    rows = s.list_updates(day=day, employee_id=emp_id)
    missing = [e for e in s.missing_updates(day) if not emp_id or e.id == emp_id]
    return render_template("updates.html", day=day, emp_id=emp_id, rows=rows, missing=missing,
                           people=[e for e in s.list_employees() if not e.is_manager])


# ---------------------------------------------------------------- assignments
def _assignment_form_context(**extra):
    s = store()
    ctx = {"people": s.list_employees(), "projects": s.list_projects(), "priorities": PRIORITIES,
           "statuses": STATUSES}
    ctx.update(extra)
    return ctx


@bp.route("/assignments")
@login_required
def assignments():
    s = store()
    emp_id = request.args.get("employee") or None
    status = request.args.get("status") or None
    rows = [a for a in s.list_assignments(emp_id) if not status or a.status == status]
    return render_template("assignments.html", rows=rows, emp_id=emp_id, status=status,
                           **_assignment_form_context())


@bp.route("/assignments/new", methods=["GET", "POST"])
@login_required
def assignment_new():
    s = store()
    form = request.form if request.method == "POST" else {}
    if request.method == "POST":
        title = form.get("title", "").strip()
        emp_id, project = form.get("employee", ""), form.get("project", "")
        errors = []
        if len(title) < 3:
            errors.append("Please enter a task title.")
        if not s.get_employee(emp_id):
            errors.append("Please choose who the task is for.")
        if form.get("priority") not in PRIORITIES:
            errors.append("Please choose a priority.")
        if form.get("due") and parse_date(form.get("due")) is None:
            errors.append("The due date is not valid.")
        if not errors:
            try:
                a = s.create_assignment(emp_id, title, int(project) if project.isdigit() else None,
                                        form.get("description", ""), parse_date(form.get("due")),
                                        form["priority"], session["manager_id"])
                flash(f"Assigned “{a.title}” to {a.employee_name}.", "success")
                return redirect(url_for("main.assignments"))
            except ValidationError as exc:
                errors.append(exc.message)
        for e in errors:
            flash(e, "error")
    return render_template("assignment_new.html", form=form, **_assignment_form_context())


@bp.route("/assignments/<int:assignment_id>", methods=["GET", "POST"])
@login_required
def assignment_edit(assignment_id):
    s = store()
    a = s.get_assignment(assignment_id) or abort(404)
    if request.method == "POST":
        f = request.form
        errors = []
        try:
            progress = int(f.get("progress", a.progress))
            if not 0 <= progress <= 100:
                raise ValueError
        except ValueError:
            errors.append("Progress must be a number between 0 and 100.")
        if f.get("status") not in STATUSES:
            errors.append("Please choose a valid status.")
        if f.get("priority") not in PRIORITIES:
            errors.append("Please choose a valid priority.")
        if not s.get_employee(f.get("employee", "")):
            errors.append("Please choose an assignee.")
        if len(f.get("title", "").strip()) < 3:
            errors.append("Please enter a task title.")
        if f.get("due") and parse_date(f.get("due")) is None:
            errors.append("The due date is not valid.")
        if not errors:
            try:
                s.update_assignment(a.id, status=f["status"], progress=progress, employee_id=f["employee"],
                                    due_date=parse_date(f.get("due")), priority=f["priority"],
                                    title=f["title"], by=session["manager_id"])
                flash("Assignment updated.", "success")
                return redirect(url_for("main.assignments"))
            except ValidationError as exc:
                errors.append(exc.message)
        for e in errors:
            flash(e, "error")
    return render_template("assignment_edit.html", a=a, history=s.assignment_history(a.id), **_assignment_form_context())


# ---------------------------------------------------------------- projects
@bp.route("/projects", methods=["GET", "POST"])
@login_required
def projects():
    s = store()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if len(name) < 2:
            flash("Please enter a project name.", "error")
        else:
            try:
                s.create_project(name, request.form.get("description", ""))
                flash(f"Project “{name}” created.", "success")
                return redirect(url_for("main.projects"))
            except ValidationError as exc:
                flash(exc.message, "error")
    rows = []
    for p in s.list_projects():
        items = s.list_assignments(project_id=p.id)
        open_items = [a for a in items if a.is_open]
        rows.append({"p": p, "total": len(items), "open": len(open_items),
                     "avg": round(sum(a.progress for a in items) / len(items)) if items else 0})
    return render_template("projects.html", rows=rows)


# ---------------------------------------------------------------- blockers
@bp.route("/blockers")
@login_required
def blockers():
    allrows = store().list_blockers(open_only=False)
    return render_template("blockers.html", open_rows=[b for b in allrows if not b.resolved],
                           done_rows=[b for b in allrows if b.resolved][:15])


@bp.route("/blockers/<int:blocker_id>/resolve", methods=["POST"])
@login_required
def blocker_resolve(blocker_id):
    if store().resolve_blocker(blocker_id, session["manager_id"]):
        flash("Blocker marked as resolved.", "success")
    else:
        abort(404)
    return redirect(safe_next(request.form.get("back") or url_for("main.blockers")))


# ---------------------------------------------------------------- reports
PRESETS = ("7", "14", "30", "90")


def report_range() -> tuple[date, date, str, dict]:
    """Read ?range=7|14|30|90|custom (&start=&end=) safely; fall back to 14 days with a message when invalid."""
    t = today()
    preset = request.args.get("range", "14")
    if preset == "custom":
        start, end = parse_date(request.args.get("start")), parse_date(request.args.get("end"))
        if start and end and start <= end and (min(end, t) - start).days < analytics.MAX_SPAN_DAYS:
            return start, min(end, t), "custom", {"range": "custom", "start": start.isoformat(), "end": end.isoformat()}
        flash("Please choose a valid period (start before end, at most one year). Showing the last 14 days.", "error")
        preset = "14"
    days = int(preset) if preset in PRESETS else 14
    return t - timedelta(days=days - 1), t, str(days), {"range": str(days)}


@bp.route("/reports")
@login_required
def reports_page():
    start, end, preset, qs = report_range()
    r = build(start, end)
    rates = sorted(((a.employee.name, a.rate or 0) for a in r.activity), key=lambda x: -x[1])
    charts = {
        "submissions": Markup(S.line_chart([(p.day, p.rate) for p in r.series], "Update submission rate per day", 100, "%")),
        "completions": Markup(S.bar_chart(r.completions, "Tasks completed per day")),
        "status": status_donut(r),
        "workload": Markup(S.hbar_chart([(a.employee.name, a.open_tasks) for a in sorted(r.activity, key=lambda a: -a.open_tasks)],
                                        "Open tasks per person")),
        "rates": Markup(S.hbar_chart(rates, "Submission rate per person", "%", max_value=100)),
    }
    return render_template("reports.html", r=r, charts=charts, preset=preset, qs=qs, start=start, end=end)


EXPORTS = {"updates": ("daily-updates", True), "activity": ("employee-activity", True),
           "assignments": ("assignments", False), "blockers": ("blockers", False)}


def _download(data: bytes, filename: str, mimetype: str) -> Response:
    return Response(data, mimetype=mimetype, headers={"Content-Disposition": f'attachment; filename="{filename}"',
                                                      "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@bp.route("/reports/export/<kind>.csv")
@login_required
def report_export(kind):
    if kind not in EXPORTS:
        abort(404)
    start, end, _, _ = report_range()
    s = store()
    data = {"updates": lambda: exports.updates_csv(s, start, end), "activity": lambda: exports.activity_csv(build(start, end)),
            "assignments": lambda: exports.assignments_csv(s), "blockers": lambda: exports.blockers_csv(s)}[kind]()
    name, ranged = EXPORTS[kind]
    suffix = f"_{start:%Y%m%d}-{end:%Y%m%d}" if ranged else f"_{today():%Y%m%d}"
    return _download(data, f"{name}{suffix}.csv", "text/csv; charset=utf-8")


@bp.route("/reports/export.pdf")
@login_required
def report_pdf():
    try:
        from reports.pdf import build_pdf
    except ImportError:
        abort(501)
    start, end, _, _ = report_range()
    return _download(build_pdf(build(start, end)), f"daily-update-report_{start:%Y%m%d}-{end:%Y%m%d}.pdf", "application/pdf")
