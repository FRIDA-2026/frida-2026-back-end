import logging
from pathlib import Path

from create_joined_datasets import create_joined_datasets
from create_million_line_dataset import create_million_line_dataset
from download_adult_dataset import download_adult_dataset
from download_datasets import download_acsincome_datasets

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
logger = logging.getLogger(__name__)


def main() -> None:
    adult_dir = DATA_DIR / "adult"
    acs_dir = DATA_DIR / "acsincome"
    original_dir = acs_dir / "original"
    joined_dir = acs_dir / "joined"
    consolidated_path = acs_dir / "one_million_line" / "acs_income.csv"

    logger.info("Downloading datasets...")
    download_acsincome_datasets(original_dir)
    download_adult_dataset(adult_dir)

    logger.info("Joining features and labels into one dataset for ACSIncome datasets...")
    create_joined_datasets(original_dir, joined_dir)

    logger.info("Concatenating ACSIncome dataset into one...")
    create_million_line_dataset(joined_dir, consolidated_path)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    main()
