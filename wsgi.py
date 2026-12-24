"""WSGI entry point for production servers:  waitress-serve --port=8000 wsgi:app   (or gunicorn wsgi:app)

Run ONE worker/process: the scheduler lives inside it (duplicates would be harmless, but pointless)."""
from config import Settings
from core.logging_setup import setup_logging
from server import create_server

_settings = Settings.from_env()
setup_logging(_settings.log_level)
app = create_server(_settings, start_jobs=_settings.scheduler_enabled)
