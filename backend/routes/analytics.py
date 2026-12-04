"""REST API endpoints for vehicle analytics dashboard."""

from __future__ import annotations

import logging
from typing import Any

from flask import Blueprint, jsonify, request

from database.db import DatabaseConfig, VehicleDatabase

logger = logging.getLogger(__name__)

analytics_bp = Blueprint("analytics", __name__, url_prefix="/api")


def _open_db() -> VehicleDatabase:
    config = DatabaseConfig.from_env(".env")
    db = VehicleDatabase(config)
    db.connect()
    return db


@analytics_bp.get("/health")
def health_check():
    """Return backend and PostgreSQL connectivity status."""
    db = None
    try:
        db = _open_db()
        columns = db.verify_schema()
        return jsonify(
            {
                "status": "ok",
                "database": "connected",
                "table": "vehicles",
                "columns": columns,
            }
        )
    except Exception as exc:
        logger.error("Health check failed: %s", exc)
        return jsonify({"status": "error", "database": "disconnected", "detail": str(exc)}), 503
    finally:
        if db is not None:
            db.close()


@analytics_bp.get("/analytics/summary")
def analytics_summary():
    """Return total counts, vehicle type breakdown, color breakdown, IN/OUT, and recent rows."""
    raw_limit = request.args.get("limit", "25")
    try:
        limit = max(1, min(200, int(raw_limit)))
    except ValueError:
        limit = 25

    db = None
    try:
        db = _open_db()
        summary = db.get_analytics_summary(recent_limit=limit)
        return jsonify(summary)
    except Exception as exc:
        logger.error("Failed to fetch analytics summary: %s", exc)
        return jsonify({"error": "Failed to fetch analytics summary", "detail": str(exc)}), 500
    finally:
        if db is not None:
            db.close()


@analytics_bp.get("/vehicles")
def list_vehicles():
    """Return recent vehicle records with optional type, color, and direction filters."""
    raw_limit = request.args.get("limit", "50")
    try:
        limit = max(1, min(500, int(raw_limit)))
    except ValueError:
        limit = 50

    vtype = request.args.get("type", "").strip()
    color = request.args.get("color", "").strip()
    direction = request.args.get("direction", "").strip().upper()

    clauses: list[str] = []
    params: list[Any] = []

    if vtype:
        clauses.append("LOWER(vehicle_type) = LOWER(%s)")
        params.append(vtype)
    if color:
        clauses.append("LOWER(vehicle_color) = LOWER(%s)")
        params.append(color)
    if direction in ("IN", "OUT"):
        clauses.append("UPPER(direction) = %s")
        params.append(direction)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    query = f"""
        SELECT id, vehicle_id, vehicle_type, vehicle_color, direction, timestamp
        FROM vehicles
        {where_sql}
        ORDER BY id DESC
        LIMIT %s;
    """
    params.append(limit)

    db = None
    try:
        db = _open_db()
        conn = db.connect()
        with conn.cursor() as cur:
            cur.execute(query, tuple(params))
            rows = cur.fetchall()

        records = [
            {
                "id": row[0],
                "vehicle_id": row[1],
                "vehicle_type": row[2],
                "vehicle_color": row[3],
                "direction": row[4],
                "timestamp": row[5].isoformat() if hasattr(row[5], "isoformat") else row[5],
            }
            for row in rows
        ]
        return jsonify({"count": len(records), "vehicles": records})
    except Exception as exc:
        logger.error("Failed to query vehicles: %s", exc)
        return jsonify({"error": "Failed to query vehicles", "detail": str(exc)}), 500
    finally:
        if db is not None:
            db.close()
