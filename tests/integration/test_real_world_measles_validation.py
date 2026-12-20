"""Offline integration tests for real-world measles validation (#142)."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from dynasir import DataContainer, Model

OWID_DIR = Path(__file__).resolve().parents[2] / "examples" / "data" / "owid"


def _load_usa_annual() -> pd.DataFrame:
    cases = pd.read_csv(OWID_DIR / "measles_us_cases.csv")
    mcv1 = pd.read_csv(OWID_DIR / "measles_vaccination_mcv1.csv")
    mcv1_col = "Share of one-year-olds who have had one dose of the measles vaccine"

    us_cases = cases[
        (cases["Entity"] == "United States")
        & (cases["Year"] >= 1980)
        & (cases["Year"] <= 2024)
    ][["Year", "Number of measles cases"]].rename(
        columns={"Number of measles cases": "I"}
    )
    us_mcv1 = mcv1[
        (mcv1["Entity"] == "United States")
        & (mcv1["Year"] >= 1980)
        & (mcv1["Year"] <= 2024)
    ][["Year", mcv1_col]].rename(columns={mcv1_col: "V"})

    merged = pd.merge(us_cases, us_mcv1, on="Year", how="inner").sort_values("Year")
    merged["Date"] = pd.to_datetime(
        merged["Year"].astype(str), format="%Y"
    ) + pd.offsets.YearEnd(0)
    merged = merged.set_index("Date")
    merged["D"] = (merged["I"] * 0.001).cumsum()
    merged["N"] = 331_000_000.0
    return merged[["I", "D", "N", "V"]]


def _load_mexico_annual() -> pd.DataFrame:
    cases = pd.read_csv(OWID_DIR / "reported_cases_measles.csv")
    mcv1 = pd.read_csv(OWID_DIR / "measles_vaccination_mcv1.csv")
    mcv1_col = "Share of one-year-olds who have had one dose of the measles vaccine"

    mx_cases = cases[
        (cases["Entity"] == "Mexico")
        & (cases["Year"] >= 1980)
        & (cases["Year"] <= 2023)
    ][["Year", "Measles - number of reported cases"]].rename(
        columns={"Measles - number of reported cases": "I"}
    )
    mx_mcv1 = mcv1[
        (mcv1["Entity"] == "Mexico") & (mcv1["Year"] >= 1980) & (mcv1["Year"] <= 2023)
    ][["Year", mcv1_col]].rename(columns={mcv1_col: "V"})

    merged = pd.merge(mx_cases, mx_mcv1, on="Year", how="inner").sort_values("Year")
    merged["Date"] = pd.to_datetime(
        merged["Year"].astype(str), format="%Y"
    ) + pd.offsets.YearEnd(0)
    merged = merged.set_index("Date")
    merged["D"] = (merged["I"] * 0.001).cumsum()
    merged["N"] = 128_000_000.0
    return merged[["I", "D", "N", "V"]]


def test_real_world_usa_measles_workflow():
    """Verify full annual incidence + coverage-based SIRDV workflow on USA data."""
    df = _load_usa_annual()
    container = DataContainer(
        df,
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

    fc_i = model.results["I"]
    assert not fc_i.isna().any().any()
    assert (fc_i["median"] >= 0.0).all()

    testing = container.data.loc[model.forecasting_interval]
    ev = model.evaluate_forecast(
        testing, compartment_codes=("I",), outbreak_threshold=200.0
    )
    assert "outbreak" in ev["I"]

    alerts = model.monitor_outbreaks(
        threshold=200.0, method="median", include_historical=True
    )
    assert not alerts.empty

    prob = model.forecast_probabilistic(
        periods=6, n_simulations=300, outbreak_threshold=200.0, seed=42
    )
    assert 0.0 <= prob["any_outbreak_probability"] <= 1.0

    gap = model.calculate_herd_immunity_gap()
    assert len(gap) > 0
    assert np.isfinite(gap.values).all()


def test_real_world_mexico_measles_elimination_workflow():
    """Verify Mexico measles workflow including zero-case elimination years."""
    df = _load_mexico_annual()
    assert (df["I"] == 0).sum() >= 10  # Elimination period present

    container = DataContainer(
        df,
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
    model.forecast(steps=5)
    model.run_simulations(n_jobs=1)
    model.generate_result()

    fc_i = model.results["I"]
    assert not fc_i.isna().any().any()
    assert (fc_i["median"] >= 0.0).all()

    prob = model.forecast_probabilistic(
        periods=5, n_simulations=300, outbreak_threshold=50.0, seed=42
    )
    assert 0.0 <= prob["any_outbreak_probability"] <= 1.0
    gap = model.calculate_herd_immunity_gap()
    assert gap.iloc[0] > 0.5  # Low 1980s MCV1 coverage (~21-30%) vs 95% threshold
