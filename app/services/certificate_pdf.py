import logging
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from fpdf import FPDF
from jinja2 import Environment, Template

from app.core.config import settings

logger = logging.getLogger(__name__)

TITLE = "Anonymization Certificate"
DELETION_TITLE = "Deletion Certificate"

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
TEMPLATE_NAME = "certificate.html"
DELETION_TEMPLATE_NAME = "deletion_certificate.html"


@lru_cache(maxsize=4)
def _template(name: str) -> Template:
    """
    Compiles a certificate template once, on first use.

    Layouts never change at runtime, so there is nothing to gain from re-reading
    them per certificate. Loading lazily rather than at import keeps a missing
    template from breaking module import.

    autoescape is what stops a dataset title from injecting markup into the
    layout: the name is free user text and lands in the template unfiltered.
    """
    source = (TEMPLATES_DIR / name).read_text(encoding="utf-8")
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


def _format_timestamp(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S %Z").strip()


def _algorithm_label(algorithm: str | None) -> str:
    """
    Maps a stored algorithm key to the human label the strategy registers, e.g.
    ``differential_privacy`` -> ``Differential Privacy (Laplace)``.

    The stored value stays canonical — filters and audits key on it — so only the
    certificate's human-facing text is prettified, from the same registry the API
    exposes rather than a second hand-kept map. Failures degrade instead of sinking
    the certificate: a null algorithm reads ``N/A`` and a key no longer in the
    registry prints raw, so an old certificate still renders.
    """
    if not algorithm:
        return "N/A"

    # Imported here, not at module load: this pulls in the masking stack, and
    # importing the concrete strategies is what triggers their registration.
    from app.core.exceptions import AlgorithmNotFoundException
    from app.services.strategies import (  # noqa: F401 -- side effect: registers strategies
        differential_privacy,
        k_anonymity,
        proportional,
        structure_aware,
    )
    from app.services.strategies.base import MaskingRegistry

    try:
        return MaskingRegistry.get(algorithm).metadata["display_name"]
    except (AlgorithmNotFoundException, KeyError):
        return algorithm


def _write_pdf(*, template_name: str, title: str, values: dict, output_path: str) -> str:
    """
    Shared plumbing for every certificate: render the layout, then write the PDF.

    Only the template and the values differ between certificate types, so the
    sanitising, the escaping and the fpdf handling live here once.
    """
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)

    # Sanitize what goes into the layout, never the layout itself. Every value here
    # arrives from outside this module — user input, config, the database — while
    # the template's own markup is authored in-repo and stays untouched.
    html = _template(template_name).render(
        **{key: _sanitize(value) for key, value in values.items()}
    )

    pdf = FPDF()
    pdf.set_title(title)
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    pdf.write_html(html)
    pdf.output(output_path)

    return output_path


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
    _write_pdf(
        template_name=TEMPLATE_NAME,
        title=TITLE,
        values={
            "platform_name": settings.PLATFORM_NAME,
            "title": TITLE,
            "dataset_name": dataset_name,
            "algorithm": _algorithm_label(algorithm),
            "execution_timestamp": _format_timestamp(execution_timestamp),
            "hash_sha256": hash_sha256,
            "certificate_identifier": certificate_identifier,
        },
        output_path=output_path,
    )

    logger.info(f"Certificate {certificate_identifier}: PDF written to {output_path}")

    return output_path


def generate_deletion_certificate_pdf(
    *,
    dataset_id: int,
    dataset_name: str,
    deletion_timestamp: datetime,
    status: str,
    hash_sha256: str,
    certificate_identifier: str,
    output_path: str,
) -> str:
    """
    Renders the deletion certificate PDF and returns its path.

    ``dataset_id`` is printed on the document because the record cannot keep it:
    the dataset row is gone by the time this is issued, so the foreign key is
    null. The id is an input to the deletion hash, so without it on the page
    nobody could recompute and verify the digest.

    ``canonical_timestamp`` is the exact string fed into the deletion hash
    (``dataset_id:canonical:status``). A verifier can reconstruct the hash by
    running:

        echo -n "<dataset_id>:<canonical_timestamp>:<status>" | sha256sum
    """
    # Same stripping the hash function does — second precision, ISO format, UTC.
    canonical_ts = deletion_timestamp.astimezone(timezone.utc).replace(microsecond=0).isoformat()

    _write_pdf(
        template_name=DELETION_TEMPLATE_NAME,
        title=DELETION_TITLE,
        values={
            "platform_name": settings.PLATFORM_NAME,
            "title": DELETION_TITLE,
            "dataset_id": dataset_id,
            "dataset_name": dataset_name,
            "deletion_timestamp": _format_timestamp(deletion_timestamp),
            "canonical_timestamp": canonical_ts,
            "status": status,
            "hash_sha256": hash_sha256,
            "certificate_identifier": certificate_identifier,
        },
        output_path=output_path,
    )

    logger.info(f"Certificate {certificate_identifier}: deletion PDF written to {output_path}")

    return output_path
