"""Starts the app on a Windows server. setup-windows.ps1 runs this at every start-up."""
import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load_settings(path):
    for line in path.read_text(encoding="utf-8").splitlines():
        name, separator, value = line.partition("=")
        if separator and not line.startswith("#"):
            os.environ[name.strip()] = value.strip()


def main():
    load_settings(HERE / "settings.env")
    data = Path(os.environ["DATA_DIR"])
    data.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("DATABASE_PATH", str(data / "app.sqlite3"))
    os.environ.setdefault("HEADINGS_PATH", str(data / "headings.json"))
    os.environ.setdefault("VIDEO_DIR", str(data / "videos"))
    os.environ.setdefault("DAILY_BACKUP", "1")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[RotatingFileHandler(data / "app.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8")],
    )
    try:
        from waitress import serve

        from app import app

        # Only this computer can reach port 8000. Caddy takes requests from the internet over HTTPS.
        serve(app, host="127.0.0.1", port=8000, threads=32)
    except Exception:
        logging.exception("The app could not start")
        sys.exit(1)


if __name__ == "__main__":
    main()
