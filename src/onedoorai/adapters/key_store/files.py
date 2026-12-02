"""Files: the key store of the open edition. One folder per place, one folder per secret, one file per version.

  <root>/<where>/<secret>/<version>          the value, nothing else (no newline added)

- Folders are made with mode 0700 and files with 0600, owned by the runner's user: on the VM only that user (and root)
  can read a key. Back the folder up and encrypt the disk (docs/KEY-STORE.md).
- write() adds a new version (1, 2, ...), created exclusively, so a value is never changed in place; read() gives the
  newest version still there; retire() removes each version whose value is a deleted key (LiteLLM keeps a key as its
  SHA-256, so `gone` is those hashes), so a removed key's value can no longer be read. The same three steps as Secret
  Manager's add, access and disable.
- Names are plain (letters, digits and . _ -): nothing outside the folder is read or written.

Settings: `root`, else the environment's KEY_STORE_DIR.
"""
import hashlib
import os
import re
from pathlib import Path

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")


def _part(value, what):
    if not isinstance(value, str) or not _NAME.match(value) or value in (".", ".."):
        raise ValueError(f"{what} '{value}' is not a plain name")
    return value


class Files:
    name = "files"
    cloud = None  # any cloud

    def __init__(self, root=None):
        root = root or os.environ.get("KEY_STORE_DIR")
        if not root:
            raise ValueError("the key store's folder is needed (root, or KEY_STORE_DIR)")
        self.root = Path(root)

    def _folder(self, where, secret, make=False):
        folder = self.root / _part(where, "place") / _part(secret, "secret")
        if make:
            for p in (self.root, self.root / where, folder):
                p.mkdir(mode=0o700, exist_ok=True)
                try:
                    os.chmod(p, 0o700)
                except OSError:
                    pass
        return folder

    def _versions(self, folder):
        if not folder.is_dir():
            return []
        return sorted((int(p.name) for p in folder.iterdir() if p.name.isdigit() and p.is_file()))

    def write(self, where, value, secret="llm-gateway-key"):
        folder = self._folder(where, secret, make=True)
        n = (self._versions(folder) or [0])[-1] + 1
        while True:
            try:
                fd = os.open(folder / str(n), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
                break
            except FileExistsError:  # another writer took this number: the next one
                n += 1
        with os.fdopen(fd, "wb") as f:
            f.write(str(value).encode())
            f.flush()
            os.fsync(f.fileno())
        try:
            os.chmod(folder / str(n), 0o600)
        except OSError:
            pass
        return str(n)

    def read(self, where, secret):
        folder = self._folder(where, secret)
        versions = self._versions(folder)
        if not versions:
            return None
        return (folder / str(versions[-1])).read_bytes().decode()

    def retire(self, where, secret, gone):
        folder = self._folder(where, secret)
        done = []
        for n in self._versions(folder):
            path = folder / str(n)
            if hashlib.sha256(path.read_bytes()).hexdigest() in gone:
                path.unlink()
                done.append(str(n))
        return done
