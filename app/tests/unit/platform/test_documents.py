"""Raw pages kept as provenance: content-addressed, compressed, never half-written."""

import gzip
from pathlib import Path

import pytest

from abtal.platform.documents import (
    DocumentNotFoundError,
    FileDocumentStore,
    content_hash,
    snapshot_key,
)

pytestmark = pytest.mark.unit

PAGE = b"<html><body>2025-26 PSA Squash Tour</body></html>"


def test_a_page_is_kept_under_its_source_and_content_hash(tmp_path: Path) -> None:
    store = FileDocumentStore(tmp_path)
    digest = content_hash(PAGE)
    key = snapshot_key("wikipedia_squash", digest)

    store.put(key, PAGE)

    assert key == f"wikipedia_squash/{digest[:2]}/{digest}"
    assert store.get(key) == PAGE
    stored = tmp_path / f"{key}.gz"
    assert gzip.decompress(stored.read_bytes()) == PAGE
    assert [path.name for path in stored.parent.iterdir()] == [stored.name]  # no leftovers


def test_storing_the_same_page_again_changes_nothing(tmp_path: Path) -> None:
    store = FileDocumentStore(tmp_path)
    key = snapshot_key("wikipedia_squash", content_hash(PAGE))
    store.put(key, PAGE)
    stored = tmp_path / f"{key}.gz"
    written = stored.stat().st_mtime_ns

    store.put(key, PAGE)

    assert stored.stat().st_mtime_ns == written


def test_a_missing_page_is_reported(tmp_path: Path) -> None:
    with pytest.raises(DocumentNotFoundError, match="no document"):
        FileDocumentStore(tmp_path).get(snapshot_key("wikipedia_squash", "ab" * 32))


@pytest.mark.parametrize("key", ["../etc/passwd", "/etc/passwd", "a//b", ".hidden/x", "A/b", ""])
def test_keys_cannot_leave_the_store(tmp_path: Path, key: str) -> None:
    store = FileDocumentStore(tmp_path)

    with pytest.raises(ValueError, match="not a document key"):
        store.put(key, PAGE)
    with pytest.raises(ValueError, match="not a document key"):
        store.get(key)
