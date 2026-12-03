"""live/checks/upgrade_plan.py: only in-place image changes pass (requirement A)."""
import importlib.util
import os
import unittest

spec = importlib.util.spec_from_file_location(
    "upgrade_plan", os.path.join(os.path.dirname(__file__), "..", "live", "checks", "upgrade_plan.py"))
up = importlib.util.module_from_spec(spec)
spec.loader.exec_module(up)


def rc(address, actions, before, after, unknown=None):
    return {"address": address, "change": {"actions": actions, "before": before, "after": after,
                                           "after_unknown": unknown or {}}}


SVC = {"name": "gw", "template": [{"containers": [{"image": "g@sha256:1", "env": [{"name": "A", "value": "1"}]}]}]}


class UpgradePlanTest(unittest.TestCase):
    def test_an_image_only_update_passes(self):
        after = {**SVC, "template": [{"containers": [{**SVC["template"][0]["containers"][0], "image": "g@sha256:2"}]}]}
        lines, ok = up.check({"resource_changes": [rc("google_cloud_run_v2_service.gw", ["update"], SVC, after,
                                                      {"etag": True, "conditions": True}),
                                                   rc("x.y", ["no-op"], {}, {})]})
        self.assertTrue(ok, lines)

    def test_an_env_change_create_or_replace_fails(self):
        after = {**SVC, "template": [{"containers": [{**SVC["template"][0]["containers"][0],
                                                      "env": [{"name": "A", "value": "2"}]}]}]}
        for change in (rc("s", ["update"], SVC, after), rc("s", ["create"], None, SVC),
                       rc("s", ["delete", "create"], SVC, SVC), rc("s", ["update"], SVC, SVC, {"x": True})):
            with self.subTest(change=change["change"]["actions"]):
                self.assertFalse(up.check({"resource_changes": [change]})[1])


if __name__ == "__main__":
    unittest.main()
