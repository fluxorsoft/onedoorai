"""1.1.6 D2: onedoorai login (PKCE through a real localhost redirect, against a pretend provider and key desk),
onedoorai run (the key in the child's environment only) and onedoorai keys revoke."""
import base64
import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from onedoorai import login as lg  # noqa: E402

SETTINGS = {"desk": "https://keydesk.example.com", "issuer": "https://idp.example.com/realms/acme", "client_id": "onedoorai-cli"}
DISCOVERY = {"authorization_endpoint": "https://idp.example.com/auth", "token_endpoint": "https://idp.example.com/token",
             "device_authorization_endpoint": "https://idp.example.com/device"}


class Keyring:
    def __init__(self):
        self.kept = {}

    def set_password(self, service, account, value):
        self.kept[(service, account)] = value

    def get_password(self, service, account):
        return self.kept.get((service, account))


class PretendProvider:
    """Plays the browser and the provider: follows the authorisation URL to the localhost redirect, and checks PKCE."""

    def __init__(self, tamper_state=False):
        self.tamper_state = tamper_state
        self.seen = {}

    def open(self, url):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
        self.seen.update(q)
        redirect = q["redirect_uri"]
        assert urllib.parse.urlparse(redirect).hostname == "127.0.0.1", redirect
        state = "forged" if self.tamper_state else q["state"]

        def follow():
            for path in ("/favicon.ico", "/callback?" + urllib.parse.urlencode({"code": "c-1", "state": state})):
                try:
                    urllib.request.urlopen(redirect.rsplit("/", 1)[0] + path, timeout=5).read()
                except Exception:
                    pass
        threading.Thread(target=follow, daemon=True).start()
        return True

    def token(self, url, data=None, headers=None):
        assert url == DISCOVERY["token_endpoint"]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(data["code_verifier"].encode()).digest()).rstrip(b"=").decode()
        assert challenge == self.seen["code_challenge"] and self.seen["code_challenge_method"] == "S256"
        assert data["grant_type"] == "authorization_code" and data["code"] == "c-1"
        return {"access_token": "at-secret-token"}


class LoginTest(unittest.TestCase):
    def test_pkce_through_the_browser_state_checked_redirect_to_loopback_only(self):
        idp = PretendProvider()
        with mock.patch.object(lg, "_get_json", idp.token), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(lg.browser_token(SETTINGS, DISCOVERY, opener=idp.open, wait=20), "at-secret-token")

    def test_a_wrong_state_is_refused(self):
        idp = PretendProvider(tamper_state=True)
        with mock.patch.object(lg, "_get_json", idp.token), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                lg.browser_token(SETTINGS, DISCOVERY, opener=idp.open, wait=20)

    def test_the_device_flow_only_when_the_settings_allow_it(self):
        with self.assertRaises(SystemExit) as e:
            lg.device_token(SETTINGS, DISCOVERY)
        self.assertIn("not allowed", str(e.exception))
        answers = iter([{"device_code": "d", "user_code": "ABCD", "verification_uri": "https://idp.example.com/device", "interval": 1},
                        {"access_token": "at-device"}])
        with mock.patch.object(lg, "_get_json", lambda *a, **k: next(answers)), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(lg.device_token({**SETTINGS, "device_flow": True}, DISCOVERY, sleep=lambda s: None), "at-device")

    def test_a_provider_that_refuses_the_device_flow_is_said_plainly(self):
        import urllib.error

        def refuse(*a, **k):
            raise urllib.error.HTTPError(a[0], 400, "Bad Request", {}, io.BytesIO(b'{"error": "unauthorized_client"}'))
        with mock.patch.object(lg, "_get_json", refuse), self.assertRaises(SystemExit) as e:
            lg.device_token({**SETTINGS, "device_flow": True}, DISCOVERY, sleep=lambda s: None)
        self.assertEqual(str(e.exception), "your identity provider refused the device flow for this client: unauthorized_client")

    def test_the_key_goes_to_the_keychain_and_is_never_printed(self):
        kr, out = Keyring(), io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.dict(os.environ, {}, clear=False):
            lg.login(["--desk", SETTINGS["desk"], "--issuer", SETTINGS["issuer"], "--client-id", "cli", "--team", "orders"],
                     get_token=lambda s, device: "at-secret-token",
                     ask_desk=lambda desk, token, body: {"key": "sk-personal-key", "team": "orders", "member": "dev-one"},
                     keyring_module=kr)
        self.assertEqual(kr.kept[("onedoorai", "https://keydesk.example.com|orders")], "sk-personal-key")
        self.assertNotIn("sk-personal-key", out.getvalue())
        self.assertNotIn("at-secret-token", out.getvalue())
        self.assertIn('"stored": "keychain"', out.getvalue())

    def test_without_a_keychain_a_file_only_you_can_read(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": home}):
            with mock.patch.object(lg, "_keyring", lambda: None):
                self.assertEqual(lg.store_key(SETTINGS["desk"], None, "sk-file-key"), "file")
                path = lg._file(SETTINGS["desk"], None)
                self.assertTrue(path.startswith(home))
                if os.name != "nt":
                    self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
                self.assertEqual(lg.read_key(SETTINGS["desk"], None), "sk-file-key")

    def test_settings_must_be_https(self):
        with self.assertRaises(SystemExit):
            lg.load_settings(None, {**SETTINGS, "desk": "http://keydesk.example.com"})


class RunTest(unittest.TestCase):
    def test_the_key_is_in_the_childs_environment_never_its_arguments(self):
        kr = Keyring()
        kr.set_password("onedoorai", "https://keydesk.example.com|-", "sk-personal-key")
        seen = {}

        def runner(command, env):
            seen.update(command=command, env=env)
            return 0
        self.assertEqual(lg.run(["--desk", SETTINGS["desk"], "--", "codex", "--model", "code"], keyring_module=kr, runner=runner), 0)
        self.assertEqual(seen["command"], ["codex", "--model", "code"])
        self.assertNotIn("sk-personal-key", " ".join(seen["command"]))
        self.assertEqual(seen["env"]["LLM_KEY"], "sk-personal-key")

    def test_no_key_no_run(self):
        with self.assertRaises(SystemExit):
            lg.run(["--desk", SETTINGS["desk"], "--", "codex"], keyring_module=Keyring(), runner=lambda c, env: 0)


class RevokeTest(unittest.TestCase):
    def test_every_generation_of_the_members_key_is_blocked(self):
        from test_keys import FakeAdmin

        from onedoorai import keys

        a = FakeAdmin({"orders": {"orders.dev-one": {"token": "t0"}, "orders.dev-one.3": {"token": "t3"},
                                  "orders.ann": {"token": "ta"}}})
        out = io.StringIO()
        self.assertEqual(keys.revoke(a, "orders", "dev-one", say=lambda s, flush=False: out.write(s)), 0)
        self.assertEqual(sorted(a.blocked), [("t0", True), ("t3", True)])
        self.assertNotIn("t0", out.getvalue())
        self.assertEqual(keys.revoke(a, "orders", "nobody", say=lambda s, flush=False: None), 2)


if __name__ == "__main__":
    unittest.main()
