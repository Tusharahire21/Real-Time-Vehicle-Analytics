"""Tests for Flask backend REST API endpoints."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app import create_app


class TestBackendApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = create_app()
        cls.client = cls.app.test_client()

    def test_index(self) -> None:
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertIn("endpoints", data)

    def test_health(self) -> None:
        resp = self.client.get("/api/health")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["database"], "connected")

    def test_analytics_summary(self) -> None:
        resp = self.client.get("/api/analytics/summary?limit=10")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertIn("total_vehicles", data)
        self.assertIn("vehicle_types", data)
        self.assertIn("directions", data)
        self.assertIn("color_breakdown", data)
        self.assertIn("recent_vehicles", data)

    def test_list_vehicles(self) -> None:
        resp = self.client.get("/api/vehicles?limit=10")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertIn("vehicles", data)
        self.assertIn("count", data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
