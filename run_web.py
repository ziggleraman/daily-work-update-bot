"""Start ONLY the manager web dashboard (http://localhost:5000). For dashboard + Slack together use run_dev.py

  python run_web.py          # real database (create a manager login first: python manage.py create-manager ...)
  python run_web.py --demo   # throw-away fictional data, login: manager / manager-demo-123
"""
import sys

from bot.runtime import NO_MANAGER_HINT, has_manager_login
from config import Settings
from core.demo import DEMO_PASSWORD, DEMO_USERNAME
from core.logging_setup import setup_logging
from web import create_app

if __name__ == "__main__":
    settings = Settings.from_env()
    if "--demo" in sys.argv:
        settings = Settings(**{**settings.__dict__, "store_backend": "memory"})
        print(f"DEMO MODE: fictional data that resets on restart. Login: {DEMO_USERNAME} / {DEMO_PASSWORD}")
    setup_logging(settings.log_level)
    app = create_app(settings=settings)
    if not has_manager_login(app.extensions["store"]):
        print(NO_MANAGER_HINT)
    app.run(host=settings.host, port=settings.port, debug=False)
