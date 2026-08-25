import logging
from abc import ABC, abstractmethod
from collections.abc import Iterator
from enum import StrEnum
from pathlib import Path
from typing import IO, Any, ClassVar

import polars as pl

from app.core.config import settings
from app.core.exceptions import DatasetFileTypeException, DatasetValidationException

logger = logging.getLogger(__name__)

Source = str | Path | IO[bytes]


class Format(StrEnum):
    CSV = "csv"
    XLSX = "xlsx"
    XLS = "xls"
    JSON = "json"
    PARQUET = "parquet"
    SQLITE = "sqlite"


class ExportFormat(StrEnum):
    """Formats the API will convert a canonical dataset into on download.

    Deliberately narrower than ``Format``: every member here must either have
    a registered writer, or (PARQUET specifically) be handled as a zero-copy
    passthrough of the canonical file in ``DatasetService.download_dataset``,
    which never reaches ``FormatRegistry.get_writer`` at all -- the canonical
    file already *is* the requested format, so there's nothing to convert.
    ``Format`` also covers ingestion-only formats (e.g. xlsx, sqlite) that
    aren't valid export targets, so it isn't fit to be the public contract
    for the download endpoint's ``?format=`` param.
    """

    CSV = "csv"
    SQLITE = "sqlite"  # Review Fix: Added sqlite to ExportFormat
    PARQUET = "parquet"
    JSON = "json"


_EXTENSION_MAP: dict[str, Format] = {
    ".csv": Format.CSV,
    ".xlsx": Format.XLSX,
    ".xls": Format.XLS,
    ".json": Format.JSON,
    ".ndjson": Format.JSON,
    ".jsonl": Format.JSON,
    ".parquet": Format.PARQUET,
    ".sqlite": Format.SQLITE,
    ".sqlite3": Format.SQLITE,
    ".db": Format.SQLITE,
}

# Signatures long enough to disambiguate every supported format from a single
# prefix read; none is a prefix of another, so check order doesn't matter.
_SQLITE_MAGIC = b"SQLite format 3\x00"
_PARQUET_MAGIC = b"PAR1"
_ZIP_MAGIC = b"PK\x03\x04"  # .xlsx (and other zip-based Office formats)
_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # legacy .xls (Compound File)
_JSON_LEADING_CHARS = (b"{", b"[")

# Generous enough to skip past leading whitespace/newlines before JSON's
# first token, while staying cheap (a single small read either way).
_SNIFF_BUFFER_SIZE = 128


class FormatRegistry:
    """Maps a :class:`Format` to the reader/writer class that handles it.

    Mirrors ``MaskingRegistry`` in ``app.services.strategies.base``: concrete
    adapters register themselves via decorator, so adding a new format never
    requires touching the call sites that already dispatch on ``Format``.
    """

    _readers: dict[Format, type["FormatReader"]] = {}
    _writers: dict[Format, type["FormatWriter"]] = {}

    @classmethod
    def register_reader(cls, fmt: Format, reader_cls: type["FormatReader"]) -> None:
        cls._readers[fmt] = reader_cls

    @classmethod
    def register_writer(cls, fmt: Format, writer_cls: type["FormatWriter"]) -> None:
        cls._writers[fmt] = writer_cls

    @classmethod
    def get_reader(cls, fmt: Format) -> "FormatReader":
        if fmt not in cls._readers:
            raise DatasetFileTypeException(f"No reader registered for format '{fmt.value}'.")
        return cls._readers[fmt]()

    @classmethod
    def get_writer(cls, fmt: Format) -> "FormatWriter":
        if fmt not in cls._writers:
            raise DatasetFileTypeException(f"No writer registered for format '{fmt.value}'.")
        return cls._writers[fmt]()


def register_reader(fmt: Format):
    """Class decorator: registers a concrete FormatReader for ``fmt``."""

    def decorator(reader_cls: type["FormatReader"]) -> type["FormatReader"]:
        FormatRegistry.register_reader(fmt, reader_cls)
        return reader_cls

    return decorator


def register_writer(fmt: Format):
    """Class decorator: registers a concrete FormatWriter for ``fmt``."""

    def decorator(writer_cls: type["FormatWriter"]) -> type["FormatWriter"]:
        FormatRegistry.register_writer(fmt, writer_cls)
        return writer_cls

    return decorator


class FormatReader(ABC):
    """Reads a tabular source into Polars, regardless of on-disk format."""

    requires_seekable_source: ClassVar[bool] = False
    """True if this format's on-disk layout (e.g. a footer at EOF, or
    per-chunk offsets) makes it unreadable from a single forward-only pass.
    Callers feeding a non-seekable stream (e.g. a live decryption pipe) must
    fully materialize such formats into a seekable buffer first -- reading
    them directly would either fail outright or, worse, silently force the
    underlying library to buffer the whole source anyway with no guardrail."""

    @abstractmethod
    def read(self, source: Source, **options: Any) -> pl.DataFrame:
        """Fully materializes ``source`` into a DataFrame."""

    @abstractmethod
    def read_batches(
        self, source: Source, *, batch_size: int = settings.STREAM_BATCH_SIZE, **options: Any
    ) -> Iterator[pl.DataFrame]:
        """Streams ``source`` as DataFrame chunks of at most ``batch_size`` rows."""

    @staticmethod
    def detect(source: Source, *, override: "Format | str | None" = None) -> Format:
        """
        Resolves which :class:`Format` ``source`` is in.

        Priority: an explicit ``override`` always wins (the caller knows best);
        otherwise the filename extension is trusted, since it is cheap and
        correct for the overwhelming majority of real uploads; content
        sniffing is only a fallback for missing or unreliable filenames,
        since it requires reading bytes and cannot always be done (e.g. a
        non-seekable stream with no name).

        A wrong-but-present extension still wins over the real content: this
        is deliberate. Trusting an explicit signal over a heuristic is the
        cheaper failure mode, since a mismatch surfaces immediately as a
        clear parse error, rather than a silent misdetection.
        """
        if override is not None:
            try:
                return Format(override)
            except ValueError as e:
                raise DatasetFileTypeException(f"Unknown format override: '{override}'.") from e

        name = _source_name(source)
        if name:
            ext = Path(name).suffix.lower()
            if ext == ".sql":
                raise DatasetValidationException("PostgreSQL dumps (.sql) are not yet supported.")
            fmt = _EXTENSION_MAP.get(ext)
            if fmt is not None:
                return fmt

        return _sniff_content(source)


class FormatWriter(ABC):
    """Persists a Polars DataFrame to a destination, regardless of format."""

    media_type: ClassVar[str]  # e.g. "text/csv"

    @abstractmethod
    def write(self, df: pl.DataFrame, destination: Source, **options: Any) -> None:
        """Writes ``df`` to ``destination``."""

    def write_batch(self, df: pl.DataFrame, destination: Source, *, is_first_batch: bool) -> None:
        """
        Writes one batch of an incrementally-streamed export, where
        ``destination`` accumulates writes across repeated calls (e.g. an
        open buffer written to once per batch, whose bytes are then
        concatenated across calls).

        Not every format can be built this way: a binary container format
        whose layout depends on the whole result upfront (e.g. Parquet's
        footer/row-group metadata -- see FormatReader.requires_seekable_source
        for why) can't just have batches appended one after another. The
        default here raises rather than guessing at kwargs another format's
        write() doesn't recognize -- a format capable of true incremental,
        line-oriented output (CSV) overrides this explicitly instead.
        """
        raise NotImplementedError(f"{type(self).__name__} does not support incremental/streamed export.")

    def finish_stream(self, destination: Source) -> None:  # noqa: B027
        """Finalizes incremental output if needed (e.g. closing JSON array)."""

    @property
    def supports_incremental(self) -> bool:
        """Returns True if this writer supports incremental/streamed export."""
        return type(self).write_batch is not FormatWriter.write_batch


def _source_name(source: Source) -> str | None:
    if isinstance(source, Path):
        return str(source)
    if isinstance(source, str):
        return source
    # FastAPI's UploadFile-style objects expose `.filename`; plain file
    # handles and tempfiles expose `.name`. Neither is guaranteed.
    return getattr(source, "filename", None) or getattr(source, "name", None)


def _sniff_content(source: Source) -> Format:
    header = _peek(source, _SNIFF_BUFFER_SIZE)

    # Review Fix: Block .sql memory streams by looking for common SQL dump keywords
    if header.lstrip().upper().startswith((b"CREATE TABLE", b"INSERT INTO", b"--", b"/*")):
        raise DatasetValidationException("PostgreSQL dumps (.sql) are not yet supported.")

    if header.startswith(_SQLITE_MAGIC):
        return Format.SQLITE
    if header.startswith(_PARQUET_MAGIC):
        return Format.PARQUET
    if header.startswith(_ZIP_MAGIC):
        return Format.XLSX
    if header.startswith(_OLE2_MAGIC):
        return Format.XLS
    if header.lstrip()[:1] in _JSON_LEADING_CHARS:
        return Format.JSON

    logger.debug("Content sniffing found no known binary signature; defaulting to CSV.")
    return Format.CSV


def _peek(source: Source, n: int) -> bytes:
    if isinstance(source, str | Path):
        with open(source, "rb") as f:
            return f.read(n)

    if not source.seekable():
        raise DatasetFileTypeException(
            "Cannot detect the format of a non-seekable stream without a filename or an explicit override."
        )

    position = source.tell()
    data = source.read(n)
    source.seek(position)

    if isinstance(data, str):
        data = data.encode("utf-8", errors="ignore")
    return data
