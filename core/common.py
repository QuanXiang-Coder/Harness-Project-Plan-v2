"""Shared primitives reused from the v1 records/workbook implementations."""
import datetime
import hashlib
import json
from pathlib import Path


class Reject(Exception):
    def __init__(self, message, kind="precondition", data=None):
        super().__init__(message)
        self.kind, self.data = kind, data or {}


def require(ok, message, kind="precondition"):
    if not ok:
        raise Reject(message, kind)


def text(value):
    return isinstance(value, str) and bool(value.split())


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha(value):
    raw = value if isinstance(value, bytes) else canonical(value).encode("utf8")
    return hashlib.sha256(raw).hexdigest()


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def path_in(root, name, internal=False):
    root = Path(root).absolute()
    p = root / name
    resolved = p.absolute().resolve()
    try:
        rel = resolved.relative_to(root.resolve())
    except ValueError:
        raise Reject("path outside project: " + str(name))
    require(resolved == p.absolute(), "linked or noncanonical path: " + str(name))
    require(rel.parts and (internal or rel.parts[0] not in (".hpp", ".git")), "invalid artifact path")
    return resolved


def hashes(root, names):
    result = {}
    for name in names:
        p = path_in(root, name)
        require(not p.is_dir(), "artifact must be a file")
        if not p.is_file():
            result[name] = None
            continue
        digest = hashlib.sha256()
        with p.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        result[name] = digest.hexdigest()
    return result
