"""Offline unit tests for CV pipeline components and env configuration."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cv_pipeline.color_classifier import TrackAttributeAggregator, classify_color
from cv_pipeline.direction_counter import LineConfig, LineCrossingCounter
from database.db import DatabaseConfig, VehicleEvent, load_env_file


class TestEnvAndConfig(unittest.TestCase):
    def test_missing_password_raises_value_error(self) -> None:
        old_db_pw = os.environ.pop("DB_PASSWORD", None)
        old_pg_pw = os.environ.pop("PGPASSWORD", None)
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                env_file = Path(tmpdir) / ".env"
                env_file.write_text("DB_HOST=127.0.0.1\nDB_PASSWORD=\n", encoding="utf-8")
                with self.assertRaises(ValueError):
                    DatabaseConfig.from_env(env_file)
        finally:
            if old_db_pw is not None:
                os.environ["DB_PASSWORD"] = old_db_pw
            if old_pg_pw is not None:
                os.environ["PGPASSWORD"] = old_pg_pw

    def test_os_env_takes_precedence_over_dotenv(self) -> None:
        old_host = os.environ.get("DB_HOST")
        old_pw = os.environ.get("DB_PASSWORD")
        try:
            os.environ["DB_HOST"] = "10.0.0.5"
            os.environ["DB_PASSWORD"] = "temp_test_secret"
            with tempfile.TemporaryDirectory() as tmpdir:
                env_file = Path(tmpdir) / ".env"
                env_file.write_text(
                    "DB_HOST=192.168.1.99\nDB_PASSWORD=file_secret\n",
                    encoding="utf-8",
                )
                load_env_file(env_file)
                cfg = DatabaseConfig.from_env(env_file)
                self.assertEqual(cfg.host, "10.0.0.5")
                self.assertEqual(cfg.password, "temp_test_secret")
        finally:
            if old_host is None:
                os.environ.pop("DB_HOST", None)
            else:
                os.environ["DB_HOST"] = old_host
            if old_pw is None:
                os.environ.pop("DB_PASSWORD", None)
            else:
                os.environ["DB_PASSWORD"] = old_pw

    def test_vehicle_event_normalization(self) -> None:
        evt = VehicleEvent(
            vehicle_id=42,
            vehicle_type="car",
            vehicle_color="white",
            direction="in",
        ).normalized()
        self.assertEqual(evt.vehicle_type, "Car")
        self.assertEqual(evt.vehicle_color, "White")
        self.assertEqual(evt.direction, "IN")
        self.assertIsNotNone(evt.timestamp)


class TestColorClassifier(unittest.TestCase):
    def _solid_crop(self, bgr: tuple[int, int, int]) -> np.ndarray:
        img = np.zeros((60, 60, 3), dtype=np.uint8)
        img[:, :] = bgr
        return img

    def test_achromatic_colors(self) -> None:
        self.assertEqual(classify_color(self._solid_crop((230, 230, 230))), "White")
        self.assertEqual(classify_color(self._solid_crop((45, 45, 45))), "Black")
        self.assertEqual(classify_color(self._solid_crop((130, 130, 130))), "Grey")

    def test_chromatic_colors(self) -> None:
        self.assertEqual(classify_color(self._solid_crop((20, 20, 210))), "Red")
        self.assertEqual(classify_color(self._solid_crop((210, 40, 20))), "Blue")
        self.assertEqual(classify_color(self._solid_crop((30, 190, 30))), "Green")

    def test_attribute_aggregator_majority_vote(self) -> None:
        agg = TrackAttributeAggregator()
        agg.update(1, "Car", "Unknown")
        agg.update(1, "Car", "White")
        t, c = agg.update(1, "Car", "White")
        self.assertEqual((t, c), ("Car", "White"))


class TestLineCrossingCounter(unittest.TestCase):
    def test_inbound_outbound_and_deduplication(self) -> None:
        counter = LineCrossingCounter(
            LineConfig(x1=0.1, y1=0.6, x2=0.9, y2=0.6),
            min_hits=2,
        )
        w, h = 1000, 1000  # Line at y = 600, x from 100..900

        # Frame 1: Track 1 above line, Track 2 below line
        evts = counter.update(
            [
                (1, (480, 500, 520, 560), "Car", "White"),  # cy = 530
                (2, (280, 630, 320, 690), "Truck", "Blue"),  # cy = 660
            ],
            w,
            h,
        )
        self.assertEqual(evts, [])

        # Frame 2: Track 1 crosses downward -> IN; Track 2 crosses upward -> OUT
        evts = counter.update(
            [
                (1, (480, 610, 520, 670), "Car", "White"),  # cy = 640
                (2, (280, 520, 320, 580), "Truck", "Blue"),  # cy = 550
            ],
            w,
            h,
        )
        self.assertEqual(len(evts), 2)
        by_id = {e.track_id: e for e in evts}
        self.assertEqual(by_id[1].direction, "IN")
        self.assertEqual(by_id[2].direction, "OUT")

        # Frame 3: Jitter back across the line must NOT double-count Track 1
        evts = counter.update(
            [(1, (480, 520, 520, 580), "Car", "White")],
            w,
            h,
        )
        self.assertEqual(evts, [])
        self.assertEqual(counter.in_count, 1)
        self.assertEqual(counter.out_count, 1)

    def test_warmup_crossing_not_missed(self) -> None:
        counter = LineCrossingCounter(
            LineConfig(x1=0.1, y1=0.6, x2=0.9, y2=0.6),
            min_hits=3,
        )
        w, h = 1000, 1000
        self.assertEqual(counter.update([(7, (480, 500, 520, 560), "Bus", "Red")], w, h), [])
        self.assertEqual(counter.update([(7, (480, 590, 520, 650), "Bus", "Red")], w, h), [])
        evts = counter.update([(7, (480, 650, 520, 710), "Bus", "Red")], w, h)
        self.assertEqual(len(evts), 1)
        self.assertEqual(evts[0].direction, "IN")


if __name__ == "__main__":
    unittest.main(verbosity=2)
