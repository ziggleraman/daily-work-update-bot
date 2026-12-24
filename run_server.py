"""Production-style start: dashboard + Slack HTTP endpoint + scheduler in one process (uses waitress if installed).

  python run_server.py
Slack must be able to reach  {WEB_BASE_URL}/slack/events  (see docs/DEPLOYMENT.md)."""
import sys

from bot.runtime import NO_MANAGER_HINT, has_manager_login
from config import Settings
from core.logging_setup import setup_logging
from core.store import get_store
from server import create_server


def main() -> int:
    settings = Settings.from_env()
    setup_logging(settings.log_level)
    store = get_store(settings)
    try:
        app = create_server(settings, store, start_jobs=settings.scheduler_enabled)
    except RuntimeError as exc:
        print(f"Cannot start: {exc}")
        return 1
    if not has_manager_login(store):
        print(NO_MANAGER_HINT)
    try:
        from waitress import serve
    except ImportError:
        print("waitress is not installed (pip install waitress): using Flask's development server. Fine for testing only.")
        app.run(host=settings.host, port=settings.port, debug=False)
        return 0
    print(f"Serving on http://{settings.host}:{settings.port}  (Slack endpoint: /slack/events, health: /healthz)")
    serve(app, host=settings.host, port=settings.port, threads=8)
    return 0


if __name__ == "__main__":
    sys.exit(main())
