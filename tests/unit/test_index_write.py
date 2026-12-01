"""write_index never renames the target directory and keeps incomplete Indexes detectable."""
import numpy as np
import pytest

from ska.retrieve import index as ix


def _write(d, n=0):
    return ix.write_index(
        d, chunks=[], embeddings=np.zeros((0, 4), dtype=np.float32), documents=[],
        fingerprint=f"fp{n}", embedder_id="e", embedder_revision="r", reranker_id="x",
        reranker_revision="r", chunking_strategy="s", threads=1,
    )


def test_creates_missing_dir_and_leaves_no_staging(tmp_path):
    d = tmp_path / "a" / "index"
    _write(d)
    assert ix.read_manifest(d)["fingerprint"] == "fp0"
    assert sorted(p.name for p in d.iterdir()) == sorted(ix.INDEX_FILES)


def test_second_write_over_existing_index(tmp_path):
    d = tmp_path / "index"
    _write(d, 1)
    _write(d, 2)
    assert ix.read_manifest(d)["fingerprint"] == "fp2"
    assert not [p for p in d.iterdir() if p.name.startswith(ix.STAGING_PREFIX)]


def test_target_directory_is_never_renamed(tmp_path, monkeypatch):
    d = tmp_path / "index"
    _write(d, 1)
    real = ix.os.replace

    def guard(src, dst):
        assert d not in (ix.Path(src), ix.Path(dst))
        return real(src, dst)

    monkeypatch.setattr(ix.os, "replace", guard)
    _write(d, 2)


def test_interrupted_write_is_incomplete_and_next_write_cleans_up(tmp_path, monkeypatch):
    d = tmp_path / "index"
    _write(d, 1)
    real = ix.os.replace
    calls = []

    def flaky(src, dst):
        calls.append(dst)
        if len(calls) == 2:
            raise OSError("boom")
        return real(src, dst)

    monkeypatch.setattr(ix.os, "replace", flaky)
    with pytest.raises(OSError):
        _write(d, 2)
    monkeypatch.setattr(ix.os, "replace", real)
    assert ix.read_manifest(d) is None
    assert not [p for p in d.iterdir() if p.name.startswith(ix.STAGING_PREFIX)]

    stale = d / f"{ix.STAGING_PREFIX}dead"
    stale.mkdir()
    (stale / "junk").write_text("x")
    _write(d, 3)
    assert not stale.exists()
    assert ix.read_manifest(d)["fingerprint"] == "fp3"
