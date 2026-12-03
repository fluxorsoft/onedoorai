"""1.1.6 D2: the key step for key-desk members: short-lived keys, the next one 2 days before expiry, at most two live,
the VM's members folder; members not on the key desk keep 1.1.5 keys and durations."""
import datetime
import io
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from test_keys import FakeAdmin, wanted  # noqa: E402

from onedoorai import keys  # noqa: E402

NOW = datetime.datetime(2026, 12, 10, 12, 0, tzinfo=datetime.timezone.utc)


def at(days):
    return (NOW + datetime.timedelta(days=days)).isoformat()


class DeskAdmin(FakeAdmin):
    def create(self, team_id, alias, models, days, value=None, user_id=None, daily_usd=None, aliases=None):
        self.durations = getattr(self, "durations", {}) | {alias: days}
        return super().create(team_id, alias, models, days, value, user_id, daily_usd, aliases)


def desk_wanted(**member):
    w = wanted(orders=([], None))
    w["orders"]["models"] = ["orders-chat"]
    w["orders"]["key_desk_days"] = 7
    w["orders"]["members"] = [{"id": "", "handle": "dev-one", "keydesk": True, **member},
                              {"id": "ann@example.com", "handle": "ann"}]
    return w


class KeyDeskKeysTest(unittest.TestCase):
    def run_keys(self, admin, w):
        out, written, copies = io.StringIO(), [], []
        keys.run(w, admin, apply=True, now=NOW, say=lambda s, flush=False: out.write(s + "\n"),
                 write=lambda p, v, s="llm-gateway-key": written.append((p, s)) or "1",
                 desk_copy=lambda v, t, h: copies.append((t, h)), retire=lambda p, s, g: [])
        return [json.loads(x) for x in out.getvalue().splitlines()], written, copies

    def test_a_new_desk_member_gets_a_7_day_key_and_a_copy_others_keep_their_days(self):
        a = DeskAdmin({})
        lines, written, copies = self.run_keys(a, desk_wanted())
        self.assertEqual(a.durations, {"orders.dev-one": 7, "orders.ann": 30})
        self.assertIn(("orders-project", "llm-key-dev-one"), written)
        self.assertEqual(copies, [("orders", "dev-one")])  # only the desk member's key is copied
        self.assertTrue(all("sk-" not in json.dumps(x) for x in lines))

    def test_the_next_key_comes_2_days_before_expiry(self):
        far = DeskAdmin({"orders": {"orders.dev-one": {"token": "t1", "expires": at(3)}, "orders.ann": {"token": "ta"}}})
        self.run_keys(far, desk_wanted())
        self.assertEqual(far.created, [])
        near = DeskAdmin({"orders": {"orders.dev-one": {"token": "t1", "expires": at(1.5)}, "orders.ann": {"token": "ta"}}})
        self.run_keys(near, desk_wanted())
        self.assertEqual([c[0] for c in near.created], ["orders.dev-one.1"])
        self.assertEqual(near.deleted, [])

    def test_never_more_than_two_live_and_expired_ones_go(self):
        a = DeskAdmin({"orders": {"orders.dev-one": {"token": "t0", "expires": at(-1)},
                                  "orders.dev-one.1": {"token": "t1", "expires": at(1)},
                                  "orders.dev-one.2": {"token": "t2", "expires": at(1.5)},
                                  "orders.ann": {"token": "ta"}}})
        self.run_keys(a, desk_wanted())
        self.assertEqual([c[0] for c in a.created], ["orders.dev-one.3"])
        self.assertEqual(sorted(a.deleted), ["orders.dev-one", "orders.dev-one.1"])  # expired, then the oldest live

    def test_a_removed_desk_member_loses_every_generation(self):
        a = DeskAdmin({"orders": {"orders.dev-one": {"token": "t0", "expires": at(5)},
                                  "orders.dev-one.4": {"token": "t4", "expires": at(6)}, "orders.ann": {"token": "ta"}}})
        w = desk_wanted()
        w["orders"]["members"] = w["orders"]["members"][1:]
        self.run_keys(a, w)
        self.assertEqual(sorted(a.deleted), ["orders.dev-one", "orders.dev-one.4"])

    def test_a_1_1_5_member_is_planned_as_before(self):
        w = wanted(orders=([], None))
        w["orders"]["members"] = [{"id": "ann@example.com", "handle": "ann"}]
        self.assertEqual(keys.plan(w, {"orders": {"orders.ann": {"token": "ta", "expires": at(1)}}}, NOW),
                         [("keep", "orders", "orders.ann")])


if __name__ == "__main__":
    unittest.main()
