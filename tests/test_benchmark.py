import unittest
from scripts.benchmark import run


class BenchmarkTest(unittest.TestCase):
    def test_local_http_accounting(self):
        result = run(20, 2, 2, 2, 2)
        self.assertEqual(result["mode"], "synthetic-local-http")
        self.assertEqual(sum(result["status_counts"].values()), 20)
        self.assertEqual(result["status_counts"].get("200"), 20)
        self.assertEqual(result["gateway_metrics"]["completed"], 20)
        self.assertGreater(result["successful_client_p95_ms"], 0)
