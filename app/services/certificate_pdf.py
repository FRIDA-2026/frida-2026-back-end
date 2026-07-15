import logging
from datetime import datetime
from pathlib import Path

from fpdf import FPDF
from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.core.config import settings

logger = logging.getLogger(__name__)

TITLE = "Anonymization Certificate"
TEMPLATE_NAME = "certificate.html"
TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"

# autoescape is what keeps a dataset title from injecting markup into the layout:
# the name is free user text and lands in the template unfiltered otherwise.
_env = Environment(
    loader=FileSystemLoader(TEMPLATES_DIR),
    autoescape=select_autoescape(default_for_string=True, default=True),
)


def _sanitize(text: str) -> str:
    """
    Drops characters the core PDF fonts cannot encode.

    Those fonts are latin-1 only, which covers Portuguese but not every title a
    user may type. Losing an exotic character costs a few glyphs in the dataset
    name; letting it raise would cost the whole certificate, and the hash and
    identifier are what the document exists to carry.
    """
    return text.encode("latin-1", errors="replace").decode("latin-1")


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
    return _env.get_template(TEMPLATE_NAME).render(
        platform_name=settings.PLATFORM_NAME,
        title=TITLE,
        dataset_name=dataset_name,
        algorithm=algorithm or "N/A",
        execution_timestamp=execution_timestamp.strftime("%Y-%m-%d %H:%M:%S %Z").strip(),
        hash_sha256=hash_sha256,
        certificate_identifier=certificate_identifier,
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
    pdf.write_html(_sanitize(html))
    pdf.output(output_path)

    logger.info(f"Certificate {certificate_identifier}: PDF written to {output_path}")

    return output_path
