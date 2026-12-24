"""Manager sign-in: password login, session, simple brute-force lockout."""
from __future__ import annotations

import time
from functools import wraps

from flask import (Blueprint, current_app, flash, redirect, render_template, request, session, url_for)

bp = Blueprint("auth", __name__)

MAX_FAILURES, LOCK_SECONDS = 5, 300
_failures: dict[str, list[float]] = {}


def _recent_failures(key: str) -> list[float]:
    now = time.time()
    _failures[key] = [t for t in _failures.get(key, []) if now - t < LOCK_SECONDS]
    return _failures[key]


def safe_next(target: str | None) -> str:
    """Only allow redirects to paths on this site (blocks open-redirect attacks)."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return url_for("main.dashboard")


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("manager_id"):
            return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
        return view(*args, **kwargs)
    return wrapped


@bp.route("/login", methods=["GET", "POST"])
def login():
    if session.get("manager_id"):
        return redirect(url_for("main.dashboard"))
    if request.method == "POST":
        key = (request.form.get("username", "").strip().lower() or "?") + "|" + (request.remote_addr or "")
        if len(_recent_failures(key)) >= MAX_FAILURES:
            flash("Too many failed attempts. Please wait a few minutes and try again.", "error")
            return render_template("login.html"), 429
        manager = current_app.extensions["store"].authenticate(request.form.get("username", ""),
                                                               request.form.get("password", ""))
        if manager:
            _failures.pop(key, None)
            session.clear()                                   # new session id after login
            session.permanent = True
            session["manager_id"], session["manager_name"] = manager.id, manager.name
            return redirect(safe_next(request.args.get("next")))
        _failures.setdefault(key, []).append(time.time())
        flash("Wrong username or password.", "error")
        return render_template("login.html"), 401
    return render_template("login.html")


@bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have been signed out.", "info")
    return redirect(url_for("auth.login"))
