"""Chunked read is an optional loader capability, not a pec_csv branch (#1365).

``streaming`` asks the loader class for `SupportsChunkedRead` instead of
comparing the instrument name, and checking another instrument must not
import the PEC loader.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap

import pytest

from cellpy.readers import streaming
from cellpy.readers.instruments.contract import InstrumentLoader, SupportsChunkedRead

pytestmark = pytest.mark.essential


class ChunkedOnly:
    """Advertises the chunked-read capability and nothing else."""

    @classmethod
    def chunked_reader(cls, chunk_rows):
        return object()


class NoChunks:
    def load(self, source, **kwargs):
        return ()


def test_a_loader_with_chunked_reader_has_the_capability():
    assert issubclass(ChunkedOnly, SupportsChunkedRead)
    assert isinstance(ChunkedOnly(), SupportsChunkedRead)
    assert not issubclass(NoChunks, SupportsChunkedRead)
    assert not isinstance(NoChunks(), SupportsChunkedRead)


def test_chunked_read_is_not_part_of_the_loader_contract():
    assert not issubclass(ChunkedOnly, InstrumentLoader)


def test_pec_csv_has_the_capability_and_other_loaders_do_not():
    from cellpy.readers.instruments.neware_txt import DataLoader as NewareLoader
    from cellpy.readers.instruments.pec_csv import DataLoader as PecLoader

    assert issubclass(PecLoader, SupportsChunkedRead)
    assert not issubclass(NewareLoader, SupportsChunkedRead)
    assert streaming._chunked_loader("pec_csv") is PecLoader
    assert streaming._chunked_loader("neware_txt") is None
    assert streaming._chunked_loader("no_such_instrument") is None
    assert streaming._chunked_loader(None) is None


def test_chunked_reader_follows_the_chunk_engine(monkeypatch):
    from cellpy import config
    from cellpy.readers.instruments.pec_csv import ChunkedRead, DataLoader
    from cellpy.readers.instruments.pec_csv_spool import SpooledRead
    from cellpy.readers.instruments.pec_csv_stream import StreamRead

    for engine, reader in (("pandas", ChunkedRead), ("polars", SpooledRead), ("stream", StreamRead)):
        monkeypatch.setattr(config.reader, "chunk_engine", engine, raising=False)
        assert type(DataLoader.chunked_reader(10)) is reader
    monkeypatch.setattr(config.reader, "chunk_engine", "nope", raising=False)
    with pytest.raises(ValueError, match="chunk_engine"):
        DataLoader.chunked_reader(10)


def test_checking_another_instrument_does_not_import_pec_csv(tmp_path):
    """``chunk_rows`` with another instrument raises, and PEC stays unimported."""
    script = textwrap.dedent(
        """
        import sys
        from cellpy.readers import streaming

        pec = [m for m in sys.modules if m.startswith("cellpy.readers.instruments.pec_csv")]
        assert not pec, pec
        try:
            streaming._check_chunk_rows(100, "neware_txt", {})
        except ValueError as exc:
            assert "neware_txt" in str(exc) and "lacks chunked-read support" in str(exc), exc
        else:
            raise AssertionError("no ValueError")
        pec = [m for m in sys.modules if m.startswith("cellpy.readers.instruments.pec_csv")]
        assert not pec, pec
        print("ok")
        """
    )
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().endswith("ok")
