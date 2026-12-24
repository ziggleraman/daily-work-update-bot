"""One Flask application = manager dashboard + Slack events endpoint + health check.

Use this for production / "HTTP mode": Slack sends events, slash commands and button clicks to
``POST {WEB_BASE_URL}/slack/events``. For local development without a public URL use ``run_dev.py`` (Socket Mode).
"""
from __future__ import annotations

import logging

from flask import Flask, jsonify, request

from bot.runtime import start_scheduler
from config import Settings
from core.store import Store, get_store
from web import create_app

log = logging.getLogger(__name__)


def create_server(settings: Settings | None = None, store: Store | None = None, slack_handler=None,
                  start_jobs: bool = False, testing: bool = False) -> Flask:
    settings = settings or Settings.from_env()
    store = store or get_store(settings)
    app = create_app(store, settings, testing=testing)

    @app.route("/healthz")
    def healthz():
        try:
            store.list_employees()
            return jsonify(status="ok", database="ok")
        except Exception:                                   # noqa: BLE001 - report, never crash the probe
            log.exception("Health check failed")
            return jsonify(status="error", database="error"), 503

    bolt = None
    if slack_handler is None and settings.slack_bot_token:
        if not settings.slack_signing_secret:
            raise RuntimeError("SLACK_SIGNING_SECRET is required when Slack calls this server (HTTP mode). "
                               "Find it in your Slack app under Basic Information.")
        from slack_bolt.adapter.flask import SlackRequestHandler
        from bot.app import create_bolt_app
        bolt = create_bolt_app(settings, store)
        slack_handler = SlackRequestHandler(bolt)
    if slack_handler is not None:
        app.config["CSRF_EXEMPT_PATHS"].add("/slack/events")      # Slack proves itself with a signature, not a CSRF token
        app.add_url_rule("/slack/events", "slack_events", lambda: slack_handler.handle(request), methods=["POST"])
        app.extensions["slack_handler"] = slack_handler
    else:
        log.warning("No SLACK_BOT_TOKEN: running the dashboard only (no Slack endpoint).")
    if start_jobs and bolt is not None:
        app.extensions["scheduler"] = start_scheduler(settings, store, bolt.client)
    return app
