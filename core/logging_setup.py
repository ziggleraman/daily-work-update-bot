"""Console + rotating log file (logs/app.log), used by every runner."""
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

_done = False


def setup_logging(level: str = "INFO", log_dir: str | Path = "logs") -> None:
    global _done
    if _done:
        return
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)
    try:
        Path(log_dir).mkdir(parents=True, exist_ok=True)
        f = RotatingFileHandler(Path(log_dir) / "app.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
        f.setFormatter(fmt)
        root.addHandler(f)
    except OSError:                                             # read-only folder: console logging is enough
        root.warning("Could not write logs/app.log; logging to the console only.")
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    _done = True
