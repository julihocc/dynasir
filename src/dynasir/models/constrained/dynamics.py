"""Guarded forward recursion of the discrete SIRD model.

For ``t = 0, ..., H - 1`` the recursion is

    new infections  n(t) = alpha(t) S(t) I(t) / M(t)
    S(t + 1) = S(t) - n(t)
    I(t + 1) = I(t) + n(t) - beta(t) I(t) - gamma(t) I(t)
    R(t + 1) = R(t) + beta(t) I(t)
    D(t + 1) = D(t) + gamma(t) I(t)

where the mixing denominator ``M(t)`` is the active pool ``S(t) + I(t)``
(default) or the total population ``N``. The guards keep every compartment
non-negative and conserve ``S + I + R + D``: negative rates are set to zero,
removal rates whose sum exceeds 1 are rescaled to sum to 1, new infections
are capped at ``S(t)``, and removals are capped at ``I(t)``.
"""

from __future__ import annotations

from collections import deque
from typing import Optional, Sequence, Tuple

import numpy as np

MIXING_MODES = ("active_pool", "total_pop")


def simulate_sird_guarded(
    s0: float,
    i0: float,
    r0: float,
    d0: float,
    n0: float,
    alpha_seq: np.ndarray,
    beta_seq: np.ndarray,
    gamma_seq: np.ndarray,
    mixing_mode: str = "active_pool",
    guard_nonneg: bool = True,
    waning_rate: float = 0.0,
    r_immune0: Optional[float] = None,
    death_kernel: Optional[Sequence[float]] = None,
    recent_new_cases: Optional[Sequence[float]] = None,
    death_kernel_scale: float = 1.0,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Integrate the discrete SIRD recursion from one state over ``H`` steps.

    Input: the state ``(S, I, R, D)`` at the origin, the population ``N``
    (used only when ``mixing_mode="total_pop"``), and rate sequences of
    length ``H``. Optional ``waning_rate`` moves ``waning_rate * R(t)`` back
    into ``S(t)`` each step while conserving ``S + I + R + D``; optional
    ``death_kernel`` and ``recent_new_cases`` compute mortality-risk
    prevalence ``I_death(t)`` from lagged new cases. Output: arrays
    ``S, I, R, D`` of length ``H`` for steps ``1, ..., H`` (the origin state
    is not included). With ``guard_nonneg=False`` the unguarded recursion of
    DynaSIR 1.0.0 is used.
    """
    if mixing_mode not in MIXING_MODES:
        raise ValueError(
            f"Unsupported mixing_mode: {mixing_mode}. Use one of {MIXING_MODES}."
        )
    steps = len(alpha_seq)
    if not len(beta_seq) == len(gamma_seq) == steps:
        raise ValueError("alpha_seq, beta_seq and gamma_seq must have equal lengths")
    state = np.array([s0, i0, r0, d0, n0], dtype=float)
    rates = np.concatenate(
        [
            np.asarray(x, dtype=float).reshape(-1)
            for x in (alpha_seq, beta_seq, gamma_seq)
        ]
    )
    if not (np.isfinite(state).all() and np.isfinite(rates).all()):
        raise ValueError("The origin state and the rates must be finite")

    dk_arr = (
        np.asarray(death_kernel, dtype=float).reshape(-1)
        if death_kernel is not None
        else None
    )
    case_buf: Optional[deque] = None
    if dk_arr is not None and len(dk_arr) > 0:
        u_len = len(dk_arr)
        hist = (
            list(np.asarray(recent_new_cases, dtype=float).reshape(-1))
            if recent_new_cases is not None
            else []
        )
        if len(hist) < u_len:
            hist = [0.0] * (u_len - len(hist)) + hist
        else:
            hist = hist[-u_len:]
        case_buf = deque(hist, maxlen=u_len)

    S = np.zeros(steps + 1, dtype=float)
    I = np.zeros(steps + 1, dtype=float)  # noqa: E741 (compartment name)
    R = np.zeros(steps + 1, dtype=float)
    D = np.zeros(steps + 1, dtype=float)
    S[0], I[0], R[0], D[0] = float(s0), float(i0), float(r0), float(d0)
    w_rate = max(0.0, min(1.0, float(waning_rate)))
    r_imm = float(r0 if r_immune0 is None else r_immune0)

    for t in range(steps):
        s, i, r, d = S[t], I[t], R[t], D[t]
        a = float(alpha_seq[t])
        b = float(beta_seq[t])
        g = float(gamma_seq[t])

        if guard_nonneg:
            a = max(0.0, a)
            b = max(0.0, b)
            g = max(0.0, g)
            if b + g > 1.0:
                scale = 1.0 / (b + g)
                b *= scale
                g *= scale
            if i <= 0.0:
                new_inf = 0.0
                rem_r = 0.0
                rem_d = 0.0
            else:
                denom = float(n0) if mixing_mode == "total_pop" else (s + i)
                if s > 0.0 and denom > 0.0:
                    raw_inf = a * s * i / denom
                    new_inf = float(np.clip(raw_inf, 0.0, max(s, 0.0)))
                else:
                    new_inf = 0.0
                rem_r = b * i
                if case_buf is not None and dk_arr is not None:
                    buf_arr = np.asarray(case_buf, dtype=float)
                    # case_buf[-1] is lag 1, case_buf[0] is lag U
                    i_death = float(np.dot(dk_arr, buf_arr[::-1]))
                    rem_d = g * max(float(death_kernel_scale) * i_death, 0.0)
                else:
                    rem_d = g * i
                rem_sum = rem_r + rem_d
                if rem_sum > i:
                    f = i / rem_sum
                    rem_r *= f
                    rem_d *= f
            waning_flow = w_rate * r_imm
            S[t + 1] = max(0.0, s - new_inf + waning_flow)
            i_next = (i - rem_r - rem_d) + new_inf
            if i_next < 0.0:
                i_next = 0.0
            I[t + 1] = i_next
            R[t + 1] = r + rem_r
            r_imm = max(0.0, r_imm + rem_r - waning_flow)
            D[t + 1] = d + rem_d
            if case_buf is not None:
                case_buf.append(new_inf)
        else:
            denom = float(n0) if mixing_mode == "total_pop" else (s + i)
            new_inf = (a * s * i / denom) if denom != 0.0 else 0.0
            rem_r = b * i
            rem_d = g * i
            S[t + 1] = s - new_inf
            I[t + 1] = i + new_inf - rem_r - rem_d
            R[t + 1] = r + rem_r
            D[t + 1] = d + rem_d

    return S[1:], I[1:], R[1:], D[1:]


def backward_increments(series: np.ndarray, anchor: float) -> np.ndarray:
    """Period increments of a cumulative path that starts after ``anchor``.

    Input: a cumulative path ``x(1), ..., x(H)`` and its value ``x(0)`` at
    the origin. Output: ``x(h) - x(h - 1)`` for ``h = 1, ..., H``.
    """
    arr = np.asarray(series, dtype=float)
    return np.diff(np.concatenate([[float(anchor)], arr]))
