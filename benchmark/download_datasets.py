"""Download the source datasets used by the pipeline benchmark."""

import argparse
import hashlib
import json
import logging
import shutil
import zipfile
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"
ADULT_HANDLE = "uciml/adult-census-income"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_adult(data_dir: Path) -> Path:
    import kagglehub

    destination = data_dir / "adult"
    destination.mkdir(parents=True, exist_ok=True)
    extracted = destination / "adult_data.csv"
    if extracted.exists():
        return extracted

    downloaded = Path(kagglehub.dataset_download(ADULT_HANDLE, path="adult.csv", output_dir=str(destination)))
    if not zipfile.is_zipfile(downloaded):
        return downloaded

    with zipfile.ZipFile(downloaded) as archive:
        member = next((name for name in archive.namelist() if Path(name).name == "adult.csv"), None)
        if member is None:
            raise RuntimeError(f"Kaggle archive does not contain adult.csv: {downloaded}")
        with archive.open(member) as source, extracted.open("wb") as target:
            shutil.copyfileobj(source, target)
    return extracted


def download_acs_income(data_dir: Path, year: int, states: list[str]) -> Path:
    from folktables import ACSDataSource, ACSIncome

    destination = data_dir / f"acs_income_{year}_{'_'.join(states)}.csv"
    if destination.exists():
        return destination

    source = ACSDataSource(
        survey_year=str(year), horizon="1-Year", survey="person", root_dir=str(data_dir / "folktables")
    )
    raw = source.get_data(states=states, download=True)
    features, labels, _ = ACSIncome.df_to_pandas(raw)
    features = features.reset_index(drop=True)
    features["income_label"] = labels.reset_index(drop=True).astype(int)
    features.to_csv(destination, index=False)
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, default=2018, help="ACS survey year (default: 2018)")
    parser.add_argument("--states", nargs="+", default=["AL"], help="ACS state codes (default: AL)")
    args = parser.parse_args()

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    states = [state.upper() for state in args.states]
    adult = download_adult(DATA_DIR)
    acs = download_acs_income(DATA_DIR, args.year, states)
    manifest = {
        "adult": {"source": ADULT_HANDLE, "path": str(adult), "sha256": sha256(adult)},
        "acs_income": {
            "source": "folktables.ACSIncome",
            "year": args.year,
            "states": states,
            "path": str(acs),
            "sha256": sha256(acs),
        },
    }
    manifest_path = DATA_DIR / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.info("Datasets ready. Manifest: %s", manifest_path)


if __name__ == "__main__":
    main()
