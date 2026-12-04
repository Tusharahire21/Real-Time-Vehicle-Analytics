"""PostgreSQL integration tests for VehicleDatabase.

Verifies schema compatibility, single vehicle event insertion, and duplicate
prevention without deleting or resetting any existing PostgreSQL data.

Usage:
    # Default safe mode (runs inside a rolled-back transaction):
    .\\venv\\Scripts\\python.exe tests\\test_db_integration.py

    # Optional committed insert check (adds one sample row without deleting data):
    .\\venv\\Scripts\\python.exe tests\\test_db_integration.py --commit
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database.db import DatabaseConfig, VehicleDatabase, VehicleEvent


def run_integration_test(commit_changes: bool = False) -> None:
    config = DatabaseConfig.from_env(PROJECT_ROOT / ".env")
    db = VehicleDatabase(config)

    conn = db.connect()
    try:
        columns = db.verify_schema(conn=conn)
        print(f"[OK] Verified 'vehicles' table columns: {columns}")

        # Unique synthetic vehicle_id using epoch modulo so it won't collide with prior runs.
        test_vehicle_id = 900000 + (int(time.time()) % 90000)
        event = VehicleEvent(
            vehicle_id=test_vehicle_id,
            vehicle_type="Car",
            vehicle_color="White",
            direction="IN",
            timestamp=datetime.now().astimezone(),
        )

        # 1. First insert should succeed.
        inserted_1, row_id_1 = db.insert_vehicle_event(
            event, conn=conn, commit=commit_changes
        )
        assert inserted_1 is True and row_id_1 is not None, (
            f"Expected first insert to succeed, got inserted={inserted_1}, row_id={row_id_1}"
        )
        print(f"[OK] First insert succeeded (row_id={row_id_1}, vehicle_id={test_vehicle_id})")

        # 2. Second insert via same VehicleDatabase instance (in-memory dedup).
        inserted_2, row_id_2 = db.insert_vehicle_event(
            event, conn=conn, commit=commit_changes
        )
        assert inserted_2 is False and row_id_2 == row_id_1, (
            f"Expected in-session duplicate skip, got inserted={inserted_2}, row_id={row_id_2}"
        )
        print(f"[OK] In-session duplicate prevented (existing row_id={row_id_2})")

        # 3. Third insert via a fresh VehicleDatabase instance (DB-level dedup window).
        fresh_db = VehicleDatabase(config)
        inserted_3, row_id_3 = fresh_db.insert_vehicle_event(
            event, conn=conn, commit=commit_changes
        )
        assert inserted_3 is False and row_id_3 == row_id_1, (
            f"Expected DB-level duplicate skip, got inserted={inserted_3}, row_id={row_id_3}"
        )
        print(f"[OK] DB-level duplicate prevented (existing row_id={row_id_3})")

        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, vehicle_id, vehicle_type, vehicle_color, direction, timestamp "
                "FROM vehicles WHERE id = %s;",
                (row_id_1,),
            )
            saved_row = cur.fetchone()
            assert saved_row is not None, "Inserted row could not be queried back."
            print(f"[OK] Queried back row: {saved_row}")

        if not commit_changes:
            conn.rollback()
            print("[OK] Transaction rolled back cleanly (existing PostgreSQL data untouched).")
        else:
            print("[OK] Committed test row to PostgreSQL (existing data preserved).")
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Test PostgreSQL vehicle event integration.")
    parser.add_argument(
        "--commit",
        action="store_true",
        help="Commit the test insertion instead of rolling back.",
    )
    args = parser.parse_args()
    run_integration_test(commit_changes=args.commit)


if __name__ == "__main__":
    main()
