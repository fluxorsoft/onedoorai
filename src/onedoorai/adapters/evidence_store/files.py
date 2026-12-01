"""Files: the evidence store on a local or mounted folder (the open edition). Write-once.

  <root>/<alias>/<run id>/<file>          .eval logs, evidence.json and the summaries of one gate run (file:// URIs)

put() never replaces a file: each one is written under a temporary name in its folder and then linked to its own name,
which the operating system refuses when the name exists (os.link), so a file is either absent or whole, and a second put
of the same file raises EvidenceExists. Where the folder cannot hold links (some network filesystems), the file is
created with O_EXCL instead (still never replaced). Stored files are made read-only (mode 0444).

Write-once here is the adapter's promise, not the disk's: anyone with write access to the folder can still delete files.
Give the gate's identity create rights and the dashboard read rights only, and back the folder up (OPERATIONS).

log_dir() is a separate staging folder, as for Cloud Storage: Inspect writes its .eval files there and the gate then
put()s them, so every stored file went through the one write-once path.

Settings: `root` (or `bucket`, as `onedoorai gate --bucket` passes it), else the environment's EVIDENCE_DIR.
"""
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from ...core.adapters import EvidenceExists, EvidenceRef

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@+=-]{0,199}$")


def _part(value, what):
    if not isinstance(value, str) or not _NAME.match(value) or value in (".", ".."):
        raise ValueError(f"{what} '{value}' is not a plain name")
    return value


class Files:
    name = "files"
    cloud = None  # the cloud it belongs to (shown by the dashboard; None: any cloud)

    def __init__(self, root=None, bucket=None, staging=None):
        root = root or bucket or os.environ.get("EVIDENCE_DIR")
        if not root:
            raise ValueError("the evidence folder is needed (root, or EVIDENCE_DIR)")
        self.root = Path(root).resolve()
        self.staging = staging or tempfile.mkdtemp(prefix="onedoorai-evidence-")

    # ---- names ----------------------------------------------------------------------------------------------------------
    def _path(self, alias, run_id, file=""):
        p = self.root / _part(alias, "alias") / _part(run_id, "run id")
        for part in [x for x in str(file).split("/") if x]:
            p = p / _part(part, "file name")
        return p

    def uri(self, alias, run_id, file=""):
        base = self._path(alias, run_id).as_uri() + "/"
        return base + str(file).lstrip("/")

    def _from_uri(self, uri):
        u = urlparse(uri)
        if u.scheme != "file":
            raise ValueError(f"{uri} is not a file:// address")
        path = Path(url2pathname(unquote(u.path)) if os.name == "nt" else unquote(u.path)).resolve()
        if path != self.root and self.root not in path.parents:
            raise ValueError(f"{uri} is not in this store's folder")
        return path

    # ---- the interface --------------------------------------------------------------------------------------------------
    def log_dir(self, alias, run_id):
        path = os.path.join(self.staging, _part(alias, "alias"), _part(run_id, "run id"))
        os.makedirs(path, exist_ok=True)
        return path

    def put(self, alias, run_id, files):
        for file, data in files.items():
            target = self._path(alias, run_id, file)
            target.parent.mkdir(parents=True, exist_ok=True)
            data = data if isinstance(data, bytes) else str(data).encode()
            if target.exists():
                raise EvidenceExists(f"{self.uri(alias, run_id, file)} is already stored; evidence is never replaced")
            fd, tmp = tempfile.mkstemp(prefix=".put-", dir=target.parent)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                try:
                    os.link(tmp, target)  # atomic, and refused when the name exists
                except FileExistsError:
                    raise EvidenceExists(f"{self.uri(alias, run_id, file)} is already stored; evidence is never replaced") from None
                except OSError:  # no links on this filesystem: create the name exclusively
                    try:
                        with open(target, "xb") as f:
                            f.write(data)
                    except FileExistsError:
                        raise EvidenceExists(f"{self.uri(alias, run_id, file)} is already stored; evidence is never replaced") from None
            finally:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            try:
                os.chmod(target, 0o444)
            except OSError:
                pass
        return EvidenceRef(alias=alias, run_id=run_id, uri=self.uri(alias, run_id))

    def list(self, alias=None):
        if not self.root.is_dir():
            return
        aliases = [self.root / _part(alias, "alias")] if alias else sorted(p for p in self.root.iterdir() if p.is_dir())
        for a in aliases:
            if not a.is_dir() or not _NAME.match(a.name):
                continue
            for run in sorted(p for p in a.iterdir() if p.is_dir()):
                if _NAME.match(run.name) and any(f for f in run.iterdir() if not f.name.startswith(".put-")):
                    yield EvidenceRef(alias=a.name, run_id=run.name, uri=self.uri(a.name, run.name))

    def get(self, uri):
        path = self._from_uri(uri)
        if not path.is_file():
            raise FileNotFoundError(f"{uri} is not stored")
        return path.read_bytes()
