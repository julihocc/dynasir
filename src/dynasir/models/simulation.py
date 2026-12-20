"""
Epidemic simulation engine.
"""

import itertools
import logging
import multiprocessing as mp
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from typing import Any, Dict, Optional, Tuple

import numpy as np
import pandas as pd
from box import Box
from scipy.stats import gmean, hmean

from ..core.config import get_settings
from ..core.constants import ACTIVE_INFECTIONS, FORECASTING_LEVELS, RESULT_COMPARTMENTS
from ..data.features import LOG_ALPHA


def _warn_if_flat_median_incidence_forecast(
    data: pd.DataFrame, results: Dict[str, pd.DataFrame]
) -> None:
    if "I" not in results or "I" not in data:
        return

    historical = data["I"].dropna().to_numpy()
    median_forecast = results["I"]["median"].to_numpy()
    if (
        len(historical) > 1
        and np.ptp(historical) > 0
        and len(median_forecast) > 1
        and np.allclose(median_forecast, median_forecast[0])
    ):
        logging.warning(
            "The median infected forecast is flat across %d periods despite "
            "variation in the training data. This does not rule out future "
            "outbreaks; interpret the forecast cautiously and consider "
            "additional data or external importation assumptions.",
            len(median_forecast),
        )


def _run_monte_carlo_chunk(
    s0: float,
    i0: float,
    r0: float,
    d0: float,
    a0: float,
    c0: float,
    i_stock0: float,
    v0: float,
    alpha_chunk: np.ndarray,
    beta_chunk: np.ndarray,
    gamma_chunk: np.ndarray,
    delta_chunk: Optional[np.ndarray],
    importation_rate: float,
    cohort: bool,
    incidence_stock: bool,
    has_vaccination: bool,
    waning_rate: float,
) -> Dict[str, np.ndarray]:
    """Vectorized forward SIRD/SIRDV integration for a chunk of (M, H) rate paths."""
    m_paths, n_steps = alpha_chunk.shape
    comp_names = ["A", "C", "S", "I"]
    if cohort or incidence_stock:
        comp_names.append(ACTIVE_INFECTIONS)
    comp_names += ["R", "D"]
    if has_vaccination:
        comp_names.append("V")

    out = {name: np.empty((m_paths, n_steps), dtype=float) for name in comp_names}

    S = np.full(m_paths, float(s0), dtype=float)
    I = np.full(m_paths, float(i0), dtype=float)
    R = np.full(m_paths, float(r0), dtype=float)
    D = np.full(m_paths, float(d0), dtype=float)
    A = np.full(m_paths, float(a0), dtype=float)
    C = np.full(m_paths, float(c0), dtype=float)
    I_stock = np.full(m_paths, float(i_stock0), dtype=float)
    V = np.full(m_paths, float(v0), dtype=float)

    for h in range(n_steps):
        alpha = alpha_chunk[:, h]
        beta = beta_chunk[:, h]
        gamma = gamma_chunk[:, h]
        delta = (
            delta_chunk[:, h]
            if (has_vaccination and delta_chunk is not None)
            else np.zeros(m_paths, dtype=float)
        )

        safe_A = np.where(A > 0.0, A, 1.0)
        foI = np.where(A > 0.0, (alpha * I_stock / safe_A), 0.0) + importation_rate
        infection = np.maximum(foI * S, 0.0)
        vaccination = (
            np.maximum(delta * S, 0.0) if has_vaccination else np.zeros(m_paths)
        )
        waning = (
            np.maximum(waning_rate * V, 0.0)
            if (has_vaccination and waning_rate > 0.0)
            else np.zeros(m_paths)
        )

        if cohort:
            infection = np.minimum(infection, np.maximum(S - vaccination, 0.0))
            death = gamma * infection
            new_I = infection
            new_stock = infection
            new_R = R + I - death
            new_C = None
        elif incidence_stock:
            recovery = beta * I_stock
            death = gamma * I_stock
            new_stock = np.maximum(I_stock + infection - recovery - death, 0.0)
            new_I = infection
            new_R = R + recovery
            new_C = C + infection
        else:
            recovery = beta * I
            death = gamma * I
            new_I = np.maximum(I + infection - recovery - death, 0.0)
            new_stock = new_I
            new_R = R + recovery
            new_C = None

        new_S = np.maximum(S - infection - vaccination + waning, 0.0)
        new_V = (
            np.maximum(V + vaccination - waning, 0.0)
            if has_vaccination
            else np.zeros(m_paths)
        )
        new_D = D + death
        if new_C is None:
            new_C = new_I + new_R + new_D
        new_A = new_S + new_stock

        out["A"][:, h] = new_A
        out["C"][:, h] = new_C
        out["S"][:, h] = new_S
        out["I"][:, h] = new_I
        if ACTIVE_INFECTIONS in out:
            out[ACTIVE_INFECTIONS][:, h] = new_stock
        out["R"][:, h] = new_R
        out["D"][:, h] = new_D
        if has_vaccination:
            out["V"][:, h] = new_V

        S, I, R, D, A, C, I_stock, V = (
            new_S,
            new_I,
            new_R,
            new_D,
            new_A,
            new_C,
            new_stock,
            new_V,
        )

    return out


def _run_single_simulation(
    data: pd.DataFrame,
    forecasting_box: Dict[str, pd.DataFrame],
    forecasting_interval: pd.DatetimeIndex,
    simulation_levels: Tuple[str, ...],
    importation_rate: float = 0.0,
    cohort: Optional[bool] = None,
    waning_rate: float = 0.0,
) -> Tuple[Tuple[str, ...], pd.DataFrame]:
    """
    Helper function to run a single simulation scenario.

    This function is defined at module level to support pickling for multiprocessing.

    Args:
        data: Historical epidemic data
        forecasting_box: Dictionary with forecasted rate values
        forecasting_interval: Time index for forecast period
        simulation_levels: Tuple of rate levels (3 for SIRD, 4 for SIRDV)
            SIRD: (alpha_level, beta_level, gamma_level)
            SIRDV: (alpha_level, beta_level, gamma_level, delta_level)
        importation_rate: External force of infection (epsilon)

    Returns:
        Tuple of (simulation_levels, simulation_dataframe)
    """
    # Create temporary simulation object to use its method
    temp_sim = EpidemicSimulation(
        data,
        forecasting_box,
        forecasting_interval,
        importation_rate=importation_rate,
        cohort=cohort,
        waning_rate=waning_rate,
    )
    result = temp_sim.simulate_for_given_levels(simulation_levels)
    return (simulation_levels, result)


class EpidemicSimulation:
    """
    Encapsulates the epidemic simulation logic extracted from the Model class.
    """

    def __init__(
        self,
        data: pd.DataFrame,
        forecasting_box: Dict[str, pd.DataFrame],
        forecasting_interval: pd.DatetimeIndex,
        importation_rate: float = 0.0,
        cohort: Optional[bool] = None,
        waning_rate: float = 0.0,
    ):
        if waning_rate < 0.0 or waning_rate >= 1.0:
            raise ValueError(f"waning_rate must be in [0, 1), got {waning_rate!r}")
        self.data = data
        self.forecasting_box = forecasting_box
        self.forecasting_interval = forecasting_interval
        self.importation_rate = importation_rate
        self.waning_rate = float(waning_rate)
        # log_alpha only means alpha is unbounded. Cohort semantics are the
        # case where beta is not forecast on its own (beta = 1 - gamma).
        if cohort is None:
            columns = getattr(data, "columns", [])
            self.cohort = LOG_ALPHA in columns and "logit_beta" not in columns
        else:
            self.cohort = cohort
        # Incidence data with an active-infection stock (recovery lag above one
        # period): I is period incidence and I_active the stock (#178)
        self.incidence_stock = not self.cohort and ACTIVE_INFECTIONS in getattr(
            data, "columns", []
        )

        # Detect if we have vaccination (delta rate present)
        self.has_vaccination = "delta" in forecasting_box
        if self.has_vaccination:
            logging.info("Simulation initialized with vaccination (SIRDV mode)")
        else:
            logging.info("Simulation initialized without vaccination (SIRD mode)")

        if self.importation_rate > 0:
            logging.info(f"Importation enabled (rate={self.importation_rate})")

        self.simulation: Optional[Box] = None
        self.results: Optional[Box] = None

    def simulate_for_given_levels(
        self, simulation_levels: Tuple[str, ...]
    ) -> pd.DataFrame:
        """
        Simulate epidemic dynamics for given rate confidence levels.

        Args:
            simulation_levels: Tuple of rate levels (3 for SIRD, 4 for SIRDV)
                SIRD: (alpha_level, beta_level, gamma_level)
                SIRDV: (alpha_level, beta_level, gamma_level, delta_level)

        Returns:
            DataFrame with simulated compartment values
        """
        # Initial state: the last historical period. Its rates are not used:
        # the rate of the step from the last period to the first forecast
        # period is the first forecast value.
        last_hist = self.data.iloc[-1]

        # Current state variables
        S = last_hist.S
        I = last_hist.I
        R = last_hist.R
        D = last_hist.D
        # A and C are also needed (A used in alpha term)
        A = last_hist.A
        C = last_hist.C
        # Infectious stock: the period's cases in cohort mode, I_active for
        # incidence data with longer lags, I in cumulative mode
        I_stock = last_hist[ACTIVE_INFECTIONS] if self.incidence_stock else I

        # Initialize V if vaccination is present
        if self.has_vaccination:
            V = last_hist.V if "V" in last_hist.index else 0
        else:
            V = 0

        # Get forecasted rates as numpy arrays for performance
        forecast_alphas = (
            self.forecasting_box["alpha"][simulation_levels[0]]
            .loc[self.forecasting_interval]
            .values
        )
        forecast_betas = (
            self.forecasting_box["beta"][simulation_levels[1]]
            .loc[self.forecasting_interval]
            .values
        )
        forecast_gammas = (
            self.forecasting_box["gamma"][simulation_levels[2]]
            .loc[self.forecasting_interval]
            .values
        )
        if self.has_vaccination:
            forecast_deltas = (
                self.forecasting_box["delta"][simulation_levels[3]]
                .loc[self.forecasting_interval]
                .values
            )
        else:
            forecast_deltas = None

        n_steps = len(self.forecasting_interval)

        columns = ["A", "C", "S", "I"]
        if self.cohort or self.incidence_stock:
            columns.append(ACTIVE_INFECTIONS)
        columns += ["R", "D"]
        if self.has_vaccination:
            columns.append("V")
        columns += ["alpha", "beta", "gamma"]
        if self.has_vaccination:
            columns.append("delta")
        results = np.zeros((n_steps, len(columns)))

        for i in range(n_steps):
            # Rates of the step that ends at forecasting_interval[i]
            alpha = forecast_alphas[i]
            beta = forecast_betas[i]
            gamma = forecast_gammas[i]
            delta = forecast_deltas[i] if self.has_vaccination else 0.0

            # Force of Infection = alpha * I_stock / A + epsilon (importation)
            # New Infections = FoI * S
            force_of_infection = (alpha * I_stock / A) + self.importation_rate
            infection = force_of_infection * S
            vaccination = delta * S if self.has_vaccination else 0.0
            waning = (
                self.waning_rate * V
                if (self.has_vaccination and self.waning_rate > 0.0)
                else 0.0
            )

            if self.cohort:
                # I is the cases of the period: the whole current cohort leaves
                # I, and the new infections form the next period's cohort.
                infection = min(infection, S - vaccination)
                death = gamma * infection
                new_I = infection
                new_stock = infection
                new_R = R + I - death
                new_C = None  # set below from the compartments
            elif self.incidence_stock:
                # I is the period's new cases; I_active is the stock that
                # recovers and dies (#178)
                recovery = beta * I_stock
                death = gamma * I_stock
                new_stock = I_stock + infection - recovery - death
                new_I = infection
                new_R = R + recovery
                new_C = C + infection
            else:
                recovery = beta * I
                death = gamma * I
                # I(t) = I(t-1) + infection - recovery - death
                new_I = I + infection - recovery - death
                new_stock = new_I
                new_R = R + recovery
                new_C = None  # set below from the compartments

            new_S = (
                max(S - infection - vaccination + waning, 0.0)
                if (self.has_vaccination and self.waning_rate > 0.0)
                else S - infection - vaccination
            )
            new_V = max(V + vaccination - waning, 0.0) if self.has_vaccination else 0
            new_D = D + death

            if new_C is None:
                new_C = new_I + new_R + new_D
            new_A = new_S + new_stock

            row = {
                "A": new_A,
                "C": new_C,
                "S": new_S,
                "I": new_I,
                ACTIVE_INFECTIONS: new_stock,
                "R": new_R,
                "D": new_D,
                "V": new_V,
                "alpha": alpha,
                "beta": beta,
                "gamma": gamma,
                "delta": delta,
            }
            results[i] = [row[column] for column in columns]

            # Update state for next iteration
            S, I, R, D, A, C = new_S, new_I, new_R, new_D, new_A, new_C
            I_stock = new_stock
            if self.has_vaccination:
                V = new_V

        simulation_df = pd.DataFrame(
            results, index=self.forecasting_interval, columns=columns
        )

        return simulation_df

    def create_simulation_box(self) -> None:
        """
        Create nested Box structure for storing simulation results.

        Creates 3D structure for SIRD (27 scenarios) or 4D for SIRDV (81 scenarios).
        """
        self.simulation = Box()
        for logit_alpha_level in FORECASTING_LEVELS:
            self.simulation[logit_alpha_level] = Box()
            for logit_beta_level in FORECASTING_LEVELS:
                self.simulation[logit_alpha_level][logit_beta_level] = Box()
                for logit_gamma_level in FORECASTING_LEVELS:
                    if self.has_vaccination:
                        # 4D structure for SIRDV
                        self.simulation[logit_alpha_level][logit_beta_level][
                            logit_gamma_level
                        ] = Box()
                        for logit_delta_level in FORECASTING_LEVELS:
                            self.simulation[logit_alpha_level][logit_beta_level][
                                logit_gamma_level
                            ][logit_delta_level] = None
                    else:
                        # 3D structure for SIRD
                        self.simulation[logit_alpha_level][logit_beta_level][
                            logit_gamma_level
                        ] = None

    def run_simulations(self, n_jobs: Optional[int] = None) -> None:
        """
        Run epidemic simulations for all combinations of rate confidence levels.

        Execution modes:
        - n_jobs=None: use the configured default. This is sequential unless the
          ``PARALLEL_SIMULATIONS`` setting is enabled, in which case
          ``N_SIMULATION_JOBS`` (or the CPU count) workers are used.
        - n_jobs=1: sequential execution.
        - n_jobs>1: a process pool with that many workers.

        Each scenario takes milliseconds, so a process pool rarely pays off: on
        Windows and macOS, where workers are started with ``spawn``, starting
        them usually costs far more than the simulations themselves. Spawned
        workers also re-import the calling script, so scripts that request
        parallel execution need an ``if __name__ == "__main__":`` guard. If the
        pool breaks (for example because that guard is missing), the
        simulations are rerun sequentially and a warning is logged.

        Args:
            n_jobs: Number of parallel jobs (None for the configured default,
                1 for sequential, >1 for a process pool with that many workers).

        Raises:
            ValueError: If n_jobs < 1

        Examples:
            >>> sim.run_simulations()  # Configured default (sequential)
            >>> sim.run_simulations(n_jobs=1)  # Sequential
            >>> sim.run_simulations(n_jobs=4)  # 4 worker processes
        """
        if n_jobs is not None and n_jobs < 1:
            raise ValueError("n_jobs must be None or >= 1")

        if n_jobs is None:
            settings = get_settings()
            if settings.PARALLEL_SIMULATIONS:
                n_jobs = settings.N_SIMULATION_JOBS or mp.cpu_count()
            else:
                n_jobs = 1

        self.create_simulation_box()

        # SIRD: 27 scenarios (3^3), SIRDV: 81 scenarios (3^4)
        n_rates = 4 if self.has_vaccination else 3
        scenarios = list(itertools.product(FORECASTING_LEVELS, repeat=n_rates))
        logging.info(
            f"Running {len(scenarios)} {'SIRDV' if self.has_vaccination else 'SIRD'} "
            f"scenarios (3^{n_rates})"
        )

        if n_jobs == 1:
            self._run_sequential(scenarios)
            return

        try:
            self._run_parallel(scenarios, n_jobs)
        except BrokenProcessPool:
            logging.warning(
                "The simulation process pool broke (a worker process exited unexpectedly), "
                "so the simulations were rerun sequentially. On Windows and macOS worker "
                "processes re-import the calling script; put the code that runs simulations "
                'under an `if __name__ == "__main__":` guard, or use n_jobs=1 (the default).'
            )
            self.create_simulation_box()
            self._run_sequential(scenarios)

    def _run_sequential(self, scenarios) -> None:
        for levels in scenarios:
            self._store_simulation(levels, self.simulate_for_given_levels(levels))

    def _run_parallel(self, scenarios, n_jobs: int) -> None:
        with ProcessPoolExecutor(max_workers=n_jobs) as executor:
            futures = [
                executor.submit(
                    _run_single_simulation,
                    self.data,
                    self.forecasting_box,
                    self.forecasting_interval,
                    scenario,
                    self.importation_rate,
                    self.cohort,
                    self.waning_rate,
                )
                for scenario in scenarios
            ]
            for future in as_completed(futures):
                self._store_simulation(*future.result())

    def _store_simulation(self, levels, simulation_result: pd.DataFrame) -> None:
        """Store one scenario's result in the nested simulation box."""
        node = self.simulation
        for level in levels[:-1]:
            node = node[level]
        node[levels[-1]] = simulation_result

    def create_results_dataframe(self, compartment: str) -> pd.DataFrame:
        """
        Create results DataFrame for a specific compartment.

        Args:
            compartment: Compartment code (A, C, S, I, R, D, V)

        Returns:
            DataFrame with simulation results and central tendencies
        """
        results_dataframe = pd.DataFrame()
        logging.debug(results_dataframe.head())

        if self.has_vaccination:
            # 4D iteration for SIRDV
            levels_interactions = itertools.product(
                FORECASTING_LEVELS,
                FORECASTING_LEVELS,
                FORECASTING_LEVELS,
                FORECASTING_LEVELS,
            )

            for (
                logit_alpha_level,
                logit_beta_level,
                logit_gamma_level,
                logit_delta_level,
            ) in levels_interactions:
                column_name = f"{logit_alpha_level}|{logit_beta_level}|{logit_gamma_level}|{logit_delta_level}"
                simulation = self.simulation[logit_alpha_level][logit_beta_level][
                    logit_gamma_level
                ][logit_delta_level]
                results_dataframe[column_name] = simulation[compartment].values
        else:
            # 3D iteration for SIRD
            levels_interactions = itertools.product(
                FORECASTING_LEVELS, FORECASTING_LEVELS, FORECASTING_LEVELS
            )

            for (
                logit_alpha_level,
                logit_beta_level,
                logit_gamma_level,
            ) in levels_interactions:
                column_name = (
                    f"{logit_alpha_level}|{logit_beta_level}|{logit_gamma_level}"
                )
                simulation = self.simulation[logit_alpha_level][logit_beta_level][
                    logit_gamma_level
                ]
                results_dataframe[column_name] = simulation[compartment].values

        results_dataframe["mean"] = results_dataframe.mean(axis=1)
        results_dataframe["median"] = results_dataframe.median(axis=1)
        results_dataframe["gmean"] = results_dataframe.apply(gmean, axis=1)
        results_dataframe["hmean"] = results_dataframe.apply(hmean, axis=1)

        results_dataframe.index = self.forecasting_interval

        return results_dataframe

    def generate_result(self) -> None:
        """Generate results for all compartments."""
        self.results = Box()

        # Get available compartments from a sample simulation (they're all the same)
        if self.has_vaccination:
            sample_simulation = self.simulation[FORECASTING_LEVELS[0]][
                FORECASTING_LEVELS[0]
            ][FORECASTING_LEVELS[0]][FORECASTING_LEVELS[0]]
        else:
            sample_simulation = self.simulation[FORECASTING_LEVELS[0]][
                FORECASTING_LEVELS[0]
            ][FORECASTING_LEVELS[0]]

        available_compartments = [
            c for c in RESULT_COMPARTMENTS if c in sample_simulation.columns
        ]

        for compartment in available_compartments:
            self.results[compartment] = self.create_results_dataframe(compartment)

        if self.results is not None:
            _warn_if_flat_median_incidence_forecast(self.data, self.results)

    def simulate_monte_carlo(
        self,
        alpha_paths: np.ndarray,
        beta_paths: np.ndarray,
        gamma_paths: np.ndarray,
        delta_paths: Optional[np.ndarray] = None,
        n_jobs: int = 1,
    ) -> Dict[str, np.ndarray]:
        """Integrate ``(M, H)`` Monte Carlo rate paths across compartments."""
        if n_jobs < 1:
            raise ValueError("n_jobs must be >= 1")
        a_arr = np.asarray(alpha_paths, dtype=float)
        b_arr = np.asarray(beta_paths, dtype=float)
        g_arr = np.asarray(gamma_paths, dtype=float)
        d_arr = (
            np.asarray(delta_paths, dtype=float) if delta_paths is not None else None
        )
        m_paths, _ = a_arr.shape
        last_hist = self.data.iloc[-1]
        i_stock0 = (
            float(last_hist[ACTIVE_INFECTIONS])
            if self.incidence_stock
            else float(last_hist.I)
        )
        v0 = (
            float(last_hist.V)
            if (self.has_vaccination and "V" in last_hist.index)
            else 0.0
        )

        common_args = (
            float(last_hist.S),
            float(last_hist.I),
            float(last_hist.R),
            float(last_hist.D),
            float(last_hist.A),
            float(last_hist.C),
            i_stock0,
            v0,
        )
        tail_args = (
            float(self.importation_rate),
            bool(self.cohort),
            bool(self.incidence_stock),
            bool(self.has_vaccination),
            float(self.waning_rate),
        )

        if n_jobs == 1 or m_paths < 2 * n_jobs:
            return _run_monte_carlo_chunk(
                *common_args, a_arr, b_arr, g_arr, d_arr, *tail_args
            )

        splits = np.array_split(np.arange(m_paths), n_jobs)
        splits = [s for s in splits if len(s) > 0]
        try:
            chunk_results: Dict[int, Dict[str, np.ndarray]] = {}
            with ProcessPoolExecutor(max_workers=len(splits)) as executor:
                future_to_idx = {
                    executor.submit(
                        _run_monte_carlo_chunk,
                        *common_args,
                        a_arr[idx],
                        b_arr[idx],
                        g_arr[idx],
                        d_arr[idx] if d_arr is not None else None,
                        *tail_args,
                    ): pos
                    for pos, idx in enumerate(splits)
                }
                for fut in as_completed(future_to_idx):
                    chunk_results[future_to_idx[fut]] = fut.result()
            ordered = [chunk_results[pos] for pos in range(len(splits))]
            return {
                key: np.concatenate([chunk[key] for chunk in ordered], axis=0)
                for key in ordered[0]
            }
        except BrokenProcessPool:
            logging.warning("Monte Carlo process pool broke; rerunning sequentially.")
            return _run_monte_carlo_chunk(
                *common_args, a_arr, b_arr, g_arr, d_arr, *tail_args
            )
