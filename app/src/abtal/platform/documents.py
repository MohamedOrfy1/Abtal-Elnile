"""Raw pages kept as provenance (ADR-007): every page an adapter fetches is stored unchanged, so a
staged or published result can always be traced back to the exact bytes it was read from.

A page's key names its source and the SHA-256 of its content, ``wikipedia_squash/3f/3fa9…``, so
fetching an unchanged page again stores nothing new. Production keeps the pages in Cloudflare R2
(build step 16); until then, and on a laptop, a folder does: the keys stay the same.
"""

import gzip
import hashlib
import re
import tempfile
from pathlib import Path
from typing import Protocol

# Lower-case path segments that can't climb out of the store: no "..", no leading dot or slash.
KEY = re.compile(r"^[a-z0-9_][a-z0-9_.-]*(/[a-z0-9_][a-z0-9_.-]*)*$")


class DocumentNotFoundError(LookupError):
    pass


class DocumentStore(Protocol):
    def put(self, key: str, content: bytes) -> None:
        """Store ``content`` under ``key``. Keys name their content, so an existing key is kept."""

    def get(self, key: str) -> bytes:
        """The content stored under ``key``; raises DocumentNotFoundError."""


def content_hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def snapshot_key(source_key: str, digest: str) -> str:
    """Where a source's page with this SHA-256 is kept: ``<source>/<first two hex>/<sha256>``."""
    return f"{source_key}/{digest[:2]}/{digest}"


class FileDocumentStore:
    """Gzipped files under one folder. A write lands in a temporary file that is then renamed into
    place, so a run that crashes halfway never leaves half a page behind."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def put(self, key: str, content: bytes) -> None:
        path = self._path(key)
        if path.exists():
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=".", suffix=".tmp", delete=False
        ) as partial:
            partial.write(gzip.compress(content, mtime=0))
        Path(partial.name).replace(path)

    def get(self, key: str) -> bytes:
        try:
            return gzip.decompress(self._path(key).read_bytes())
        except FileNotFoundError:
            raise DocumentNotFoundError(f"no document {key!r}") from None

    def _path(self, key: str) -> Path:
        if not KEY.fullmatch(key):
            raise ValueError(f"{key!r} is not a document key like 'source/3f/3fa9...'")
        return self.root / f"{key}.gz"
