from pathlib import Path


def download_adult_dataset(output_dir: Path) -> None:
    import kagglehub

    source_dir = Path(kagglehub.dataset_download("uciml/adult-census-income"))
    adult_csv = next(source_dir.rglob("adult.csv"), None)
    if adult_csv is None:
        raise FileNotFoundError("Kaggle Adult Census Income dataset did not contain adult.csv.")

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "adult.csv").write_bytes(adult_csv.read_bytes())
