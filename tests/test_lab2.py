"""Read-only integration checks for a complete, generated run."""

import json
import unittest
from urllib.error import HTTPError
from urllib.request import urlopen

from app.config import Settings
from app.http_clickhouse import HttpClickHouse


class Lab2Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        settings = Settings.from_environment()
        cls.base = f"http://localhost:{settings.app_port}"
        cls.db = HttpClickHouse(settings)

    def get(self, path: str):
        with urlopen(self.base + path, timeout=10) as response:
            return json.load(response)

    def test_api(self):
        with urlopen(self.base + "/ping", timeout=5) as response:
            self.assertEqual((response.status, response.read()), (200, b""))
        for identifier in (1, 2, 3):
            self.assertEqual(self.get(f"/users/{identifier}")["id"], identifier)
            self.assertEqual(self.get(f"/realty/{identifier}")["id"], identifier)
            self.assertEqual(self.get(f"/realty/{identifier}/invoices")["count"], 36)
        self.assertEqual(self.get("/tariffs?date=2025-10-31")["price_day_kwph"], 500)
        self.assertEqual(self.get("/tariffs?date=2025-11-01")["price_day_kwph"], 620)

    def test_readings_across_replacement(self):
        data = self.get("/realty/1/readings?date_from=2025-06-30&date_to=2025-07-01")
        self.assertEqual(data["count"], 2)
        self.assertEqual([r["gauge_id"] for r in data["readings"]], [1, 1001])
        self.assertGreater(data["readings"][0]["day_kw"], data["readings"][1]["day_kw"])

    def test_payment_pages(self):
        path = "/realty/2/payments"
        first = self.get(path)
        self.assertEqual(len(first["payments"]), 10)
        self.assertGreater(first["count"], 10)
        dates = [p["created_at"] for p in first["payments"]]
        self.assertEqual(dates, sorted(dates, reverse=True))
        self.assertEqual(self.get(path + "?limit=2&offset=2")["payments"], first["payments"][2:4])
        for page in ("?limit=0", "?offset=1000"):
            self.assertEqual(self.get(path + page), {"payments": [], "count": first["count"]})

    def test_errors(self):
        for path, code in (
            ("/realty/1/readings?date_from=2025-07-02&date_to=2025-07-01", 400),
            ("/realty/1/readings?date_from=bad&date_to=2025-07-01", 400),
            ("/realty/1/payments?limit=-1", 400),
            ("/realty/1/payments?offset=1.5", 400),
            ("/realty/9999/payments", 404),
            ("/realty/9999/readings?date_from=2025-07-01&date_to=2025-07-01", 404),
        ):
            with self.subTest(path=path):
                with self.assertRaises(HTTPError) as error:
                    self.get(path)
                self.assertEqual(error.exception.code, code)
                self.assertTrue(json.load(error.exception)["message"])

    def test_shards(self):
        rows = self.db.rows(
            "SELECT _shard_num, count() AS n, countIf((realty_id - 1) % 3 != _shard_num - 1) AS misplaced "
            "FROM fact_meter_readings_dist FINAL GROUP BY _shard_num ORDER BY _shard_num"
        )
        self.assertEqual(
            [(r["n"], r["misplaced"]) for r in rows],
            [(366064, 0), (364968, 0), (364968, 0)],
        )

    def test_invoices_match_meter_increments(self):
        result = self.db.rows(
            "SELECT count() AS n, countIf(c.day_kw != i.day_kw OR c.night_kw != i.night_kw) AS errors "
            "FROM monthly_consumption c GLOBAL INNER JOIN fact_invoice_dist i "
            "ON c.realty_id = i.realty_id AND c.month = toStartOfMonth(i.created_at)"
        )
        self.assertEqual(result, [{"n": 36000, "errors": 0}])

    def test_payments_match_invoices(self):
        result = self.db.rows(
            "SELECT countIf(p.n = 0) AS unpaid, countIf(p.n = 1) AS single, countIf(p.n = 2) AS split, "
            "countIf(p.n > 0 AND p.paid != i.price) AS errors "
            "FROM fact_invoice_dist i GLOBAL LEFT JOIN "
            "(SELECT realty_id, invoice_deadline, count() AS n, sum(price) AS paid "
            "FROM fact_payments_dist GROUP BY realty_id, invoice_deadline) AS p "
            "ON i.realty_id = p.realty_id AND i.deadline = p.invoice_deadline"
        )
        self.assertEqual(result, [{"unpaid": 1800, "single": 28800, "split": 5400, "errors": 0}])
