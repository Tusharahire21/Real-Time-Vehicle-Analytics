"""PostgreSQL persistence layer for tracked vehicle analytics events.

Reads all database credentials from environment variables (optionally loaded
from a local ``.env`` file). Never hardcodes passwords and never deletes or
resets existing PostgreSQL data.
"""

from __future__ import annotations

import logging
import os
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import psycopg2
from psycopg2.extensions import connection as PgConnection

logger = logging.getLogger(__name__)

REQUIRED_COLUMNS = (
    "id",
    "vehicle_id",
    "vehicle_type",
    "vehicle_color",
    "direction",
    "timestamp",
)


def load_env_file(env_path: str | Path = ".env") -> bool:
    """Load key=value pairs from a local .env file without overriding OS env vars.

    Empty values (e.g. ``DB_PASSWORD=``) are skipped so they do not mask real
    environment variables or appear configured when blank.
    """
    path = Path(env_path)
    if not path.is_file():
        return False

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()

        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]

        if not key or not value:
            continue

        if key not in os.environ or not os.environ[key]:
            os.environ[key] = value

    return True


@dataclass(frozen=True)
class DatabaseConfig:
    """PostgreSQL connection and deduplication configuration."""

    host: str
    port: int
    dbname: str
    user: str
    password: str
    dedup_window_seconds: int = 30

    @classmethod
    def from_env(cls, env_path: str | Path = ".env") -> "DatabaseConfig":
        """Build configuration from environment variables (loading .env if present)."""
        load_env_file(env_path)

        host = os.getenv("DB_HOST", "127.0.0.1").strip() or "127.0.0.1"
        port_raw = os.getenv("DB_PORT", "5432").strip() or "5432"
        dbname = os.getenv("DB_NAME", "vehicle_analytics").strip() or "vehicle_analytics"
        user = os.getenv("DB_USER", "postgres").strip() or "postgres"
        password = os.getenv("DB_PASSWORD") or os.getenv("PGPASSWORD") or ""
        dedup_raw = os.getenv("DB_DEDUP_WINDOW_SEC", "30").strip() or "30"

        if not password:
            raise ValueError(
                "Missing database password. Set DB_PASSWORD in your environment "
                "or in the local .env file (never hardcode credentials)."
            )

        try:
            port = int(port_raw)
        except ValueError as exc:
            raise ValueError(f"Invalid DB_PORT value: {port_raw!r}") from exc

        try:
            dedup_window = max(0, int(dedup_raw))
        except ValueError as exc:
            raise ValueError(
                f"Invalid DB_DEDUP_WINDOW_SEC value: {dedup_raw!r}"
            ) from exc

        return cls(
            host=host,
            port=port,
            dbname=dbname,
            user=user,
            password=password,
            dedup_window_seconds=dedup_window,
        )


@dataclass(frozen=True)
class VehicleEvent:
    """Single unique tracked vehicle event ready for database storage."""

    vehicle_id: int
    vehicle_type: str
    vehicle_color: str
    direction: str
    timestamp: Optional[datetime] = None

    def normalized(self) -> "VehicleEvent":
        """Return a sanitized copy with consistent casing and non-null timestamp."""
        direction_clean = self.direction.strip().upper()
        if direction_clean not in {"IN", "OUT"}:
            raise ValueError(f"Invalid direction {self.direction!r}; expected 'IN' or 'OUT'.")

        ts = self.timestamp or datetime.now().astimezone()
        return VehicleEvent(
            vehicle_id=int(self.vehicle_id),
            vehicle_type=self.vehicle_type.strip().title() or "Vehicle",
            vehicle_color=self.vehicle_color.strip().title() or "Unknown",
            direction=direction_clean,
            timestamp=ts,
        )


class VehicleDatabase:
    """Safe, deduplicating PostgreSQL writer for the ``vehicles`` table."""

    def __init__(
        self,
        config: DatabaseConfig,
        max_session_history: int = 2000,
    ) -> None:
        self.config = config
        self.max_session_history = max(100, int(max_session_history))
        self._conn: Optional[PgConnection] = None
        # Bounded OrderedDict preserves O(1) lookup and bounds RAM on long runs.
        self._session_seen: OrderedDict[tuple[int, str], int] = OrderedDict()

    def connect(self) -> PgConnection:
        """Open (or reuse) a PostgreSQL connection."""
        if self._conn is not None and self._conn.closed == 0:
            return self._conn

        self._conn = psycopg2.connect(
            host=self.config.host,
            port=self.config.port,
            dbname=self.config.dbname,
            user=self.config.user,
            password=self.config.password,
            connect_timeout=5,
        )
        self._conn.autocommit = False
        return self._conn

    def close(self) -> None:
        """Close the active PostgreSQL connection cleanly."""
        if self._conn is not None and self._conn.closed == 0:
            try:
                self._conn.close()
            finally:
                self._conn = None

    def __enter__(self) -> "VehicleDatabase":
        self.connect()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    def verify_schema(self, conn: Optional[PgConnection] = None) -> list[str]:
        """Verify ``vehicles`` table exists and contains all expected columns.

        Read-only check: never alters, truncates, or deletes existing data.
        """
        active_conn = conn or self.connect()
        with active_conn.cursor() as cur:
            cur.execute(
                """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'vehicles'
                ORDER BY ordinal_position;
                """
            )
            columns = [row[0] for row in cur.fetchall()]

        if not columns:
            raise RuntimeError(
                f"Table 'vehicles' was not found in database '{self.config.dbname}'."
            )

        missing = [col for col in REQUIRED_COLUMNS if col not in columns]
        if missing:
            raise RuntimeError(
                f"Table 'vehicles' is missing expected columns: {missing}. "
                f"Found columns: {columns}"
            )
        return columns

    def _remember_seen(self, key: tuple[int, str], row_id: int) -> None:
        self._session_seen[key] = row_id
        self._session_seen.move_to_end(key)
        while len(self._session_seen) > self.max_session_history:
            self._session_seen.popitem(last=False)

    def insert_vehicle_event(
        self,
        event: VehicleEvent,
        conn: Optional[PgConnection] = None,
        commit: Optional[bool] = None,
    ) -> tuple[bool, Optional[int]]:
        """Insert a unique tracked vehicle event if not already recorded.

        Args:
            event: VehicleEvent to persist.
            conn: Optional externally managed connection (e.g. for rolled-back tests).
            commit: Whether to commit after insertion. Defaults to True when using
                the internal connection, and False when ``conn`` is supplied.

        Returns:
            ``(inserted, row_id)`` where ``inserted`` is False if skipped as a
            duplicate for the same tracking event.
        """
        normalized = event.normalized()
        dedup_key = (normalized.vehicle_id, normalized.direction)

        if dedup_key in self._session_seen:
            existing_id = self._session_seen[dedup_key]
            logger.debug(
                "Skipped duplicate in-session event for vehicle_id=%s direction=%s (row_id=%s)",
                normalized.vehicle_id,
                normalized.direction,
                existing_id,
            )
            return False, existing_id

        managed_internally = conn is None
        active_conn = conn or self.connect()
        should_commit = managed_internally if commit is None else commit

        event_ts = normalized.timestamp or datetime.now().astimezone()
        window_start = event_ts - timedelta(seconds=self.config.dedup_window_seconds)
        dir_code = 1 if normalized.direction == "IN" else 2

        try:
            with active_conn.cursor() as cur:
                # Serialize concurrent inserts for the same (vehicle_id, direction).
                cur.execute(
                    "SELECT pg_advisory_xact_lock(%s, %s);",
                    (normalized.vehicle_id, dir_code),
                )

                if self.config.dedup_window_seconds > 0:
                    cur.execute(
                        """
                        SELECT id
                        FROM vehicles
                        WHERE vehicle_id = %s
                          AND direction = %s
                          AND timestamp >= %s
                        ORDER BY id DESC
                        LIMIT 1;
                        """,
                        (normalized.vehicle_id, normalized.direction, window_start),
                    )
                    existing = cur.fetchone()
                    if existing is not None:
                        existing_id = int(existing[0])
                        if should_commit:
                            active_conn.commit()
                        self._remember_seen(dedup_key, existing_id)
                        logger.info(
                            "Duplicate DB event prevented for vehicle_id=%s direction=%s (existing id=%s)",
                            normalized.vehicle_id,
                            normalized.direction,
                            existing_id,
                        )
                        return False, existing_id

                cur.execute(
                    """
                    INSERT INTO vehicles
                        (vehicle_id, vehicle_type, vehicle_color, direction, timestamp)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING id;
                    """,
                    (
                        normalized.vehicle_id,
                        normalized.vehicle_type,
                        normalized.vehicle_color,
                        normalized.direction,
                        event_ts,
                    ),
                )
                row_id = int(cur.fetchone()[0])

            if should_commit:
                active_conn.commit()

            self._remember_seen(dedup_key, row_id)
            return True, row_id

        except psycopg2.Error:
            if should_commit:
                active_conn.rollback()
            raise

    def fetch_recent_vehicles(
        self,
        limit: int = 20,
        conn: Optional[PgConnection] = None,
    ) -> list[dict[str, Any]]:
        """Return recent rows from ``vehicles`` for diagnostics."""
        active_conn = conn or self.connect()
        with active_conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, vehicle_id, vehicle_type, vehicle_color, direction, timestamp
                FROM vehicles
                ORDER BY id DESC
                LIMIT %s;
                """,
                (max(1, int(limit)),),
            )
            rows = cur.fetchall()

        return [
            {
                "id": row[0],
                "vehicle_id": row[1],
                "vehicle_type": row[2],
                "vehicle_color": row[3],
                "direction": row[4],
                "timestamp": row[5],
            }
            for row in rows
        ]

    def get_analytics_summary(
        self,
        recent_limit: int = 25,
        conn: Optional[PgConnection] = None,
    ) -> dict[str, Any]:
        """Return aggregated dashboard metrics and recent records from ``vehicles``."""
        active_conn = conn or self.connect()
        with active_conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM vehicles;")
            total_vehicles = int(cur.fetchone()[0])

            cur.execute(
                """
                SELECT LOWER(COALESCE(vehicle_type, 'unknown')) AS vtype, COUNT(*)
                FROM vehicles
                GROUP BY 1;
                """
            )
            type_rows = cur.fetchall()

            cur.execute(
                """
                SELECT COALESCE(NULLIF(TRIM(vehicle_color), ''), 'Unknown') AS color, COUNT(*)
                FROM vehicles
                GROUP BY 1
                ORDER BY COUNT(*) DESC, color ASC;
                """
            )
            color_rows = cur.fetchall()

            cur.execute(
                """
                SELECT UPPER(COALESCE(direction, 'UNKNOWN')) AS dir, COUNT(*)
                FROM vehicles
                GROUP BY 1;
                """
            )
            dir_rows = cur.fetchall()

        vehicle_types = {
            "Car": 0,
            "Motorcycle": 0,
            "Bus": 0,
            "Truck": 0,
        }
        for raw_type, count in type_rows:
            key = str(raw_type).strip().lower()
            if key == "car":
                vehicle_types["Car"] += int(count)
            elif key in ("motorcycle", "motorbike"):
                vehicle_types["Motorcycle"] += int(count)
            elif key == "bus":
                vehicle_types["Bus"] += int(count)
            elif key == "truck":
                vehicle_types["Truck"] += int(count)
            else:
                label = key.title() or "Other"
                vehicle_types[label] = vehicle_types.get(label, 0) + int(count)

        directions = {"IN": 0, "OUT": 0}
        for raw_dir, count in dir_rows:
            d = str(raw_dir).strip().upper()
            if d in directions:
                directions[d] += int(count)
            else:
                directions[d] = int(count)

        color_breakdown = [
            {"color": str(color).strip().title(), "count": int(count)}
            for color, count in color_rows
        ]

        recent = self.fetch_recent_vehicles(limit=recent_limit, conn=active_conn)
        for item in recent:
            ts = item.get("timestamp")
            if isinstance(ts, datetime):
                item["timestamp"] = ts.isoformat()

        return {
            "total_vehicles": total_vehicles,
            "vehicle_types": vehicle_types,
            "directions": directions,
            "color_breakdown": color_breakdown,
            "recent_vehicles": recent,
            "generated_at": datetime.now().astimezone().isoformat(),
        }
