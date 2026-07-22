import logging
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from fpdf import FPDF
from jinja2 import Environment, Template

from app.core.config import settings

logger = logging.getLogger(__name__)

TITLE = "Anonymization Certificate"
TEMPLATE_PATH = (
    Path(__file__).resolve().parent.parent / "templates" / "certificate.html"
)


@lru_cache(maxsize=1)
def _template() -> Template:
    """
    Compiles the certificate template once, on first use.

    The layout never changes at runtime, so there is nothing to gain from
    re-reading it per certificate. Loading lazily rather than at import keeps a
    missing template from breaking module import.

    autoescape is what stops a dataset title from injecting markup into the
    layout: the name is free user text and lands in the template unfiltered.
    """
    source = TEMPLATE_PATH.read_text(encoding="utf-8")
    return Environment(autoescape=True).from_string(source)


def _sanitize(value: object) -> str:
    """
    Renders a template value as text the core PDF fonts can encode.

    Those fonts are latin-1 only, which covers Portuguese but not every title a
    user may type. Losing an exotic character costs a few glyphs in the dataset
    name; letting it raise would cost the whole certificate, and the hash and
    identifier are what the document exists to carry. Values arrive from config
    and the database, so the same reasoning covers a non-string slipping in.
    """
    return str(value).encode("latin-1", errors="replace").decode("latin-1")


def _render_html(
    *,
    dataset_name: str,
    algorithm: str | None,
    execution_timestamp: datetime,
    hash_sha256: str,
    certificate_identifier: str,
) -> str:
    """Builds the certificate's markup. Kept separate so the layout can be
    reworked in the template without touching the PDF plumbing."""
    values = {
        "platform_name": settings.PLATFORM_NAME,
        "title": TITLE,
        "dataset_name": dataset_name,
        "algorithm": algorithm or "N/A",
        "execution_timestamp": execution_timestamp.strftime(
            "%Y-%m-%d %H:%M:%S %Z"
        ).strip(),
        "hash_sha256": hash_sha256,
        "certificate_identifier": certificate_identifier,
    }
    # Sanitize what goes into the layout, never the layout itself. Every value here
    # arrives from outside this module — user input, config, the database — while
    # the template's own markup is authored in-repo and stays untouched.
    return _template().render(
        **{key: _sanitize(value) for key, value in values.items()}
    )


def generate_certificate_pdf(
    *,
    dataset_name: str,
    algorithm: str | None,
    execution_timestamp: datetime,
    hash_sha256: str,
    certificate_identifier: str,
    output_path: str,
) -> str:
    """
    Renders the anonymization certificate PDF and returns its path.

    The certificate attests that the anonymized artifact carries ``hash_sha256``
    at ``execution_timestamp``; ``certificate_identifier`` is what a verifier
    quotes to look the record back up.
    """
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)

    html = _render_html(
        dataset_name=dataset_name,
        algorithm=algorithm,
        execution_timestamp=execution_timestamp,
        hash_sha256=hash_sha256,
        certificate_identifier=certificate_identifier,
    )

    pdf = FPDF()
    pdf.set_title(TITLE)
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    pdf.write_html(html)
    pdf.output(output_path)

    logger.info(f"Certificate {certificate_identifier}: PDF written to {output_path}")

    return output_path
