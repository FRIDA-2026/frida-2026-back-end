from datetime import datetime, timezone

from pypdf import PdfReader

EXECUTED_AT = datetime(2026, 7, 15, 14, 30, tzinfo=timezone.utc)
HASH = "a1b2c3d4" * 8  # 64 hex chars, like a real digest
IDENTIFIER = "3f8a1c2e-0000-4000-8000-000000000001"


def _pdf_text(path) -> str:
    """Extracts the PDF's text. Line breaks are collapsed so an assertion never
    depends on where the renderer happened to wrap a value."""
    reader = PdfReader(str(path))
    raw = "\n".join(page.extract_text() or "" for page in reader.pages)
    return " ".join(raw.split())


def _render(tmp_path, **overrides) -> str:
    from app.services.certificate_pdf import generate_certificate_pdf

    kwargs = dict(
        dataset_name="Census 2026",
        algorithm="k_anonymity",
        execution_timestamp=EXECUTED_AT,
        hash_sha256=HASH,
        certificate_identifier=IDENTIFIER,
        output_path=str(tmp_path / "cert.pdf"),
    )
    kwargs.update(overrides)
    return generate_certificate_pdf(**kwargs)


def test_generates_a_valid_pdf_file(tmp_path):
    """generate_certificate_pdf writes a real PDF at the requested path."""
    from app.services.certificate_pdf import generate_certificate_pdf

    target = tmp_path / "cert.pdf"

    output_path = generate_certificate_pdf(
        dataset_name="Census 2026",
        algorithm="k_anonymity",
        execution_timestamp=datetime(2026, 7, 15, 14, 30, tzinfo=timezone.utc),
        hash_sha256="a" * 64,
        certificate_identifier="3f8a1c2e-0000-4000-8000-000000000001",
        output_path=str(target),
    )

    assert output_path == str(target)
    assert target.exists()
    assert target.read_bytes().startswith(b"%PDF")


def test_pdf_states_what_the_certificate_attests(tmp_path):
    """Every field the certificate is required to carry is rendered on the page."""
    output_path = _render(tmp_path)
    text = _pdf_text(output_path)

    assert "Anonymization Certificate" in text  # title
    assert "FRIDA" in text  # platform name
    assert "Census 2026" in text  # dataset name
    assert "k-Anonymity" in text  # algorithm shown by its human label, not the raw key
    assert HASH in text  # SHA-256 of the anonymized file
    assert IDENTIFIER in text  # certificate identifier
    assert "2026-07-15" in text and "14:30" in text  # execution timestamp


def test_dataset_name_outside_latin1_does_not_sink_the_certificate(tmp_path):
    """A dataset title is free user text, and the core PDF fonts only encode
    latin-1. An exotic character must degrade the name, never cost the user the
    certificate: the hash and the identifier are what the document exists for."""
    output_path = _render(tmp_path, dataset_name="Censo 2026 📊 数据")
    text = _pdf_text(output_path)

    assert HASH in text
    assert IDENTIFIER in text
    assert "Censo 2026" in text


def test_dataset_name_cannot_inject_markup(tmp_path):
    """The title is free user text interpolated into the certificate's markup.
    A crafted title must land as text, never as layout."""
    text = _pdf_text(_render(tmp_path, dataset_name="<h1>INJECTED</h1>"))

    # Escaped, the tags survive as literal characters. Interpreted, they would
    # have been consumed as markup and only "INJECTED" would remain.
    assert "<h1>INJECTED</h1>" in text
    assert HASH in text


def test_non_string_values_reach_the_page_as_text(tmp_path):
    """Values arrive from config and the database, and neither guarantees a string
    at runtime — pydantic's Settings doesn't validate on assignment. A number must
    render as text rather than sink the certificate."""
    from app.services.certificate_pdf import _sanitize

    assert _sanitize(42) == "42"
    assert _sanitize(None) == "None"


def test_missing_algorithm_is_rendered_explicitly(tmp_path):
    """Certificate.algorithm is nullable, so the renderer must say something
    rather than leave the field blank."""
    text = _pdf_text(_render(tmp_path, algorithm=None))

    assert "N/A" in text


def test_long_dataset_name_wraps_instead_of_overflowing(tmp_path):
    """A 255-char title (the column's limit) must not push content off the page."""
    long_name = "Pesquisa Nacional por Amostra de Domicilios Continua " * 5
    text = _pdf_text(_render(tmp_path, dataset_name=long_name[:255]))

    assert HASH in text
    assert "Pesquisa Nacional" in text
