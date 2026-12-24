"""One command for local development: manager dashboard + Slack bot (Socket Mode) + scheduler, in one process.

  python run_dev.py
Needs SLACK_BOT_TOKEN and SLACK_APP_TOKEN in .env. Without them it still starts the dashboard so you can look around."""
import logging
import sys
import threading
import time

from werkzeug.serving import make_server

from bot.runtime import NO_MANAGER_HINT, has_manager_login, start_scheduler
from config import Settings
from core.logging_setup import setup_logging
from core.store import get_store
from web import create_app

log = logging.getLogger("run_dev")


def main() -> int:
    settings = Settings.from_env()
    setup_logging(settings.log_level)
    store = get_store(settings)
    web = make_server(settings.host, settings.port, create_app(store, settings), threaded=True)
    threading.Thread(target=web.serve_forever, name="web", daemon=True).start()
    print(f"Dashboard: http://{settings.host}:{settings.port}")
    if not has_manager_login(store):
        print(NO_MANAGER_HINT)

    if not (settings.slack_bot_token and settings.slack_app_token):
        print("Slack tokens are not set in .env (SLACK_BOT_TOKEN and SLACK_APP_TOKEN): dashboard only. Press Ctrl+C to stop.")
        try:
            while True:                       # short waits: an untimed wait() cannot be interrupted by Ctrl+C on Windows
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        web.shutdown()
        return 0
    try:
        from slack_bolt.adapter.socket_mode import SocketModeHandler
        from bot.app import create_bolt_app
    except ImportError:
        print("Slack Bolt is not installed. Run:  pip install -r requirements.txt")
        return 1
    app = create_bolt_app(settings, store)
    start_scheduler(settings, store, app.client)
    print("Slack bot connected (Socket Mode). Press Ctrl+C to stop.")
    try:
        SocketModeHandler(app, settings.slack_app_token).start()
    except KeyboardInterrupt:
        pass
    web.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
