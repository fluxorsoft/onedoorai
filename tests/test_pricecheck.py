"""The price check's comparison, without BigQuery: python -m unittest discover -s tests"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import datetime  # noqa: E402
import json  # noqa: E402

from onedoorai import pricecheck  # noqa: E402
from onedoorai.pricecheck import compare  # noqa: E402


class PriceCheckTest(unittest.TestCase):
    def test_levels(self):
        got = {l["project"]: (l["difference_percent"], l["level"]) for l in compare(
            {"a": 10.0, "b": 10.0, "c": 5.0}, {"a": 10.5, "b": 13.0}, above=10)}
        self.assertEqual(got, {"a": (4.8, "ok"), "b": (23.1, "drift"), "c": (100.0, "drift")})


class AwsPriceCheckTest(unittest.TestCase):
    def test_the_window_is_the_last_full_week_monday_to_monday(self):
        start, end = pricecheck._aws_window("last_week", today=datetime.date(2026, 12, 16))  # a Wednesday
        self.assertEqual((start.isoformat(), end.isoformat()), ("2026-12-07", "2026-12-14"))

    def test_cost_explorer_asks_bedrock_usage_only_and_sums_the_days(self):
        asked = []

        def call(payload):
            asked.append(payload)
            return {"ResultsByTime": [{"Total": {"UnblendedCost": {"Amount": "0.25"}}},
                                      {"Total": {"UnblendedCost": {"Amount": "0.50"}}}]}
        got = pricecheck.aws_billed(datetime.date(2026, 12, 7), datetime.date(2026, 12, 14), call=call)
        self.assertEqual(got, 0.75)
        filt = asked[0]["Filter"]["And"]
        self.assertIn({"Dimensions": {"Key": "SERVICE", "Values": ["Amazon Bedrock"]}}, filt)
        self.assertIn({"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Usage"]}}, filt)  # not credits
        self.assertEqual(asked[0]["TimePeriod"], {"Start": "2026-12-07", "End": "2026-12-14"})

    def test_one_line_for_the_account_drift_when_far_apart(self):
        lines = pricecheck.main_aws(10, "last_week", dsn="x", gateway=lambda *a: 1.0, billed=lambda *a: 1.5)
        self.assertEqual((lines[0]["project"], lines[0]["level"], lines[0]["difference_percent"]), ("account", "drift", 33.3))

    def test_no_use_no_bill_asked(self):
        lines = pricecheck.main_aws(10, "last_week", dsn="x", gateway=lambda *a: 0.0,
                                    billed=lambda *a: self.fail("the bill is not asked without use"))
        self.assertEqual(lines[0]["level"], "ok")

    def test_the_gateway_sums_successful_calls_in_the_window(self):
        seen = {}

        class Cur:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def execute(self, sql, params): seen["sql"], seen["params"] = sql, params
            def fetchone(self): return (2.5,)

        class Conn:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def cursor(self): return Cur()
        got = pricecheck.aws_gateway("dsn", datetime.date(2026, 12, 7), datetime.date(2026, 12, 14), connect=lambda d: Conn())
        self.assertEqual(got, 2.5)
        self.assertIn("WHERE ok", seen["sql"])
        self.assertEqual(seen["params"], ("2026-12-07", "2026-12-14"))

    def test_azure_asks_the_openai_resources_actual_cost_in_usd(self):
        asked = []

        def call(body):
            asked.append(body)
            return {"properties": {"columns": [{"name": "total"}, {"name": "Currency"}], "rows": [[0.4, "USD"], [0.35, "USD"]]}}
        env = {"AZURE_COST_SCOPE": "/subscriptions/s/resourceGroups/rg/",
               "AZURE_OPENAI_RESOURCE_IDS": json.dumps(["/subscriptions/s/resourceGroups/rg/providers/Microsoft.CognitiveServices/accounts/OD-SE"])}
        got = pricecheck.azure_billed(datetime.date(2026, 12, 7), datetime.date(2026, 12, 14), call=call, environ=env)
        self.assertAlmostEqual(got, 0.75)
        q = asked[0]
        self.assertEqual((q["type"], q["dataset"]["aggregation"]["total"]["name"]), ("ActualCost", "CostUSD"))
        self.assertEqual(q["dataset"]["filter"]["dimensions"]["values"],
                         ["/subscriptions/s/resourcegroups/rg/providers/microsoft.cognitiveservices/accounts/od-se"])
        self.assertEqual(q["timePeriod"], {"from": "2026-12-07T00:00:00Z", "to": "2026-12-14T00:00:00Z"})
        self.assertEqual(pricecheck.azure_billed(datetime.date(2026, 12, 7), datetime.date(2026, 12, 14),
                                                 call=lambda b: {"properties": {"columns": [], "rows": []}}, environ=env), 0.0)
        with self.assertRaises(ValueError):
            pricecheck.azure_billed(datetime.date(2026, 12, 7), datetime.date(2026, 12, 14), call=call,
                                    environ={"AZURE_COST_SCOPE": "x", "AZURE_OPENAI_RESOURCE_IDS": "[]"})

    def test_azure_one_line_for_the_subscription(self):
        lines = pricecheck.main_azure(10, "last_week", dsn="x", gateway=lambda *a: 1.0, billed=lambda *a: 1.05)
        self.assertEqual((lines[0]["project"], lines[0]["level"]), ("subscription", "ok"))


if __name__ == "__main__":
    unittest.main()
