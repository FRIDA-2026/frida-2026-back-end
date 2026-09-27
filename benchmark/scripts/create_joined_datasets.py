from pathlib import Path


def create_joined_datasets(original_dir: Path, output_dir: Path) -> None:
    import pandas as pd

    output_dir.mkdir(parents=True, exist_ok=True)
    for state_dir in original_dir.iterdir():
        if state_dir.is_dir():
            features = pd.read_csv(state_dir / "features.csv")
            labels = pd.read_csv(state_dir / "labels.csv")
            pd.concat([features, labels], axis=1).to_csv(output_dir / f"{state_dir.name}.csv", index=False)
