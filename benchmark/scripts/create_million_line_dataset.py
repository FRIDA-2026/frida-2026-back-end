from pathlib import Path


def create_million_line_dataset(joined_dir: Path, output_path: Path) -> None:
    import pandas as pd

    files = [pd.read_csv(path) for path in sorted(joined_dir.glob("*.csv"))]
    if not files:
        raise FileNotFoundError(f"No joined ACSIncome files found in {joined_dir}.")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    pd.concat(files, ignore_index=True).to_csv(output_path, index=False)
