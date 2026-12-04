"""Flask application entry point for Real-Time Vehicle Analytics."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from flask import Flask
from flask_cors import CORS

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.routes.analytics import analytics_bp
from database.db import load_env_file


def create_app() -> Flask:
    """Create and configure the Flask REST API application."""
    load_env_file(PROJECT_ROOT / ".env")

    app = Flask(__name__)
    cors_raw = os.getenv(
        "CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173",
    )
    origins = [o.strip() for o in cors_raw.split(",") if o.strip()] or "*"
    CORS(app, resources={r"/api/*": {"origins": origins}})

    app.register_blueprint(analytics_bp)

    @app.get("/")
    def index():
        return {
            "service": "Real-Time Vehicle Analytics API",
            "endpoints": [
                "/api/health",
                "/api/analytics/summary",
                "/api/vehicles",
            ],
        }

    return app


def main() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    app = create_app()
    host = os.getenv("FLASK_HOST", "127.0.0.1")
    port = int(os.getenv("FLASK_PORT", "5000"))
    app.run(host=host, port=port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
