"""Run the Fergie town portal.

    python run.py

Serves the Flask app on http://localhost:8787 (debug off).
Set FERGIE_SECRET in production; a dev fallback is used if unset.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.app import app  # noqa: E402


if __name__ == "__main__":
    host = os.environ.get("FERGIE_HOST") or "127.0.0.1"
    port = int(os.environ.get("FERGIE_PORT") or os.environ.get("PORT") or 8787)
    app.run(host=host, port=port, debug=False)
