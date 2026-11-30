"""Retired OpenAI model names must not come back in Heartbeat's scripts.

The scan and its RETIRED list live in Main/backend/tests/test_model_retirement.py
(stdlib-only at module scope). Backend CI runs only on Main/backend/** changes,
so this suite loads that file by path to cover Heartbeat-only PRs.
"""
import importlib.util
import unittest
from pathlib import Path

SCAN = (Path(__file__).resolve().parents[2]
        / "Main" / "backend" / "tests" / "test_model_retirement.py")


@unittest.skipUnless(SCAN.exists(), "Main/backend is not in this checkout")
class TestNoRetiredModels(unittest.TestCase):
    def test_heartbeat_names_no_retired_model(self):
        spec = importlib.util.spec_from_file_location("_backend_retirement", SCAN)
        scan = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(scan)
        files = scan.sibling_sources("Heartbeat")
        # a path bug must not make the scan vacuous
        self.assertIn("news_heartbeat.py", [p.name for p in files])
        self.assertTrue(any(p.name.endswith(".example") for p in files))
        self.assertEqual(scan.retired_hits(files), [])


if __name__ == "__main__":
    unittest.main()
