from pathlib import Path


def download_acsincome_datasets(output_dir: Path) -> None:
    from folktables import ACSDataSource, ACSIncome

    states: dict[str, str] = {
        "AL": "Alabama",
        "CA": "California",
        "FL": "Florida",
        "GA": "Georgia",
        "IL": "Illinois",
        "MI": "Michigan",
        "NJ": "NewJersey",
        "NY": "NewYork",
        "NC": "NorthCarolina",
        "OH": "Ohio",
        "PA": "Pennsylvania",
        "TX": "Texas",
        "VA": "Virginia",
    }

    for code, name in states.items():
        data_source = ACSDataSource(
            survey_year="2018",
            horizon="1-Year",
            survey="person",
            root_dir=str(output_dir.parent / "folktables"),
        )
        acs_data = data_source.get_data(states=[code], download=True)
        features, label, _group = ACSIncome.df_to_pandas(acs_data)

        state_dir = output_dir / name
        state_dir.mkdir(parents=True, exist_ok=True)
        features.to_csv(state_dir / "features.csv", index=False)
        if hasattr(label, "to_frame"):
            labels = label.to_frame(name="income_label")
        else:
            labels = label.copy()
            labels.columns = ["income_label"]
        labels.to_csv(state_dir / "labels.csv", index=False)
