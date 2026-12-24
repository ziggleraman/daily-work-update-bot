"""Start ONLY the Slack bot (Socket Mode, no public URL needed) + scheduler. For dashboard + bot together use run_dev.py"""
import sys

from bot.runtime import start_scheduler
from config import Settings
from core.logging_setup import setup_logging
from core.store import get_store


def main() -> int:
    settings = Settings.from_env()
    setup_logging(settings.log_level)
    if not settings.slack_app_token:
        print("SLACK_APP_TOKEN is missing. See README step 'Create the Slack app' (Socket Mode needs an app-level token).")
        return 1
    try:
        from slack_bolt.adapter.socket_mode import SocketModeHandler
        from bot.app import create_bolt_app
    except ImportError:
        print("Slack Bolt is not installed. Run:  pip install -r requirements.txt")
        return 1
    store = get_store(settings)                       # one store shared by the bot and the scheduler
    try:
        app = create_bolt_app(settings, store)
    except RuntimeError as exc:
        print(exc)
        return 1
    start_scheduler(settings, store, app.client)
    print("Bot is running. Press Ctrl+C to stop.")
    SocketModeHandler(app, settings.slack_app_token).start()
    return 0


if __name__ == "__main__":
    sys.exit(main())
