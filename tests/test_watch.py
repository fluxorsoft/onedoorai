"""The Azure door watcher (onedoorai.watch): where door.<domain> points, from the two doors' checks."""

import io
import json
import unittest

from onedoorai import watch

RECORD = "/subscriptions/s/resourceGroups/g/providers/Microsoft.Network/privateDnsZones/example.com/A/door"


class Tokens:
    def get(self, resource):
        return "t"


class Zone:
    """A stand-in for the record's Azure API: GET and PATCH."""

    def __init__(self, address):
        self.address, self.calls = address, []

    def __call__(self, method, url, data, headers):
        assert url.startswith("https://management.azure.com" + RECORD)
        self.calls.append(method)
        if method == "PATCH":
            self.address = json.loads(data)["properties"]["aRecords"][0]["ipv4Address"]
            return 200, b"{}"
        return 200, json.dumps({"properties": {"aRecords": [{"ipv4Address": self.address}]}}).encode()


ENV = {"WATCH_HOST": "door.example.com", "WATCH_RECORD": RECORD, "WATCH_PRIMARY": "10.90.0.10",
       "WATCH_SECOND": "10.91.0.10", "WATCH_CHECKS": "3", "WATCH_PAUSE": "0"}


def doors(primary, second=True):
    """A probe: region 1's answers in turn (a list), region 2's always `second`."""
    seq = list(primary)

    def probe(address, host, ca):
        assert host == "door.example.com"
        return seq.pop(0) if address == "10.90.0.10" else second
    return probe


def run(zone, probe):
    out = io.StringIO()
    line = watch.run(ENV, probe_fn=probe, tokens=Tokens(), http=zone, sleep=lambda s: None, out=out)
    assert json.loads(out.getvalue()) == line
    return line


class Decide(unittest.TestCase):
    def test_rules(self):
        self.assertEqual(watch.decide([True], False), "primary")
        self.assertEqual(watch.decide([False], True), None)  # one failure is not enough
        self.assertEqual(watch.decide([False, False], True), "second")
        self.assertEqual(watch.decide([False, False], False), None)  # never to a door that does not answer either
        self.assertEqual(watch.decide([False, True], True), "primary")


class Run(unittest.TestCase):
    def test_healthy_leaves_it(self):
        zone = Zone("10.90.0.10")
        line = run(zone, doors([True, True, True]))
        self.assertEqual((line["pointing"], line["level"]), ("primary", "ok"))
        self.assertNotIn("PATCH", zone.calls)

    def test_fails_over_after_two_failures(self):
        zone = Zone("10.90.0.10")
        line = run(zone, doors([False, False, False]))
        self.assertEqual((zone.address, line["pointing"], line["level"]), ("10.91.0.10", "second", "failover"))
        self.assertEqual(zone.calls.count("PATCH"), 1)

    def test_one_blip_does_not_move_it(self):
        zone = Zone("10.90.0.10")
        line = run(zone, doors([False, True, False]))
        self.assertEqual((zone.address, line["level"]), ("10.90.0.10", "ok"))

    def test_not_to_a_dead_second_region(self):
        zone = Zone("10.90.0.10")
        run(zone, doors([False, False, False], second=False))
        self.assertEqual(zone.address, "10.90.0.10")

    def test_fails_back(self):
        zone = Zone("10.91.0.10")
        line = run(zone, doors([True, True, True]))
        self.assertEqual((zone.address, line["pointing"], line["level"]), ("10.90.0.10", "primary", "failback"))


if __name__ == "__main__":
    unittest.main()
