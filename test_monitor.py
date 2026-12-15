import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parent


def cli(*args):
    return subprocess.run([sys.executable,str(ROOT/"monitor.py"),*args],capture_output=True,
                          text=True,timeout=10)


class CheckoutTests(unittest.TestCase):
    def test_healthy_end_to_end(self):
        run = cli("--scenario","healthy")
        self.assertEqual(run.returncode,0,run.stderr)
        report = json.loads(run.stdout)
        self.assertTrue(report["healthy"])
        self.assertEqual([r["step"] for r in report["steps"]],["catalog","add_to_cart","quote_only"])
        self.assertTrue(all(step["ms"] >= 0 for step in report["steps"]))
        self.assertEqual((report["external_requests"], report["orders_submitted"], report["payments_attempted"]),(0,0,0))

    def test_stock_out_stops_before_quote(self):
        run = cli("--scenario","stock-out")
        self.assertEqual(run.returncode,1,run.stderr)
        steps = json.loads(run.stdout)["steps"]
        self.assertEqual([step["step"] for step in steps],["catalog","add_to_cart"])
        self.assertIn("409",steps[-1]["detail"])

    def test_price_regression_detected_at_quote(self):
        run = cli("--scenario","price-regression")
        self.assertEqual(run.returncode,1,run.stderr)
        last = json.loads(run.stdout)["steps"][-1]
        self.assertEqual(last["step"],"quote_only")
        self.assertEqual(last["detail"],"unexpected quote total")

    def test_redirect_not_followed(self):
        run = cli("--scenario","redirect")
        self.assertEqual(run.returncode,1,run.stderr)
        steps = json.loads(run.stdout)["steps"]
        self.assertEqual(len(steps),1)
        self.assertIn("got 302",steps[0]["detail"])

    def test_invalid_budget_is_usage_error(self):
        run = cli("--budget-ms","nan")
        self.assertEqual(run.returncode,2)
        self.assertIn("finite and positive",run.stderr)
