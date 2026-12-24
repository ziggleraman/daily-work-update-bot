"""Builds the Slack Bolt app."""
from __future__ import annotations

import logging

from config import Settings
from core.store import Store

from .deps import Deps
from .handlers import register

log = logging.getLogger(__name__)


def create_bolt_app(settings: Settings, store: Store):
    """Create a Bolt ``App`` with all handlers registered. Needs ``slack-bolt`` and a bot token."""
    if not settings.slack_bot_token:
        raise RuntimeError("SLACK_BOT_TOKEN is missing. Copy .env.example to .env and fill it in (see README).")
    from slack_bolt import App

    client = None
    try:                                     # wait and retry automatically when Slack answers "rate limited"
        from slack_sdk import WebClient
        from slack_sdk.http_retry.builtin_handlers import RateLimitErrorRetryHandler
        client = WebClient(token=settings.slack_bot_token, retry_handlers=[RateLimitErrorRetryHandler(max_retry_count=2)])
    except Exception:                        # older slack_sdk: fall back to the default client
        log.info("Rate-limit retry handler not available; using the default Slack client")

    app = App(token=None if client else settings.slack_bot_token, client=client,
              signing_secret=settings.slack_signing_secret or None,
              request_verification_enabled=bool(settings.slack_signing_secret))
    register(app, Deps(store, settings))

    @app.error
    def on_error(error, body):
        log.exception("Unhandled Slack error: %s", error)

    return app
