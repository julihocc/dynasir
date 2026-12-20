"""
Validation: Real-World United States Measles Data (Issue #142).

Demonstrates native annual frequency (YE), incidence mode with zero-safe
offset, coverage-based SIRDV with MCV1 vaccination coverage, outbreak-specific
evaluation metrics, outbreak alert monitoring, and Monte Carlo probabilistic
forecasting using bundled Our World in Data surveillance files.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from dynasir import DataContainer, Model


def load_usa_measles_data(data_dir: Path | None = None) -> pd.DataFrame:
    """Load and align United States measles cases and MCV1 coverage (1980-2024)."""
    base = data_dir or (Path(__file__).resolve().parent / "data" / "owid")
    cases_df = pd.read_csv(base / "measles_us_cases.csv")
    mcv1_df = pd.read_csv(base / "measles_vaccination_mcv1.csv")
    mcv1_col = "Share of one-year-olds who have had one dose of the measles vaccine"

    us_cases = cases_df[
        (cases_df["Entity"] == "United States")
        & (cases_df["Year"] >= 1980)
        & (cases_df["Year"] <= 2024)
    ][["Year", "Number of measles cases"]].rename(
        columns={"Number of measles cases": "I"}
    )

    us_mcv1 = mcv1_df[
        (mcv1_df["Entity"] == "United States")
        & (mcv1_df["Year"] >= 1980)
        & (mcv1_df["Year"] <= 2024)
    ][["Year", mcv1_col]].rename(columns={mcv1_col: "V"})

    merged = pd.merge(us_cases, us_mcv1, on="Year", how="inner").sort_values("Year")
    merged["Date"] = pd.to_datetime(merged["Year"].astype(str), format="%Y") + pd.offsets.YearEnd(0)
    merged = merged.set_index("Date")
    merged["D"] = (merged["I"] * 0.001).cumsum()
    merged["N"] = 331_000_000.0
    return merged[["I", "D", "N", "V"]]


def main() -> None:
    """Run end-to-end United States measles validation."""
    print("=" * 80)
    print("United States Real-World Measles Validation (1980-2024)")
    print("=" * 80)

    data = load_usa_measles_data()
    print(f"Loaded {len(data)} annual observations ({data.index[0].year}-{data.index[-1].year})")
    print(f"Incident cases range: {data['I'].min():.0f} - {data['I'].max():.0f}")

    container = DataContainer(
        data,
        mode="incidence",
        frequency="YE",
        window=1,
        incidence_offset=1.0,
        coverage_based=True,
        waning_rate=0.005,
    )
    model = Model(
        container,
        start="1980-12-31",
        stop="2018-12-31",
        herd_threshold=0.95,
    )
    model.create_model()
    model.fit_model(max_lag=2)
    model.forecast(steps=6)
    model.run_simulations(n_jobs=1)
    model.generate_result()

    testing = container.data.loc[model.forecasting_interval]
    evaluation = model.evaluate_forecast(
        testing,
        compartment_codes=("I",),
        outbreak_threshold=200.0,
        outbreak_method="median",
    )
    alerts = model.monitor_outbreaks(
        threshold=200.0, method="median", include_historical=True
    )
    prob = model.forecast_probabilistic(
        periods=6, n_simulations=1000, outbreak_threshold=200.0, seed=42
    )
    gap = model.calculate_herd_immunity_gap()

    print("\nMedian vs Mean Incident Forecast (2019-2024):")
    print("Note: 'mean' reflects upper-scenario exponential tail; use 'median' and Monte Carlo quantiles.")
    print(model.results["I"][["median", "mean"]].round(1).to_string())
    print("\nOutbreak Metrics (I, method='median', threshold=200):")
    print(evaluation["I"]["outbreak"])
    print(f"\nDetected {len(alerts)} historical/forecast alert episode(s).")
    print(
        f"Any-outbreak probability (>200 cases, 2019-2024): "
        f"{prob['any_outbreak_probability']:.1%}"
    )
    print(f"Mean MCV1 herd immunity gap (95% threshold): {gap.mean():.2%}")


if __name__ == "__main__":
    main()
