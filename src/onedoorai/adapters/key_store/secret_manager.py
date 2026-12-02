"""Secret Manager: the key store of the Google Cloud edition (and of 1.0 to 1.1.4, before key stores were adapters).

The code is onedoorai.keys' own (write_secret, read_secret, retire_versions), unchanged: this class only puts it behind
the key store interface, so the key step and the gate call either store the same way.

  where    the team's Google Cloud project (the team file's `project`)
  secret   the secret's name (llm-gateway-key, llm-key-<handle>, llm-eval-key-<role>, the agents' map)

Values are added as new versions with the runner's own identity (the metadata server); a deleted key's versions are
disabled. Nothing is read from a key file or a laptop's credentials.
"""


class SecretManager:
    name = "secret-manager"
    cloud = "gcp"  # the cloud it belongs to (shown by the dashboard; None: any cloud)

    def __init__(self, token=None):
        self._token = token  # tests give a pretend token function; the default is the metadata server's

    def _kw(self):
        return {"token": self._token} if self._token else {}

    def write(self, where, value, secret="llm-gateway-key"):
        from ...keys import write_secret

        return write_secret(where, value, secret, **self._kw())

    def read(self, where, secret):
        from ...keys import read_secret

        return read_secret(where, secret, **self._kw())

    def retire(self, where, secret, gone):
        from ...keys import retire_versions

        return retire_versions(where, secret, gone, **self._kw())
