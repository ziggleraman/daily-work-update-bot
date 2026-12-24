"""Flask manager dashboard."""
from __future__ import annotations

import logging
import secrets
from datetime import date, datetime, timedelta

from flask import Flask, render_template, request, session

from config import Settings
from core.models import STATUS_LABELS
from core.store import Store, get_store

log = logging.getLogger(__name__)

CSP = ("default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; "
       "frame-ancestors 'none'; form-action 'self'; base-uri 'self'")


def create_app(store: Store | None = None, settings: Settings | None = None, testing: bool = False) -> Flask:
    settings = settings or Settings.from_env()
    app = Flask(__name__)
    insecure_key = settings.secret_key in ("dev-only-change-me", "change-me-to-a-long-string") or len(settings.secret_key) < 16
    if insecure_key and getattr(settings, "is_production", False) and not testing:
        raise RuntimeError("APP_ENV=production needs a strong FLASK_SECRET_KEY (16+ random characters) in .env.")
    app.config.update(SECRET_KEY=settings.secret_key, TESTING=testing, SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SAMESITE="Lax", PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
                      SESSION_COOKIE_SECURE=bool(getattr(settings, "https", False)), CSRF_EXEMPT_PATHS=set())
    if insecure_key and not testing:
        log.warning("FLASK_SECRET_KEY is not set (or too weak): using an insecure development key. Fix it in .env before deploying.")
    if getattr(settings, "trust_proxy", False):                 # real client IP / https scheme behind a reverse proxy
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    app.extensions["store"] = store or get_store(settings)
    app.extensions["settings"] = settings

    from .auth import bp as auth_bp
    from .routes import bp as main_bp
    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)

    # ---- CSRF: every POST must carry the token stored in the session
    def csrf_token() -> str:
        if "_csrf" not in session:
            session["_csrf"] = secrets.token_urlsafe(32)
        return session["_csrf"]

    app.jinja_env.globals["csrf_token"] = csrf_token          # global so imported macros can use it

    @app.before_request
    def check_csrf():
        if request.method == "POST" and request.path not in app.config["CSRF_EXEMPT_PATHS"]:
            sent = request.form.get("_csrf", "")
            if not sent or not secrets.compare_digest(sent, session.get("_csrf", "")):
                return render_template("error.html", code=400, message="Your session expired. Please go back and try again."), 400

    @app.after_request
    def security_headers(resp):
        resp.headers.update({"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff",
                             "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin"})
        return resp

    @app.context_processor
    def inject():
        return {"today": settings.today(),
                "manager": {"id": session.get("manager_id"), "name": session.get("manager_name")}
                if session.get("manager_id") else None}

    @app.template_filter("fmt_date")
    def fmt_date(d, pattern="%a %d %b"):
        return d.strftime(pattern) if isinstance(d, (date, datetime)) else "—"

    @app.template_filter("status_label")
    def status_label(s):
        return STATUS_LABELS.get(s, s)

    for code, msg in ((403, "You don't have access to this page."), (404, "We couldn't find that page."),
                      (501, "This feature needs an extra package. Run: pip install -r requirements.txt"),
                      (500, "Something went wrong on our side.")):
        app.register_error_handler(code, lambda e, c=code, m=msg: (render_template("error.html", code=c, message=m), c))
    return app
